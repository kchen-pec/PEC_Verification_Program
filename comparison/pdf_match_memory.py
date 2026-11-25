"""Durable identity reviews, separate from disposable search and OCR caches."""

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from input.bom_lookup import _manufacturer_parts
from input.pdf_dimensions import file_digest, select_pages, PdfExtractionCancelled


def review_identity(row, project_key):
    manufacturer, model = _manufacturer_parts(row.get('manufacturer_info', ''))
    # A generic description/internal number alone must not teach another project.
    scope = (
        ''
        if manufacturer
        and len(re.sub(r'\W', '', model)) >= 4
        and re.search(r'\d', model)
        else project_key
    )
    return hashlib.sha256(
        json.dumps(
            [
                row.get('part_number', '').strip().upper(),
                ' '.join(row.get('manufacturer_info', '').upper().split()),
                scope,
            ]
        ).encode()
    ).hexdigest()


def validate_review(review):
    if (
        not isinstance(review, dict)
        or review.get('status') not in {'approved', 'rejected'}
        or any(
            not isinstance(review.get(key), str)
            for key in (
                'path',
                'model',
                'revision',
                'review_note',
                'checked_at',
                'part_identity',
            )
        )
        or not review['path'].lower().endswith('.pdf')
        or not re.fullmatch('[a-f0-9]{64}', str(review.get('sha256', '')))
        or not re.fullmatch('[a-f0-9]{64}', review['part_identity'])
        or not review['review_note'].strip()
        or not isinstance(review.get('pages'), list)
        or not review['pages']
        or any(type(page) is not int or page < 1 for page in review['pages'])
    ):
        raise ValueError('Invalid saved PDF match review')
    try:
        if datetime.fromisoformat(review['checked_at']).tzinfo is None:
            raise ValueError('Missing review timezone')
    except ValueError as error:
        raise ValueError('Invalid PDF match review date') from error
    return review


def _connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=2)
    try:
        connection.execute(
            'CREATE TABLE IF NOT EXISTS pdf_reviews (identity TEXT, sha256 TEXT, review TEXT, PRIMARY KEY(identity, sha256))'
        )
    except BaseException:
        connection.close()
        raise
    return connection


def read_reviews(path):
    if path is None or not Path(path).exists():
        return {}
    result = {}
    connection = _connect(path)
    try:
        for identity, digest, payload in connection.execute(
            'SELECT identity, sha256, review FROM pdf_reviews'
        ):
            # One damaged or outdated row is ignored, not allowed to hide the rest.
            try:
                review = validate_review(json.loads(payload))
            except (ValueError, TypeError):
                continue
            if (
                review['part_identity'] != identity
                or review['sha256'] != digest
            ):
                continue
            result.setdefault(identity, []).append(review)
    finally:
        connection.close()
    return result


def remember_review(
    item, source, status, *, project_key='', store=None, model=None, revision=''
):
    link = next(
        (
            c.get('catalogue_link', {})
            for c in item['candidates']
            if c['path'] == source['path']
        ),
        {},
    )
    review = dict(
        source,
        part_number=item['bom'].get('part_number', ''),
        manufacturer_info=item['bom'].get('manufacturer_info', ''),
        project_key=project_key,
        drawing_number=link.get('drawing_number', ''),
        document_type=link.get('document_type', ''),
        status=status,
        model=model
        if model is not None
        else _manufacturer_parts(item['bom']['manufacturer_info'])[1],
        revision=revision.strip(),
        checked_at=datetime.now(timezone.utc).isoformat(),
        part_identity=review_identity(item['bom'], project_key),
    )
    validate_review(review)
    if store is not None:
        connection = _connect(store)
        try:
            with connection:
                connection.execute(
                    'INSERT OR REPLACE INTO pdf_reviews VALUES (?, ?, ?)',
                    (
                        review['part_identity'],
                        review['sha256'],
                        json.dumps(review),
                    ),
                )
        finally:
            connection.close()
    item['pdf_reviews'] = [
        r
        for r in item.get('pdf_reviews', [])
        if r['sha256'] != review['sha256']
    ] + [review]
    for candidate in item['candidates']:
        if candidate['path'] == source['path'] or (
            candidate.get('content_path') == candidate['path']
            and candidate.get('content_sha256') == source['sha256']
        ):
            candidate.update(
                pdf_review=deepcopy(review), rejected=status == 'rejected'
            )
            if candidate['path'] == source['path']:
                candidate.update(
                    content_sha256=source['sha256'], content_path=source['path']
                )
    return review


def reject_bom_pdf(
    item, path, note, *, project_key='', store=None, model=None, revision=''
):
    import pymupdf

    if not any(
        candidate['path'] == str(path) for candidate in item['candidates']
    ):
        raise ValueError('Select a PDF candidate for this BOM item')
    if not note.strip():
        raise ValueError('Enter a reason for rejecting this PDF')
    digest = file_digest(path)
    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ValueError('The part PDF requires a password')
        pages = select_pages('all', len(document))
    if file_digest(path) != digest:
        raise ValueError('Part PDF changed during review; review again')
    review = remember_review(
        item,
        dict(
            path=str(path), sha256=digest, pages=pages, review_note=note.strip()
        ),
        'rejected',
        project_key=project_key,
        store=store,
        model=model,
        revision=revision,
    )
    rejected_paths = {
        c['path'] for c in item['candidates'] if c.get('rejected')
    }
    for key in ('confirmed_pdf', 'auto_pdf'):
        if (item.get(key) or {}).get('path') in rejected_paths or (
            item.get(key) or {}
        ).get('sha256') == digest:
            item.pop(key, None)
    for key in (
        'measurement_comparison',
        'candidate_comparisons',
        'pdf_shortlist',
    ):
        item.pop(key, None)
    return review


