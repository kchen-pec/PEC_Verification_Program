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
from output.serialization import atomic_write


def app_cache_root():
    """Per-user cache root; an empty LOCALAPPDATA counts as unset."""
    return Path(
        os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local'
    )


def default_index_directory():
    return app_cache_root() / 'PanelPartVerification' / 'folder-index'


def prune_stale_pdf_cache(directory):
    """Delete page and OCR caches made by earlier code; they can never be read again.

    Mounting-area caches hide the fingerprint inside their key, so they stay.
    Saved BOM checks (bom-checks beside pdf-cache) go once a month unwritten.
    """
    import re
    import shutil
    import time
    from comparison.bom_check_cache import rules_fingerprint

    directory = Path(directory)
    current = {rules_fingerprint('extraction')}
    short = {value[:12] for value in current}
    # The fingerprint includes file paths, so the exe and the dev copy never
    # match; only folders nobody has written to for a month are left over.
    # shortcut: a folder only read (never written) for 30 days is deleted; track use if that bites.
    cutoff = time.time() - 30 * 86400
    stale = [
        path
        for path in directory.glob('*-v*')
        if re.fullmatch(r'[0-9a-f]{64}-v\d+-.+', path.name)
        and not (
            re.fullmatch(r'[0-9a-f]{64}-v8-\w+-\d+-[0-9a-f]{12}', path.name)
            and path.name[-12:] in short
        )
    ]
    # Saved model output stays valid under any code, so only unused entries go.
    stale += list((directory / 'ocr-raw-v1').glob('*.json'))
    stale += list((directory / 'ocr-tiles-v1').glob('*'))
    # Saved BOM checks sit beside pdf-cache; their keys hide the fingerprint.
    stale += list((directory.parent / 'bom-checks').glob('*/*.json'))
    stale = [path for path in stale if path.stat().st_mtime < cutoff]
    for path in stale:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    return len(stale)


def text_cache_path():
    """The one native PDF text cache every search and inspection shares."""
    return app_cache_root() / 'PanelPartVerification' / 'bom-pdf-text.sqlite'


def write_snapshot(path, saved, cancel):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)

        def write(stream):
            json.dump(saved, stream)
            check_search_cancel(cancel)

        atomic_write(path, write, mode='w', encoding='utf-8')
    except OSError:
        pass  # Cache failure must not prevent a live search or valid legacy reuse.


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
                    write_snapshot(path, saved, cancel)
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
        except (
            OSError, ValueError, KeyError, TypeError, OverflowError,
            RecursionError,
        ):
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
        write_snapshot(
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
