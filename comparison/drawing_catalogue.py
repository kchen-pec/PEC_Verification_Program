"""Exchange engineering drawing links; imported links always require review."""

import csv
from copy import deepcopy
import json
import ntpath
import hashlib
import os
from pathlib import Path
import shutil

from comparison.csv_cells import excel_text, plain_text
from comparison.pdf_match_memory import _connect, read_reviews, review_identity
from input.bom_lookup import _text_pattern, _manufacturer_parts
from input.pdf_catalogue import check_search_cancel
from input.pdf_dimensions import file_digest
from output.serialization import atomic_write
from input.pdf_open import reading_pdf

FIELDS = (
    'part_number',
    'manufacturer_info',
    'drawing_number',
    'revision',
    'path',
    'pages',
    'document_type',
    'review_note',
    'project_key',
    'status',
    'sha256',
)


def read_drawing_list(path, project_key, *, cancel=None):
    """Validate the whole CSV before committing any links or opening any PDFs."""
    links = []
    with open(path, newline='', encoding='utf-8-sig') as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not {'part_number', 'path'} <= set(
            reader.fieldnames
        ):
            raise ValueError(
                'Drawing CSV needs part_number and path columns; path may be blank when drawing_number is supplied'
            )
        for line, values in enumerate(reader, 2):
            check_search_cancel(cancel)
            if None in values or any(
                value is None for value in values.values()
            ):
                raise ValueError(
                    f'Drawing CSV row {line} has the wrong number of columns'
                )
            link = {key: plain_text(values.get(key, '')).strip() for key in FIELDS}
            if not link['path'] and not link['drawing_number']:
                continue  # Unfilled rows from an exported BOM request list.
            if not link['part_number']:
                brand, model = _manufacturer_parts(link['manufacturer_info'])
                if (
                    len(model) < 4
                    or not any(c.isdigit() for c in model)
                    or not any(c.isalpha() for c in link['manufacturer_info'])
                ):
                    raise ValueError(
                        f'Drawing CSV row {line} needs its BOM part number or full manufacturer model'
                    )
            if link['path']:
                pdf = Path(link['path'])
                if pdf.suffix.lower() != '.pdf' or '://' in link['path']:
                    raise ValueError(
                        f'Drawing CSV row {line} needs a local/shared PDF path'
                    )
                if not pdf.is_absolute():
                    pdf = Path(path).resolve().parent / pdf
                link['path'] = os.path.abspath(pdf)
            if link['pages']:
                try:
                    pages = [
                        int(value.strip()) for value in link['pages'].split(',')
                    ]
                    if any(page < 1 for page in pages):
                        raise ValueError
                except ValueError as error:
                    raise ValueError(
                        f'Drawing CSV row {line} pages must be positive numbers separated by commas'
                    ) from error
                link['pages'] = sorted(set(pages))
            else:
                link['pages'] = []
            link['project_key'] = link['project_key'] or project_key
            link['identity'] = review_identity(link, link['project_key'])
            link['status'] = 'needs_review'
            link.pop(
                'sha256'
            )  # A CSV cannot confer approval of local file contents.
            validate_link(link)
            links.append(link)
    return links


def _copy_path(store, path):
    name = hashlib.sha256(ntpath.normcase(path).encode()).hexdigest()
    return str(Path(os.path.abspath(store)).parent / 'linked-pdfs' / f'{name}.pdf')


def keep_link_copy(link):
    """Keep the app's own copy of a linked PDF, so a folder cleanup cannot lose it."""
    if not link.get('saved_copy') or not link['path']:
        return
    try:
        source, copy = Path(link['path']), Path(link['saved_copy'])
        original = source.stat()
        if copy.is_file():
            kept = copy.stat()
            if (kept.st_size, int(kept.st_mtime)) == (
                original.st_size, int(original.st_mtime)
            ):
                return
        copy.parent.mkdir(parents=True, exist_ok=True)
        with source.open('rb') as stream:
            atomic_write(copy, lambda target: shutil.copyfileobj(stream, target))
        os.utime(copy, (original.st_atime, original.st_mtime))
    except OSError:
        pass  # The link itself still works; the next search tries again.


