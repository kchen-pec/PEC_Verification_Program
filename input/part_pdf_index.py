"""Persistent part-to-PDF lookups; cached references never approve a model or fit."""

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import hashlib
import importlib
import json
import marshal
import math
import os
from pathlib import Path
import re
import time

from comparison.bom_check_cache import cache_key
from input.bom_lookup import _extended_windows_path
from input.pdf_catalogue import check_search_cancel
from input.pdf_dimensions import file_digest
from input.pdf_folder_index import write_snapshot

QUERY_FIELDS = ('part_number', 'description', 'manufacturer_info', 'location')
MATCH_FIELDS = (
    'score',
    'reason',
    'lookup_kind',
    'matched_terms',
    'pages_hint',
    'evidence',
    'comparison_eligible',
    'model_fields',
    'part_document',
    'project_document',
    'identity_in_content',
    'content_identifiers',
    'identity_pages',
    'mounting_pages',
    'family_reference',
    'identity_rejection',
    'dimensional_pdf',
    'dimension_pages',
    'drawing_rejection',
    'mounting_drawing',
    'reference_only',
    'reference_inspected',
    'source_url',
    'supplier_alias',
    'scan_coverage',
    'lookup_warning',
)


def unusable_pdf(path):
    """True when searching again cannot help: the file is gone or is not a PDF."""
    try:
        with open(_extended_windows_path(path), 'rb') as stream:
            return b'%PDF' not in stream.read(1024)
    except FileNotFoundError:
        # An unreachable server must not count as a deleted file.
        return os.path.isdir(_extended_windows_path(os.path.dirname(path)))
    except OSError:
        return False


def _hash_ahead(pool, paths):
    """One future per distinct path; hashing mostly waits on the network."""
    return {path: pool.submit(file_digest, path) for path in dict.fromkeys(paths)}


def only_unusable_pdfs(errors):
    """One broken PDF must not stop every other lookup from being saved."""
    named = [re.match(r'(.+?\.pdf): ', str(e), re.I) for e in errors]
    return all(m and unusable_pdf(m[1]) for m in named)


@lru_cache(maxsize=1)
def search_rules_fingerprint():
    digest = hashlib.sha256(b'part-pdf-index-v1')
    for name in (
        'input.bom_lookup',
        'input.part_pdf_sources',
        'input.pdf_catalogue',
        'input.pdf_search',
        'input.pdf_model_ocr',
        'parsing.pdf_dimensions',
        'pdf',
        'comparison.pdf_choices',
        'comparison.all_parts',
        'comparison.part_discovery',
    ):
        module = importlib.import_module(name)
        # Version 2 has no back-references, so the bytes do not depend on refcounts.
        digest.update(marshal.dumps(module.__loader__.get_code(name), 2))
    return digest.hexdigest()


def _query(row):
    return [row.get(field, '') for field in QUERY_FIELDS]


