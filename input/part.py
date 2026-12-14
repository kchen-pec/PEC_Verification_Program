"""Normalize one known part drawing for manual detail comparison."""

from __future__ import annotations

from pathlib import Path
import json
import os

from input.dxf import extract_dxf


class ExtractionRequiredError(ValueError):
    """A review decision file needs its original extraction evidence."""


def check_source_pdf(document):
    """Refuse PDF readings whose source file has changed since it was read."""
    source = document.get('source')
    if not isinstance(source, dict):
        return
    pdf, sha256 = source.get('pdf_file'), source.get('sha256')
    # shortcut: a moved or unreachable PDF cannot be checked, so it still loads
    # (reviews travel between machines). Block it if that ever causes harm.
    if not (isinstance(pdf, str) and sha256 and Path(pdf).is_file()):
        return
    from input.pdf_dimensions import file_digest

    if file_digest(pdf) != sha256:
        raise ValueError(
            f'This PDF changed after it was read: {pdf}. Extract and review it again.'
        )


def load_part_json(path, *, extraction_path=None, search_root=None):
    """Accept part data or apply decisions to exactly matching original evidence."""
    part = _load_part_json(
        path, extraction_path=extraction_path, search_root=search_root
    )
    check_source_pdf(part)
    return part


def _load_part_json(path, *, extraction_path, search_root):
    path = Path(path).resolve()
    document = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(document, dict):
        raise ValueError(
            'Choose a part extraction JSON or a PDF review decisions JSON.'
        )
    if document.get('purpose') == 'part_measurements' and document.get(
        'part_number'
    ):
        # Only this loader records where review decisions came from; a file's
        # own value could point the app at any local or network HTML page.
        document.pop('review_import', None)
        return document
    if not isinstance(document.get('decisions'), dict):
        raise ValueError(
            'This JSON is not a part drawing or PDF review decisions file.'
        )
    embedded_extraction = document.get('extraction')
    if isinstance(embedded_extraction, dict):
        from output.pdf_review import apply_pdf_review

        reviewed = apply_pdf_review(embedded_extraction, document)
        reviewed['review_import'] = {
            'decisions_file': str(path),
            'embedded_extraction': True,
        }
        return reviewed
    if not document.get('extraction_id') or not document.get('sha256'):
        raise ValueError(
            'This review file has no extraction identity. Download decisions from the PDF evidence report again.'
        )
    from output.pdf_review import apply_pdf_review

    def apply(candidate):
        original = json.loads(candidate.read_text(encoding='utf-8-sig'))
        reviewed = apply_pdf_review(original, document)
        reviewed['review_import'] = {
            'decisions_file': str(path),
            'extraction_file': str(candidate.resolve()),
        }
        return reviewed

    if extraction_path is not None:
        return apply(Path(extraction_path))
    # Search the application workspace, not the entire machine. Decisions often
    # land in Downloads while the evidence report is saved under the project.
    root = (
        Path(search_root)
        if search_root is not None
        else Path(__file__).resolve().parents[1]
    )
    candidates = [path.parent / 'extraction.json']
    candidates.extend(sorted(path.parent.glob('*/extraction.json')))
    excluded = {
        'venv',
        '.venv',
        'node_modules',
        '__pycache__',
        'pdf-cache',
        '.git',
    }
    for directory, folders, files in os.walk(root):
        folders[:] = sorted(
            name
            for name in folders
            if name not in excluded and not name.startswith('.')
        )
        if 'extraction.json' in files:
            candidates.append(Path(directory) / 'extraction.json')
    for candidate in dict.fromkeys(candidates):
        try:
            original = json.loads(candidate.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if (
            not isinstance(original, dict)
            or original.get('purpose') != 'part_measurements'
            or 'review_decisions' in original
        ):
            continue
        if (
            original.get('extraction_id') == document['extraction_id']
            and original.get('source', {}).get('sha256') == document['sha256']
            and original.get('selected_pages') == document.get('selected_pages')
        ):
            # A matching fingerprint is required; never choose by filename alone.
            reviewed = apply_pdf_review(original, document)
            reviewed['review_import'] = {
                'decisions_file': str(path),
                'extraction_file': str(candidate.resolve()),
            }
            return reviewed
    raise ExtractionRequiredError(
        'This file contains PDF review decisions. Its matching extraction.json was not found. '
        'Select extraction.json from the original PDF evidence report.'
    )


def _dxf_measurement(item):
    return {
        'category': item['category'],
        'feature': None,
        'value': item.get('display_numeric_value'),
        'quantity': item.get('quantity', 1),
        'quantity_unresolved': item.get('quantity_unresolved', False),
        'display_value': item['display_value'],
        'calculated_value': item['calculated_value'],
        'display_matches_calculated': item['display_matches_calculated'],
        'unit': item['unit'],
        'verified': item['verified'],
        'source': {'type': 'DXF', 'handle': item['source']['handle']},
    }


def _dxf_part(path, part_number):
    cad = extract_dxf(path)
    measurements = [
        _dxf_measurement(item) for item in cad['dimensions'] if item['verified']
    ]
    unresolved = [
        _dxf_measurement(item)
        for item in cad['dimensions']
        if not item['verified']
    ]
    unresolved.extend(
        _dxf_measurement(item) for item in cad['unresolved_dimensions']
    )
    threads = [
        {
            'thread': item['thread'],
            'quantity': item['quantity'],
            'quantity_unresolved': item.get('quantity_unresolved', False),
            'status': 'RESOLVED' if item['verified'] else 'REVIEW',
            'source': {'type': 'DXF', 'handle': item['source']['handle']},
        }
        for item in cad['thread_callouts']
    ]
    if not cad['dimensions'] and not cad['unresolved_dimensions']:
        from grouping.details import extract_detail_measurements

        details = extract_detail_measurements(cad)['details']
        measurement_handles = set()
        thread_handles = {item['source']['handle'] for item in threads}
        for detail in details.values():
            for item in detail['measurements']:
                handle = item['source']['handle']
                if handle not in measurement_handles:
                    measurements.append(item)
                    measurement_handles.add(handle)
            for item in detail['thread_callouts']:
                handle = item['source']['handle']
                if (
                    item.get('source', {}).get('extraction')
                    == 'displayed_annotation'
                ):
                    threads = [
                        old
                        for old in threads
                        if old['source']['handle'] != handle
                    ]
                    thread_handles.discard(handle)
                if handle not in thread_handles:
                    threads.append(item)
                    thread_handles.add(handle)
            unresolved.extend(detail['unresolved_dimensions'])
    return {
        'schema_version': 1,
        'purpose': 'part_measurements',
        'part_number': part_number,
        'source': cad['source'],
        'measurements': measurements,
        'thread_callouts': threads,
        'unresolved_dimensions': unresolved,
        'status': 'REVIEW'
        if unresolved or any(not m.get('verified') for m in measurements)
        else 'EXTRACTED',
    }


def extract_part(path, part_number, **pdf_options):
    path = Path(path)
    if not part_number or not part_number.strip():
        raise ValueError('part_number is required')
    if path.suffix.lower() == '.dxf':
        return _dxf_part(path, part_number.strip())
    if path.suffix.lower() == '.pdf':
        from input.pdf_dimensions import extract_pdf_dimensions

        return extract_pdf_dimensions(path, part_number.strip(), **pdf_options)
    raise ValueError('Part extraction requires a .dxf or .pdf file')