def import_drawing_list(path, store, project_key, *, cancel=None):
    links = read_drawing_list(path, project_key, cancel=cancel)
    check_search_cancel(cancel)
    connection = _connect(store)
    try:
        with connection:
            connection.execute(
                'CREATE TABLE IF NOT EXISTS drawing_links (identity TEXT, target TEXT, link TEXT, PRIMARY KEY(identity, target))'
            )
            for link in links:
                check_search_cancel(cancel)
                target = (
                    ntpath.normcase(link['path'])
                    if link['path']
                    else link['drawing_number'].upper()
                )
                connection.execute(
                    'INSERT OR REPLACE INTO drawing_links VALUES (?, ?, ?)',
                    (link['identity'], target, json.dumps(link)),
                )
    finally:
        connection.close()
    for link in links:
        keep_link_copy(dict(link, saved_copy=_copy_path(store, link['path'])))
    return len(links)


def read_links(store, errors=None):
    if store is None or not Path(store).exists():
        return []
    connection = _connect(store)
    try:
        if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='drawing_links'"
        ).fetchone():
            return []
        links = []
        for (payload,) in connection.execute('SELECT link FROM drawing_links'):
            # One damaged row is ignored, not allowed to hide the rest
            # (the same rule as read_reviews).
            try:
                link = json.loads(payload)
                validate_link(link)
            except (ValueError, TypeError) as error:
                if errors is not None:
                    errors.append(
                        'Saved drawing catalogue unavailable for one damaged '
                        f'link; the other links are still used: {error}'
                    )
                continue
            if link['path']:
                link['saved_copy'] = _copy_path(store, link['path'])
            links.append(link)
        return links
    finally:
        connection.close()


def validate_link(link):
    if (
        not isinstance(link, dict)
        or any(
            not isinstance(link.get(field), str)
            for field in FIELDS
            if field not in {'pages', 'sha256'}
        )
        or not isinstance(link.get('pages'), list)
        or any(type(page) is not int or page < 1 for page in link['pages'])
        or link.get('identity') != review_identity(link, link['project_key'])
        or (not link['path'] and not link['drawing_number'])
        or link['status'] != 'needs_review'
        or (
            link['path']
            and (
                not Path(link['path']).is_absolute()
                or Path(link['path']).suffix.lower() != '.pdf'
            )
        )
    ):
        raise ValueError('Invalid saved drawing catalogue link')


def apply_drawing_links(
    items, project_key, links, paths, *, cancel=None, siblings=False
):
    """Resolve exact links even when a filename gives no clue about its part.

    With ``siblings``, linked PDFs are also read for rows still without a PDF:
    a shared catalogue linked to one model often documents its variants.
    Only call it after the library search, so it fills gaps instead of
    pre-empting better individual PDFs.
    """
    by_identity = {}
    for link in links:
        by_identity.setdefault(link['identity'], []).append(link)
    available = {}
    for item in items:
        check_search_cancel(cancel)
        item['catalogue_links'] = []
        known = {ntpath.normcase(c['path']): c for c in item['candidates']}
        for link in by_identity.get(
            review_identity(item['bom'], project_key), []
        ):
            check_search_cancel(cancel)
            reason = 'Engineering drawing link; review model and revision'
            if link['path']:
                original = link['path']
                if original not in available:
                    available[original] = Path(original).is_file()
                    if available[original]:
                        keep_link_copy(link)
                copy = link.get('saved_copy')
                if not available[original] and copy and Path(copy).is_file():
                    reason = (
                        f'Saved copy; the linked PDF is gone from {original}. '
                        'Check for a newer revision'
                    )
                    link = dict(link, path=copy)
            pattern = (
                _text_pattern(link['drawing_number'])
                if link['drawing_number']
                else None
            )
            matches = (
                [link['path']]
                if link['path']
                else [
                    str(path)
                    for path in paths
                    if pattern
                    and pattern.search(ntpath.basename(str(path)).upper())
                ]
            )
            found = False
            for path in matches:
                check_search_cancel(cancel)
                if path not in available:
                    available[path] = Path(path).is_file()
                if not available[path]:
                    continue
                found = True
                key = ntpath.normcase(path)
                if key not in known:
                    candidate = dict(
                        path=path,
                        score=0,
                        reason=reason,
                        lookup_kind='catalogue',
                    )
                    item['candidates'].append(candidate)
                    known[key] = candidate
                candidate = known[key]
                candidate['catalogue_link'] = deepcopy(link)
                if link['pages'] and (
                    not candidate.get('pages_hint')
                    or (
                        not candidate.get('manual')
                        and not candidate.get('pdf_review')
                    )
                ):
                    candidate['pages_hint'] = link['pages'][:]
            item['catalogue_links'].append(
                dict(
                    link,
                    availability='available' if found else 'not_accessible',
                )
            )
    if siblings:
        _add_linked_catalogue_matches(
            items, [path for path, ok in available.items() if ok], cancel
        )