class PartPdfIndex:

    def __init__(
        self,
        directory,
        roots,
        paths,
        coverage,
        items,
        mode,
        include_excluded,
        *,
        cancel=None,
    ):
        self.cancel = cancel
        self.hashes = {}
        self.parts = {}
        self.path = None
        if (
            directory is None
            or not coverage
            or any(
                r.get('status') not in {'searched', 'cached'} for r in coverage
            )
        ):
            return
        self.allowed_paths = set()
        for index, path in enumerate(paths):
            if index % 256 == 0:
                check_search_cancel(cancel)
            self.allowed_paths.add(os.path.normcase(os.path.abspath(path)))
        roots = [os.path.normcase(os.path.abspath(root)) for root in roots]
        # Relevant-text coverage depends on the other suppliers in this search.
        context = sorted({tuple(_query(item['bom'])[:3]) for item in items})
        scope = cache_key([roots, mode, include_excluded, context])
        self.path = Path(directory) / 'parts' / f'{scope}.json'
        self.generation = cache_key(
            [
                sorted(self.allowed_paths),
                [r.get('indexed_at') for r in coverage],
            ]
        )
        self.rules = search_rules_fingerprint()
        self.roots = roots
        try:
            saved = json.loads(self.path.read_text(encoding='utf-8'))
            if (
                saved.get('version') == 1
                and saved.get('generation') == self.generation
                and saved.get('rules') == self.rules
                and isinstance(saved.get('parts'), dict)
                and saved.get('sha256') == cache_key(saved['parts'])
            ):
                self.parts = saved['parts']
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
        ):
            pass

    def get(self, row):
        check_search_cancel(self.cancel)
        if self.path is None:
            return None
        entry = self.parts.get(cache_key(_query(row)))
        if (
            not isinstance(entry, dict)
            or entry.get('query') != _query(row)
            or not isinstance(entry.get('pdfs'), list)
        ):
            return None
        candidates = []
        for pdf in entry['pdfs']:
            check_search_cancel(self.cancel)
            if (
                not isinstance(pdf, dict)
                or not isinstance(pdf.get('file_path'), str)
                or not os.path.isabs(pdf['file_path'])
                or os.path.normcase(os.path.abspath(pdf['file_path']))
                not in self.allowed_paths
                or not isinstance(pdf.get('sha256'), str)
                or not re.fullmatch('[a-f0-9]{64}', pdf['sha256'])
                or type(pdf.get('score')) is not int
                or not isinstance(pdf.get('reason'), str)
                or any(
                    field in pdf
                    and (
                        not isinstance(pdf[field], list)
                        or any(not isinstance(v, str) for v in pdf[field])
                    )
                    for field in ('matched_terms', 'content_identifiers')
                )
                or (
                    any(
                        field in pdf
                        and (
                            not isinstance(pdf[field], list)
                            or any(
                                type(v) is not int or v < 1 for v in pdf[field]
                            )
                        )
                        for field in ('pages_hint', 'dimension_pages', 'identity_pages')
                    )
                )
                or any(
                    field in pdf and not isinstance(pdf[field], str)
                    for field in (
                        'lookup_kind',
                        'evidence',
                        'drawing_rejection',
                        'identity_rejection',
                        'source_url',
                    )
                )
                or (
                    any(
                        field in pdf and type(pdf[field]) is not bool
                        for field in (
                            'comparison_eligible',
                            'part_document',
                            'identity_in_content',
                            'dimensional_pdf',
                            'reference_only',
                            'reference_inspected',
                            'mounting_drawing',
                        )
                    )
                )
                or (
                    'model_fields' in pdf
                    and (
                        not isinstance(pdf['model_fields'], list)
                        or any(
                            not isinstance(field, dict)
                            or not isinstance(field.get('text'), str)
                            or type(field.get('page')) is not int
                            or field['page'] < 1
                            or not isinstance(field.get('region'), list)
                            or len(field['region']) != 4
                            or any(
                                type(value) not in (int, float)
                                or not math.isfinite(value)
                                for value in field['region']
                            )
                            for field in pdf['model_fields']
                        )
                    )
                )
            ):
                return None
            path = pdf['file_path']
            if path not in self.hashes:
                try:
                    self.hashes[path] = file_digest(path)
                except (OSError, ValueError, RuntimeError):
                    self.hashes[path] = None
            if self.hashes[path] != pdf['sha256']:
                return None
            candidates.append(
                dict(
                    path=path,
                    **{
                        field: pdf[field]
                        for field in MATCH_FIELDS
                        if field in pdf
                    },
                )
            )
            if pdf.get('reference_inspected') or pdf.get('evidence') == 'OCR model field':
                candidates[-1].update(
                    content_sha256=self.hashes[path],
                    content_path=path,
                    dimension_sha256=self.hashes[path],
                )
        return candidates

    def save(self, items, bom_source):
        if self.path is None:
            return
        pool = ThreadPoolExecutor(8)
        try:
            self._save(items, bom_source, pool)
        finally:
            pool.shutdown(cancel_futures=True)

    def _save(self, items, bom_source, pool):
        pending_hashes = {}
        first = _hash_ahead(
            pool,
            (
                candidate['path']
                for item in items
                for candidate in item['candidates']
                if not candidate.get('dimension_sha256')
            ),
        )
        for item in items:
            check_search_cancel(self.cancel)
            row = item['bom']
            pdfs = []
            for candidate in item['candidates']:
                path = candidate['path']
                digest = candidate.get('dimension_sha256')
                if not digest:
                    try:
                        if path not in pending_hashes:
                            pending_hashes[path] = first[path].result()
                        digest = pending_hashes[path]
                    except (OSError, ValueError, RuntimeError):
                        if unusable_pdf(path):
                            continue
                        return  # Incomplete searches must not become saved coverage.
                if (
                    path in self.hashes
                    and self.hashes[path] is not None
                    and self.hashes[path] != digest
                ):
                    raise ValueError(
                        'PDF changed during saved part lookup; search again'
                    )
                pdfs.append(
                    dict(
                        file_path=path,
                        name=Path(path).name,
                        sha256=digest,
                        **{
                            field: candidate[field]
                            for field in MATCH_FIELDS
                            if field in candidate
                            and (
                                field
                                not in {
                                    'part_document',
                                    'dimensional_pdf',
                                    'dimension_pages',
                                    'drawing_rejection',
                                    'mounting_drawing',
                                    'reference_only',
                                    'reference_inspected',
                                    'source_url',
                                }
                                or candidate.get('reference_inspected')
                                or candidate.get('evidence') == 'OCR model field'
                            )
                        },
                    )
                )
            self.parts[cache_key(_query(row))] = {
                'query': _query(row),
                'part_number': row.get('part_number', ''),
                'part_name': row.get('description', ''),
                'manufacturer_info': row.get('manufacturer_info', ''),
                'remarks': row.get('location', ''),
                'bom_source': row.get(
                    'bom_source', dict(bom_source, page=row.get('page'))
                ),
                'pdfs': pdfs,
            }
        again = _hash_ahead(pool, pending_hashes)
        for path, digest in pending_hashes.items():
            check_search_cancel(self.cancel)
            try:
                current_digest = again[path].result()
            except (OSError, ValueError, RuntimeError):
                return
            if current_digest != digest:
                raise ValueError(
                    'PDF changed during saved part lookup; search again'
                )
        check_search_cancel(self.cancel)
        write_snapshot(
            self.path,
            {
                'version': 1,
                'roots': self.roots,
                'generation': self.generation,
                'rules': self.rules,
                'updated_at': time.time(),
                'parts': self.parts,
                'sha256': cache_key(self.parts),
            },
            self.cancel,
        )
