"""Disposable folder snapshots: avoid repeated NAS walks, never cache approval."""

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import time

from input.bom_lookup import index_pdfs, _plain_windows_path, _extended_windows_path
from input.pdf_catalogue import check_search_cancel


def app_cache_root():
    """Per-user cache root; an empty LOCALAPPDATA counts as unset."""
    return Path(
        os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local'
    )


def default_index_directory():
    return app_cache_root() / 'PanelPartVerification' / 'folder-index'


def _write_snapshot(path, saved, cancel):
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(saved, stream)
        check_search_cancel(cancel)
        os.replace(temporary, path)
    except OSError:
        pass  # Cache failure must not prevent a live search or valid legacy reuse.
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def indexed_pdfs(
    roots,
    directory,
    *,
    refresh=False,
    progress=None,
    cancel=None,
    root_reports=None,
    cached_only=False,
):
    roots = [os.path.abspath(root) for root in roots]
    keys = [
        os.path.normcase(os.path.abspath(_plain_windows_path(root)))
        for root in roots
    ]
    root_prefixes = tuple(root.rstrip(os.sep) + os.sep for root in keys)
    path = Path(directory) / (
        hashlib.sha256(json.dumps(keys).encode()).hexdigest() + '.json'
    )
    legacy = (
        Path(tempfile.gettempdir())
        / 'PanelPartVerification'
        / 'folder-index'
        / path.name
        if Path(directory) == default_index_directory()
        else None
    )
    check_search_cancel(cancel)
    if not refresh:
        try:
            source = path
            if not path.exists() and legacy is not None:
                source = legacy
            saved = json.loads(source.read_text(encoding='utf-8'))
            age = time.time() - saved['created']
            paths = saved['paths']
            coverage = saved['coverage']

            def within_root(value):
                check_search_cancel(cancel)
                value = os.path.normcase(
                    os.path.abspath(_plain_windows_path(value))
                )
                return value in keys or value.startswith(root_prefixes)

            valid_paths = isinstance(paths, list) and all(
                isinstance(value, str)
                and os.path.isabs(value)
                and value.lower().endswith('.pdf')
                and within_root(os.path.abspath(value))
                for value in paths
            )
            valid_coverage = (
                isinstance(coverage, list)
                and len(coverage) == len(roots)
                and all(
                    isinstance(report, dict)
                    and isinstance(report.get('path'), str)
                    and os.path.normcase(
                        _plain_windows_path(report['path'])
                    ).rstrip(os.sep)
                    == os.path.normcase(_plain_windows_path(root)).rstrip(
                        os.sep
                    )
                    and report.get('status') == 'searched'
                    and type(report.get('pdfs_seen')) is int
                    and type(report.get('new_pdfs')) is int
                    for report, root in zip(coverage, roots)
                )
            )
            # Refresh explicitly: an hourly expiry forces another full NAS walk.
            if (
                saved.get('version') == 1
                and saved.get('roots') == keys
                and math.isfinite(age)
                and age >= 0
                and valid_paths
                and valid_coverage
                and all(
                    Path(_extended_windows_path(root)).is_dir()
                    for root in roots
                )
            ):
                check_search_cancel(cancel)
                if source != path:
                    _write_snapshot(path, saved, cancel)
                if root_reports is not None:
                    root_reports.extend(
                        dict(
                            report,
                            status='cached',
                            cache_age_seconds=int(age),
                            indexed_at=saved['created'],
                        )
                        for report in coverage
                    )
                if progress:
                    progress(
                        len(paths),
                        f'saved folder index ({int(age // 60)} min old); Refresh folders for new PDFs',
                    )
                return [Path(value) for value in paths], []
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            pass
    if cached_only:
        return [], [
            'Saved folder index unavailable; refresh the configured library folders.'
        ]
    # A failed refresh must not leave an old successful snapshot available.
    try:
        path.unlink(missing_ok=True)
        if legacy is not None and legacy != path:
            legacy.unlink(missing_ok=True)
    except OSError:
        pass
    coverage = []
    paths, errors = index_pdfs(
        roots, progress=progress, cancel=cancel, root_reports=coverage
    )
    check_search_cancel(cancel)
    created = time.time()
    for report in coverage:
        if report['status'] == 'searched':
            report['indexed_at'] = created
    if root_reports is not None:
        root_reports.extend(coverage)
    if not errors and all(
        report['status'] == 'searched' for report in coverage
    ):
        _write_snapshot(
            path,
            {
                'version': 1,
                'roots': keys,
                'created': created,
                'paths': [str(value) for value in paths],
                'coverage': coverage,
            },
            cancel,
        )
    return paths, errors


def saved_library_pdfs(root, directory, *, exclude_roots=(), cancel=None):
    """Reuse earlier broad indexes without walking the shared drive again."""
    key = lambda value: os.path.normcase(
        os.path.abspath(_plain_windows_path(value))
    ).rstrip(os.sep)
    prefix = key(root) + os.sep
    excluded = tuple(key(value) + os.sep for value in exclude_roots)
    paths, errors, timestamps = {}, [], []
    for snapshot in sorted(Path(directory).glob('*.json')):
        check_search_cancel(cancel)
        try:
            saved = json.loads(snapshot.read_text(encoding='utf-8'))
            if not isinstance(saved, dict):
                continue
            roots = saved.get('roots', [])
            if not isinstance(roots, list) or not all(
                isinstance(r, str) for r in roots
            ):
                continue
            if key(root) not in {key(r) for r in roots}:
                continue
            reports = []
            found, issues = indexed_pdfs(
                roots,
                directory,
                cached_only=True,
                cancel=cancel,
                root_reports=reports,
            )
            errors.extend(issues)
            for path in found:
                check_search_cancel(cancel)
                normalized = key(path)
                if normalized.startswith(prefix) and not normalized.startswith(
                    excluded
                ):
                    paths.setdefault(normalized, path)
            timestamps.extend(r['indexed_at'] for r in reports)
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            continue
    coverage = (
        [
            dict(
                path=str(root),
                status='cached',
                pdfs_seen=len(paths),
                new_pdfs=len(paths),
                indexed_at=max(timestamps),
            )
        ]
        if timestamps
        else []
    )
    return list(paths.values()), list(dict.fromkeys(errors)), coverage