def _add_linked_catalogue_matches(items, linked_paths, cancel):
    """Suggest a linked PDF for another row only when its model is printed inside."""
    from comparison.all_parts import reference_candidates
    from input.pdf_search import _part_content_identity, _queries

    # A weak match that is never offered as a reference must not block the link.
    waiting = [
        item
        for item in items
        if not reference_candidates(item)
        and not any(c.get('catalogue_link') for c in item['candidates'])
    ]
    queries = _queries(waiting) if linked_paths and waiting else []
    for path in linked_paths:
        if not queries:
            return
        check_search_cancel(cancel)
        try:
            with reading_pdf(path) as document:
                pages = [page.get_text().upper() for page in document]
        except (OSError, RuntimeError, ValueError):
            continue  # An unreadable link stays reported on its own row.
        digest = file_digest(path)
        remaining = []
        for item, brands, keys in queries:
            identifiers, numbers, rejection = _part_content_identity(
                Path(path),
                pages,
                keys,
                manufacturer_info=item['bom'].get('manufacturer_info', ''),
            )
            if (
                not identifiers
                or rejection
                # Already listed for this row, perhaps rejected by the user.
                or any(c['path'] == path for c in item['candidates'])
            ):
                remaining.append((item, brands, keys))
                continue
            item['candidates'].append(
                dict(
                    path=path,
                    score=0,
                    reason=', '.join(identifiers)
                    + ' found inside a PDF linked to another part; '
                    'check model and revision',
                    lookup_kind='linked_catalogue',
                    linked_catalogue=True,
                    pages_hint=numbers,
                    matched_terms=identifiers,
                    content_identifiers=identifiers,
                    identity_pages=numbers,
                    identity_in_content=True,
                    identity_rejection='',
                    content_sha256=digest,
                    content_path=path,
                    part_document=True,
                    reference_only=True,
                    comparison_eligible=False,
                    verified=False,
                )
            )
        queries = remaining