def propagate_review(project, review):
    """Update identical part identities in this project without rescanning files."""
    for item in project['items']:
        if (
            review_identity(item['bom'], project['bom']['sha256'])
            != review['part_identity']
        ):
            continue
        item['pdf_reviews'] = [
            r
            for r in item.get('pdf_reviews', [])
            if r['sha256'] != review['sha256']
        ] + [deepcopy(review)]
        paths = {review['path']}
        for candidate in item['candidates']:
            if candidate['path'] in paths or (
                candidate.get('content_path') == candidate['path']
                and candidate.get('content_sha256') == review['sha256']
            ):
                candidate.update(
                    pdf_review=deepcopy(review),
                    rejected=review['status'] == 'rejected',
                )
                paths.add(candidate['path'])
        if review['status'] == 'rejected':
            for key in ('confirmed_pdf', 'auto_pdf'):
                if (item.get(key) or {}).get('path') in paths:
                    item.pop(key, None)
            for key in (
                'measurement_comparison',
                'candidate_comparisons',
                'pdf_shortlist',
            ):
                item.pop(key, None)


def restore_pdf_reviews(items, project_key, saved=None, *, cancel=None):
    """Reuse only exact part identity and current bytes; never restore placement."""
    errors, hashes = [], {}
    for item in items:
        for key in ('confirmed_pdf', 'auto_pdf'):
            source = item.get(key)
            if not source or not source.get('sha256'):
                continue
            if cancel is not None and cancel.is_set():
                raise PdfExtractionCancelled('Restoring PDF reviews canceled')
            try:
                if source['path'] not in hashes:
                    hashes[source['path']] = file_digest(source['path'])
                current = hashes[source['path']]
            except OSError:
                current = None
            if current != source['sha256']:
                item.pop(key, None)
                for result_key in (
                    'measurement_comparison',
                    'candidate_comparisons',
                    'pdf_shortlist',
                ):
                    item.pop(result_key, None)
                errors.append(
                    f"{source['path']}: PDF contents changed or unavailable; review this revision again"
                )
        for candidate in item['candidates']:
            candidate.pop('rejected', None)
            candidate.pop('pdf_review', None)
        identity = review_identity(item['bom'], project_key)
        records = {r['sha256']: r for r in (saved or {}).get(identity, [])}
        for review in item.get('pdf_reviews', []):
            validate_review(review)
            if review['part_identity'] == identity and review[
                'checked_at'
            ] >= records.get(review['sha256'], {}).get('checked_at', ''):
                records[review['sha256']] = review
        if records:
            for candidate in item['candidates']:
                if cancel is not None and cancel.is_set():
                    raise PdfExtractionCancelled(
                        'Restoring PDF reviews canceled'
                    )
                path = candidate['path']
                try:
                    if path not in hashes:
                        hashes[path] = file_digest(path)
                    candidate.update(
                        content_path=path, content_sha256=hashes[path]
                    )
                except OSError as error:
                    errors.append(f'{path}: {error}')
        approved = []
        for review in records.values():
            if cancel is not None and cancel.is_set():
                raise PdfExtractionCancelled('Restoring PDF reviews canceled')
            path = review['path']
            try:
                if path not in hashes:
                    hashes[path] = file_digest(path)
                if hashes[path] != review['sha256']:
                    raise ValueError(
                        'PDF contents changed; review this revision again'
                    )
            except (OSError, ValueError) as error:
                replacement = next(
                    (
                        c['path']
                        for c in item['candidates']
                        if hashes.get(c['path']) == review['sha256']
                    ),
                    None,
                )
                if replacement is None:
                    errors.append(f'{path}: {error}')
                    if (item.get('confirmed_pdf') or {}).get('path') == path:
                        item['confirmed_pdf'] = None
                    continue
                review = dict(review, path=replacement)
                path = replacement
            candidates = [
                c
                for c in item['candidates']
                if c['path'] == path
                or hashes.get(c['path']) == review['sha256']
            ]
            if review['status'] == 'approved':
                import pymupdf

                try:
                    with pymupdf.open(path) as document:
                        if document.needs_pass:
                            raise ValueError(
                                'The reviewed PDF requires a password'
                            )
                        select_pages(review['pages'], len(document))
                except (OSError, ValueError, RuntimeError) as error:
                    errors.append(f'{path}: {error}')
                    if (item.get('confirmed_pdf') or {}).get(
                        'sha256'
                    ) == review['sha256']:
                        item['confirmed_pdf'] = None
                    continue
            if not candidates:
                candidate = dict(
                    path=path,
                    score=100,
                    reason='Saved PDF identity review',
                    manual=True,
                )
                item['candidates'].append(candidate)
                candidates = [candidate]
            for candidate in candidates:
                candidate.update(
                    pdf_review=deepcopy(review),
                    rejected=review['status'] == 'rejected',
                )
                if review['status'] == 'approved':
                    candidate.update(
                        manual=True,
                        pages_hint=review['pages'],
                        part_document=True,
                    )
            if review['status'] == 'approved':
                approved.append(review)
            elif (item.get('confirmed_pdf') or {}).get('sha256') == review[
                'sha256'
            ]:
                item['confirmed_pdf'] = None
            if review['status'] == 'rejected' and (
                item.get('auto_pdf') or {}
            ).get('path') in {c['path'] for c in candidates}:
                item.pop('auto_pdf', None)
        item['pdf_reviews'] = list(records.values())
        if (
            len(approved) == 1
            and not item.get('confirmed_pdf')
            and item.get('required')
            and not item.get('source_conflicts')
        ):
            item['confirmed_pdf'] = dict(
                approved[0],
                part_number=item['bom']['part_number'],
                bom_item=item['bom']['item'],
            )
    return errors