def export_drawing_list(path, project, store):
    """Include unfilled BOM rows so engineers can return a completed request list."""
    links = read_links(store)
    reviews = read_reviews(store)
    rows, seen = [], set()
    for item in project['items']:
        identity = review_identity(item['bom'], project['bom']['sha256'])
        entries = [link for link in links if link['identity'] == identity]
        entries += [
            dict(review, manufacturer_info=item['bom']['manufacturer_info'])
            for review in reviews.get(identity, [])
        ]
        # Project-only approvals are also exportable when no shared store exists.
        entries += item.get('pdf_reviews', [])
        for entry in entries or [{}]:
            row = {field: entry.get(field, '') for field in FIELDS}
            row.update(
                part_number=item['bom']['part_number'],
                manufacturer_info=item['bom']['manufacturer_info'],
            )
            row['pages'] = ','.join(map(str, entry.get('pages', [])))
            row['project_key'] = entry.get(
                'project_key', project['bom']['sha256']
            )
            key = tuple(str(row[field]) for field in FIELDS)
            if key not in seen:
                rows.append(row)
                seen.add(key)
    target = Path(os.path.abspath(path))
    protected = {ntpath.normcase(os.path.abspath(project['bom']['path']))}
    protected.update(
        ntpath.normcase(os.path.abspath(c['path']))
        for item in project['items']
        for c in item['candidates']
    )
    if store is not None:
        protected.add(ntpath.normcase(os.path.abspath(store)))
    if (
        target.suffix.lower() != '.csv'
        or ntpath.normcase(str(target)) in protected
    ):
        raise ValueError('Save the drawing list to a separate .csv file')
    # Keep the original CSV intact if writing the replacement fails.
    def write(stream):
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(
            {key: excel_text(value) for key, value in row.items()}
            for row in rows
        )

    atomic_write(target, write, mode='w', newline='', encoding='utf-8-sig')
    return len(rows)


def discovery_reason(item):
    if item.get('source_conflicts'):
        return 'BOM/material model conflict; resolve the source model first.'
    if item.get('confirmed_pdf'):
        return 'Reviewed model/revision and PDF pages. Verify mounting measurements separately.'
    candidates = [
        c
        for c in item['candidates']
        if not c.get('rejected')
        and not c.get('drawing_rejection', '').startswith('Unable to read')
    ]
    if any(c.get('catalogue_link') for c in candidates):
        return 'Engineering drawing link found; open the PDF and review its model, revision and pages.'
    if any(
        link['availability'] == 'not_accessible'
        for link in item.get('catalogue_links', [])
    ):
        return 'Catalogue drawing unavailable; request the PDF or access from engineering.'
    if candidates:
        return 'Choose a drawing and review the exact model/revision; suggestions are not approvals.'
    if item['candidates']:
        return 'Existing candidates were rejected or unreadable; choose another drawing or request the correct PDF.'
    return 'Not found in accessible folders. Request a drawing link or PDF from engineering.'


def evaluate_drawing_search(project, reference_csv, *, cancel=None):
    """Measure top-two retrieval against supplied known answers, not ranking points."""
    from comparison.pdf_choices import visible_pdf_choices

    references = read_drawing_list(
        reference_csv, project['bom']['sha256'], cancel=cancel
    )
    expected = {}
    for link in references:
        if link['path']:
            expected.setdefault(link['identity'], set()).add(link['path'])
    items = {}
    for item in project['items']:
        items.setdefault(
            review_identity(item['bom'], project['bom']['sha256']), item
        )
    tested = available = hits = 0
    hashes = {}

    def digest(path):
        check_search_cancel(cancel)
        if path not in hashes:
            try:
                hashes[path] = file_digest(path)
            except OSError:
                hashes[path] = None
        return hashes[path]

    for identity, paths in expected.items():
        if identity not in items:
            continue
        tested += 1
        known = {digest(path) for path in paths} - {None}
        if not known:
            continue
        available += 1
        item = items[identity]
        choices = visible_pdf_choices(
            item['candidates'],
            bom=item['bom'],
            shortlist=item.get('pdf_shortlist'),
            part_drawings_only=project.get('pdf_discovery_only', False),
            pinned=[item['confirmed_pdf']['path']]
            if item.get('confirmed_pdf')
            else [],
        )[:2]
        hits += any(digest(c['path']) in known for _, c in choices)
    return dict(
        tested_parts=tested,
        accessible_parts=available,
        unavailable_parts=tested - available,
        top_two_hits=hits,
        top_two_rate=hits / available if available else None,
        unmatched_reference_parts=len(expected.keys() - items.keys()),
    )
