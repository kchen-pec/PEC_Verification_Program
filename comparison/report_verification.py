"""Turn report references into independent, unapproved dimension checks."""

from copy import deepcopy
from collections import Counter
from decimal import Decimal
from pathlib import Path
import re
import sqlite3

from comparison.all_parts import (
    _explicit_report_link,
    database_pdf,
    import_parts_pdf,
    report_reference,
)
from input.bom_lookup import DEFAULT_SEARCH_ROOTS
from input.pdf_catalogue import check_search_cancel
from input.pdf_dimensions import file_digest, select_pages
from input.pdf_open import reading_pdf


def is_parts_report(path):
    """Identify exported reports by their embedded manifest, never their filename."""
    if Path(path).suffix.lower() != '.pdf':
        return False

    try:
        with reading_pdf(path) as document:
            return 'PEC All Parts.json' in document.embfile_names()
    except (OSError, ValueError, RuntimeError):
        return False


def _with_current_dimension_pages(candidate, filename):
    """Add cutout pages that today's page finder sees.

    A report keeps the pages found when it was made; older rules can miss the
    page that prints the cutout (e.g. "...variant: 130.8 x 86.8 mm"). Pages are
    only added, never removed, and nothing is approved.
    """
    from input.pdf_search import dimensional_pages

    stored = candidate.get('dimension_pages') or []
    if not isinstance(stored, list) or any(
        type(p) is not int or p < 1 for p in stored
    ):
        return candidate
    try:
        with reading_pdf(filename) as document:
            # shortcut: large catalogues are skipped to keep import fast; raise
            # the limit if their cutout pages are missed.
            if len(document) > 60:
                return candidate
            texts = [page.get_text() for page in document]
    except (OSError, ValueError, RuntimeError):
        return candidate
    found = dimensional_pages(Path(filename), texts)[0]
    if set(found) <= set(stored):
        return candidate
    return dict(candidate, dimension_pages=sorted(set(stored) | set(found)))


def _model_pages(candidate, filename):
    mounting = candidate.get('mounting_pages') or []
    if not isinstance(mounting, list) or any(
        type(p) is not int or p < 1 for p in mounting
    ):
        mounting = []
    pages = candidate.get('pages_hint') or None
    if pages is not None and (
        candidate.get('manual') or candidate.get('pdf_review')
    ):
        return pages
    if candidate.get('report_page_scope'):
        return pages
    if pages is None and candidate.get('identity_in_content') is True:
        pages = candidate.get('identity_pages') or None
    if pages is not None and (
        not isinstance(pages, list)
        or any(type(p) is not int or p < 1 for p in pages)
    ):
        return pages
    dimensional = candidate.get('dimension_pages') or []
    if not isinstance(dimensional, list) or any(
        type(p) is not int or p < 1 for p in dimensional
    ):
        return dimensional
    selected = set(pages or []) | set(mounting) | set(dimensional)
    if (
        candidate.get('family_reference')
        or candidate.get('identity_in_content') is True
    ):
        import pymupdf

        try:
            with reading_pdf(filename) as document:
                contents = document.get_toc()
                found_section = False
                for index, (level, title, first) in enumerate(contents):
                    if not 1 <= first <= len(document) or not re.search(
                        r'\b(?:DIMENSION(?:S|AL)?|DRILLING|CUT[ -]?OUT|MOUNTING|MECHANICAL|HOLE\s+PATTERN)\b',
                        title,
                        re.I,
                    ):
                        continue
                    found_section = True
                    last = next(
                        (
                            page
                            for depth, _, page in contents[index + 1 :]
                            if depth <= level and page > first
                        ),
                        len(document) + 1,
                    )
                    selected.update(range(first, min(last, len(document) + 1)))
                if (
                    candidate.get('family_reference')
                    and pages is None
                    and not found_section
                ):
                    return None
        except (OSError, ValueError, RuntimeError):
            return None
    # Filename page notes can identify mounting pages that omit the model code.
    hint = re.search(
        r'\b(?:pgs?|pages?)\.?\s*(\d+(?:\s*[-+,;&]\s*\d+)*)',
        Path(filename).stem,
        re.I,
    )
    if hint:

        try:
            with reading_pdf(filename) as document:
                named = select_pages(
                    re.sub(r'[+;&]', ',', hint[1]), len(document)
                )
            selected.update(named)
        except (OSError, ValueError, RuntimeError):
            return candidate.get('pages_hint') or None
    return sorted(selected) or None


def report_jobs(
    path,
    directory,
    *,
    progress=None,
    cancel=None,
    model_pages=False,
    read_scanned=False,
):
    check_search_cancel(cancel)
    digest = file_digest(path)
    manifest = import_parts_pdf(
        path, directory, progress=progress, cancel=cancel, for_verification=True
    )
    roots = manifest.get('report_roots', DEFAULT_SEARCH_ROOTS)
    represented = {row['source'] for row in manifest['records']}
    duplicates = {
        source['path'] for source in manifest.get('duplicate_sources', [])
    }
    represented_hashes = {
        source['sha256']
        for source in manifest['sources']
        if source['path'] in represented
    }
    missing_sources = [
        source['path']
        for source in manifest['sources']
        if source['path'] not in represented | duplicates
        and source['sha256'] not in represented_hashes
    ]
    if manifest.get('search_scope', {}).get('kind') == 'outline':
        missing_sources = []
    from comparison.drawing_catalogue import apply_drawing_links, read_links
    from input.pdf_folder_index import default_index_directory

    try:
        links = read_links(
            default_index_directory().parent / 'reviewed-pdfs.sqlite'
        )
        existing = {
            id(row): {c['path'] for c in row['candidates']}
            for row in manifest['records']
        }
        apply_drawing_links(
            manifest['records'],
            manifest['sources'][0]['sha256'],
            links,
            [],
            cancel=cancel,
        )
        for row in manifest['records']:
            for candidate in row['candidates']:
                if candidate['path'] in existing[id(row)]:
                    continue
                if not database_pdf(candidate, roots):
                    continue
                check_search_cancel(cancel)
                try:
                    candidate.update(
                        manual=True,
                        reference_only=True,
                        verified=False,
                        comparison_eligible=False,
                        content_sha256=file_digest(candidate['path']),
                        content_path=candidate['path'],
                    )
                except (OSError, ValueError) as error:
                    candidate['verification_error'] = str(error)
    except (OSError, ValueError, sqlite3.DatabaseError) as error:
        if progress:
            progress(f'Saved drawing references unavailable: {error}')
    jobs, row_ids, screened = [], set(), {}
    for row in manifest['records']:
        check_search_cancel(cancel)
        if row['id'] in row_ids:
            raise ValueError(
                'Duplicate part row identifiers in All Parts report.'
            )
        row_ids.add(row['id'])
        context = {
            key: deepcopy(row.get(key))
            for key in (
                'id',
                'origin',
                'bom',
                'source',
                'material_evidence',
                'component_type',
                'source_conflicts',
                'verification_excluded_reason',
                'outline_tags',
                'not_in_bom',
            )
        }
        tags = context.get('outline_tags') or []
        if not isinstance(tags, list) or any(
            not isinstance(tag, str) for tag in tags
        ):
            raise ValueError('Invalid outline tags in All Parts report.')
        context['outline_tags'] = tags
        if 'detail_links' in row:
            context['detail_links'] = deepcopy(row['detail_links'])
        if missing_sources:
            context['unrepresented_sources'] = missing_sources
        eligible = [
            c
            for c in row['candidates']
            if database_pdf(c, roots)
            or _explicit_report_link(c, row['bom'], row.get('catalogue_links'))
        ]
        references = []
        for candidate in eligible:
            check_search_cancel(cancel)
            try:
                selected = report_reference(
                    dict(row, candidates=[candidate]), roots,
                    cancel=cancel, screened=screened,
                )
            except (OSError, ValueError, RuntimeError) as error:
                selected = dict(candidate, verification_error=str(error))
            if selected is not None:
                references.append(selected)
            elif candidate.get('rejected') or candidate.get('verification_error'):
                references.append(candidate)
        if len(references) > 1:
            from comparison.all_parts import drop_undimensioned
            from input.pdf_search import read_mounting_drawing

            for index, candidate in enumerate(references):
                # A stored False may come from an older, stricter rule.
                if not candidate.get('mounting_drawing'):
                    references[index] = dict(
                        candidate,
                        mounting_drawing=read_mounting_drawing(
                            candidate['path']
                        ),
                    )
            references = drop_undimensioned(references)
        if not references:
            references = [None]
        seen = set()
        row_context = context
        for candidate in references:
            context = deepcopy(row_context)
            job = dict(
                path=str(path),
                report_row=context,
                report_path=str(path),
                report_sha256=digest,
            )
            if candidate is None:
                skipped = bool(
                    row['candidates'] or row.get('report_skip_reason')
                )
                job.update(
                    error=row.get('report_skip_reason')
                    or (
                        'No dimensioned PDF found in the database folders; comparison skipped.'
                        if skipped
                        else 'No PDF was found for this report row.'
                    ),
                    report_status='NO DIMENSIONED PDF'
                    if skipped
                    else 'PDF MISSING',
                )
            else:
                if candidate.get('rejected'):
                    filename = candidate['path']
                elif manifest['pec_all_parts_version'] == 2:
                    from comparison.all_parts_report import reference_path

                    filename = str(reference_path(candidate))
                else:
                    filename = candidate['path']
                if not (
                    candidate.get('rejected')
                    or candidate.get('manual')
                    or candidate.get('pdf_review')
                    or candidate.get('report_page_scope')
                ):
                    candidate = _with_current_dimension_pages(candidate, filename)
                pages = candidate.get('pages_hint') or None
                found = [
                    p
                    for key in ('dimension_pages', 'mounting_pages')
                    for p in candidate.get(key) or []
                ]
                # Hints can name only the model page; add pages with found
                # dimensions, but never widen a reviewed or manual selection.
                if (
                    isinstance(pages, list)
                    and found
                    and all(type(p) is int and p > 0 for p in found)
                    and not candidate.get('manual')
                    and not candidate.get('pdf_review')
                ):
                    pages = sorted(set(pages) | set(found))
                if (
                    model_pages
                    and not candidate.get('rejected')
                    and not candidate.get('verification_error')
                ):
                    pages = _model_pages(candidate, filename)
                key = (
                    filename,
                    repr(pages),
                    repr(
                        candidate.get('sha256')
                        or candidate.get('content_sha256')
                    ),
                )
                context['reference_pdf'] = dict(
                    path=filename,
                    pages=pages,
                    sha256=candidate.get('sha256')
                    or candidate.get('content_sha256'),
                )
                context['reference_review_required'] = bool(
                    candidate.get('dimension_review_required')
                    or candidate.get('reference_only')
                    or candidate.get('report_reference_only')
                    or candidate.get('identity_in_content') is False
                    or candidate.get('family_reference')
                    or candidate.get('lookup_kind')
                    in {'type_reference', 'outline_type_reference'}
                )
                context['reference_model_unconfirmed'] = bool(
                    candidate.get('pdf_review', {}).get('status') != 'approved'
                    and candidate.get('identity_in_content') is False
                    and (
                        candidate.get('family_reference')
                        or candidate.get('lookup_kind')
                        in {'type_reference', 'outline_type_reference'}
                    )
                )
                if context['reference_review_required']:
                    context['reference_review_notes'] = [
                        'Reference PDF requires model or dimension review; matching numbers do not approve the part or physical placement.'
                    ]
                if context['reference_model_unconfirmed']:
                    context['reference_review_notes'].append(
                        'Confirm the ordered model before reading more scanned geometry from this family/type reference. Native values are retained for review.'
                    )
                if key in seen:
                    continue
                seen.add(key)
                job.update(
                    path=filename,
                    spec=dict(
                        part_number=str(
                            row['bom'].get('part_number')
                            or row['bom'].get('manufacturer_info')
                            or row['bom'].get('item')
                            or row['id']
                        ),
                        pages=pages,
                        sha256=candidate.get('sha256')
                        or candidate.get('content_sha256'),
                        # Only these pages, scanned pages and pages naming
                        # dimensions are OCR'd; manual picks read everything.
                        **(
                            {}
                            if candidate.get('manual') or candidate.get('pdf_review')
                            else {'scan_pages': sorted({p for p in found if type(p) is int})}
                        ),
                    ),
                )
                if candidate.get('rejected'):
                    job.update(
                        error='This PDF reference was rejected; choose another drawing.',
                        report_status='REJECTED',
                    )
                elif candidate.get('verification_error'):
                    job.update(
                        error=candidate['verification_error'],
                        report_status='PDF UNAVAILABLE',
                    )
                elif pages is not None and (
                    not isinstance(pages, list)
                    or any(type(p) is not int or p < 1 for p in pages)
                ):
                    job.update(
                        error='Invalid page hints in report reference.',
                        report_status='INVALID PAGES',
                    )
                elif not read_scanned and candidate.get(
                    'dimension_review_required'
                ):
                    job.update(
                        error='PDF reference is available, but its mounting dimensions have not been checked. Enable Read scanned PDFs and compare again to include it.',
                        report_status='NO DIMENSIONED PDF',
                    )
            jobs.append(job)
    if not jobs:
        raise ValueError('This report has no part rows to verify.')
    if file_digest(path) != digest:
        raise ValueError(
            'All Parts report changed while loading; import it again.'
        )
    return jobs


def _component_scopes(panel, part, row):
    """Suggest component footprints in composite details; never approve a fit."""
    from comparison.detail_part import (
        mark_stacked_minus_zero,
        measurement_key,
        non_mounting_feature,
        part_fits_panel,
    )

    description = re.sub(
        r'\s+', ' ', row.get('bom', {}).get('description', '').upper()
    )
    if part.get('source', {}).get('format') != 'PDF' or 'DOOR' in description:
        return {}
    control = 'CONTROL SWITCH' in description
    pilot = 'PILOT LIGHT' in description
    ground = 'GROUND PAD' in description
    outlet = bool(re.search(r'GROUND FAULT.*OUTLET|GFCI|\bGFR\b', description))
    latch = (
        row.get('component_type') or row.get('bom', {}).get('component_type')
    ) == 'latch'
    rectangular = outlet or bool(
        re.search(
            r'ANNUNCIATOR|AUTOMATION CONTROLLER|COUNTER|HMI|DISPLAY|OUTLET',
            description,
        )
    )
    if not (control or pilot or rectangular or ground or latch):
        return {}
    candidates = [
        item
        for item in [
            *mark_stacked_minus_zero(
                part.get('measurements', []),
                part.get('measurements', []) + part.get('unresolved_dimensions', []),
            ),
            *mark_stacked_minus_zero(
                part.get('unresolved_dimensions', []),
                part.get('measurements', []) + part.get('unresolved_dimensions', []),
            ),
        ]
        if item.get('value') is not None
        and not item.get('bare_integer')
        and not item.get('parse_incomplete')
        and not non_mounting_feature(item)
    ]

    def reading(item):
        try:
            required = measurement_key(item)
            if required[2] != 'mm' or not item['value']:
                return None
            for candidate in candidates:
                if candidate.get('unit'):
                    if measurement_key(candidate)[2] != 'mm':
                        continue
                    checked = candidate
                elif mounting or ground:
                    # A unitless mounting figure is read in the panel's units.
                    checked = dict(candidate, unit=item.get('unit'))
                else:
                    continue
                if (
                    mounting
                    and item.get('category') == 'diameter'
                    and checked.get('category') == 'linear'
                ):
                    # Drilling plans often lose the diameter glyph in text;
                    # this only suggests a candidate, never approves it.
                    checked = dict(checked, category='diameter')
                # Same feature kind; panel size within the part's tolerance.
                if not part_fits_panel(checked, item):
                    continue
                amount = candidate.get('quantity', 1)
                if amount < item.get('quantity', 1) and (
                    candidate.get('verified') or amount != 1
                ):
                    continue
                return candidate
        except (ValueError, TypeError, ArithmeticError):
            return None
        return None

    mounting = any(
        re.search(r'CUTOUT|DRILLING|MOUNTING HOLE', item.get('text', ''), re.I)
        for page in part.get('pages', [])
        for item in page.get('text', [])
    )
    scopes = {}
    for name, detail in panel['details'].items():
        values = detail.get('measurements', [])
        selected = []
        if ground:
            selected = (
                values
                if len(values) >= 3
                and any(item.get('category') == 'diameter' for item in values)
                else []
            )
        elif latch:
            holes = [
                item for item in values if item.get('category') == 'diameter'
            ]
            if len(holes) == 1 and holes[0].get('quantity', 1) == 1:
                selected = values
        elif rectangular:
            selected = [
                item
                for item in values
                if item.get('category') == 'linear'
                and re.search(
                    'CUTOUT',
                    str(item.get('feature', ''))
                    + str(item.get('display_value', '')),
                    re.I,
                )
            ]
            if len(selected) < 2:
                continue
        elif control and mounting:
            holes = [
                item for item in values if item.get('category') == 'diameter'
            ]
            shafts = [
                item
                for item in holes
                if item.get('quantity', 1) == 1 and reading(item)
            ]
            if len(shafts) != 1:
                continue
            mounts = [
                item
                for item in holes
                if item.get('quantity', 1) >= 2
                and item['value'] < shafts[0]['value']
                and reading(item)
            ]
            if not mounts:
                continue
            selected = [shafts[0], *mounts]
        elif pilot and mounting:
            holes = [
                item for item in values if item.get('category') == 'diameter'
            ]
            if holes:
                largest = max(holes, key=lambda item: item['value'])
                selected = [dict(largest, quantity=1)]
        linear = [item for item in selected if item.get('category') == 'linear']
        type_only = (
            (
                outlet
                and len(selected) >= 4
                and any(
                    item.get('category') == 'diameter'
                    and item.get('quantity', 1) == 4
                    for item in values
                )
            )
            or (
                ground
                and len(linear) >= 2
                and all(reading(item) for item in linear)
            )
            or (latch and bool(selected))
        )
        readings = [reading(item) for item in selected]
        complete = bool(selected) and all(readings)
        if complete:
            pages = {
                item.get('source', {}).get('page') for item in readings
            } - {None}
            counts = Counter(id(item) for item in readings)
            complete = len(pages) <= 1 and all(
                counts[id(item)] <= item.get('quantity', 1) for item in readings
            )
        if selected and (complete or type_only):
            scoped = dict(deepcopy(detail), measurements=deepcopy(selected))
            scoped['_type_only'] = type_only and not complete
            scoped['_units_unknown'] = complete and any(
                not item.get('unit') for item in readings
            )
            for section in (
                'hole_callouts',
                'thread_callouts',
                'unresolved_dimensions',
                'invalid_measurements',
                'unverified_measurements',
            ):
                scoped[section] = []
            scopes[name] = scoped
    return scopes


def compare_record(panel, record, *, comparison_mode, comparison_scope):
    """Compare one loaded part with the panel. The UI's only way to do it.

    A record carrying a report_row always follows the report rules, which set
    their own mode and scope, so no screen can choose the wrong comparison.
    """
    from comparison.bom_measurement_checks import numeric_part
    from comparison.detail_part import compare_all_details

    if 'report_row' not in record:
        return compare_all_details(
            panel, record['part'], comparison_mode=comparison_mode,
            comparison_scope=comparison_scope,
        )
    numeric, has_values = numeric_part(record['part'], all_dimensions=True)
    return compare_report_part(
        panel, numeric, record['report_row'],
        comparison_mode='displayed_values' if has_values else 'verified',
    )


def compare_report_part(panel, part, row, *, comparison_mode='verified'):
    """Scope source-linked components to their own panel features, without approval."""
    from comparison.component_assignment import SECTIONS, requirements
    from comparison.detail_part import clean_match, compare_all_details

    links = row.get('detail_links')
    if row.get('verification_excluded_reason') or row.get(
        'reference_model_unconfirmed'
    ):
        # Still compare so the numbers are visible; the conflict or the
        # unconfirmed model keeps it unapproved.
        comparison = compare_report_part(
            panel, part,
            dict(
                row,
                verification_excluded_reason=None,
                reference_model_unconfirmed=False,
            ),
            comparison_mode=comparison_mode,
        )
        reason = row.get('verification_excluded_reason')
        comparison['notes'] = [*comparison.get('notes', []), *([reason] if reason else [])]
        comparison['status'] = 'REVIEW'
        comparison['matching_details'] = []
        for check in comparison['results'].values():
            # Never satisfies a detail: assignment code treats that as met.
            check['conflict_values_match'] = clean_match(check)
            check['requirements_satisfied'] = False
            if check.get('status') == 'PASS':
                check['status'] = 'REVIEW'
            check['geometry_verified'] = False
            check['notes'].append(
                'Source conflict: confirm which model is ordered before using this result.'
                if reason
                else 'Model not confirmed: this reference is a family or type sheet. Confirm the ordered model before using this result.'
            )
        return comparison
    if links is None:
        comparison = compare_all_details(
            panel, part, comparison_mode=comparison_mode,
            comparison_scope='cutout_diameter',
        )
        for name, detail in _component_scopes(panel, part, row).items():
            if comparison['results'][name].get('requirements_satisfied'):
                continue
            check = compare_all_details(
                dict(panel, details={name: detail}),
                part,
                comparison_mode=comparison_mode,
                comparison_scope='cutout_diameter',
            )['results'][name]
            check.update(
                association_status='TYPE_CANDIDATE'
                if detail.get('_type_only')
                else 'UNITS_CANDIDATE'
                if detail.get('_units_unknown')
                else 'PATTERN_CANDIDATE',
                geometry_verified=False,
                requirements_satisfied=False,
                status='REVIEW',
                component_role=row.get('bom', {}).get('description', ''),
            )
            check['notes'].append(
                'Component footprint candidate only. Nominal values round to panel display precision; verify units, hole counts, model and physical placement. This is not a dimensional approval.'
            )
            if detail.get('_type_only'):
                check['notes'].append(
                    'Source device type or layout numbers suggest this detail, but the complete cutout or hole/thread pattern is unavailable. No dimensional fit was established; check the exact mounting drawing and units.'
                )
            if detail.get('_units_unknown'):
                check['notes'].append(
                    'The mounting drawing has the same nominal number pattern but does not establish units. This identifies a drawing to review, not compatible dimensions. Confirm the source units before comparison.'
                )
            comparison['results'][name] = check
        return comparison
    if not isinstance(links, dict) or not isinstance(
        links.get('details'), dict
    ):
        raise ValueError('Invalid report detail associations.')
    sources = panel.get('sources') or [panel.get('source', {})]
    if not any(
        source.get('sha256') == links.get('panel_sha256') for source in sources
    ) or not links.get('panel_sha256'):
        raise ValueError(
            'Report detail associations belong to a different panel DXF; use the matching panel or rebuild the report.'
        )
    scoped = {}
    for name, link in links['details'].items():
        matches = [
            key
            for key, detail in panel.get('details', {}).items()
            if (key == name or detail.get('detail_name') == name)
            and detail.get('source', panel.get('source', {})).get('sha256')
            == links['panel_sha256']
        ]
        if len(matches) != 1:
            raise ValueError(
                f'Report detail not found or ambiguous in its source panel: {name}'
            )
        if (
            not isinstance(link, dict)
            or not isinstance(link.get('requirements'), dict)
            or not link['requirements']
        ):
            raise ValueError(f'Invalid component requirements for {name}.')
        resolved_name = matches[0]
        original = panel['details'][resolved_name]
        items = requirements(original)
        requested = link['requirements']
        if set(requested) - set(items):
            raise ValueError(
                f'Report component features changed in {name}; rebuild its associations.'
            )
        detail = deepcopy(original)
        for section in SECTIONS + ('unverified_measurements',):
            detail[section] = []
        for key, amount in requested.items():
            section, item = items[key]
            if (
                type(amount) is not int
                or amount < 1
                or amount > item.get('quantity', 1)
            ):
                raise ValueError(
                    f'Invalid component quantity for {name}: {key}'
                )
            detail[section].append(dict(deepcopy(item), quantity=amount))
        scoped[resolved_name] = detail
    comparison = (
        compare_all_details(
            dict(panel, details=scoped),
            part,
            comparison_mode=comparison_mode,
            comparison_scope='cutout_diameter',
        )
        if scoped
        else {
            'schema_version': 1,
            'part_number': part['part_number'],
            'comparison_mode': comparison_mode,
            'status': 'NOT_APPLICABLE',
            'matching_details': [],
            'results': {},
        }
    )
    comparison['source_details'] = list(scoped)
    for check in comparison['results'].values():
        check['association_status'] = 'SOURCE_LINKED'
        check['geometry_verified'] = False
        check['notes'].append(
            'Source-linked component features only; model, source conflicts and physical placement still require review.'
        )
    return comparison


MATCH_STATUSES = {
    'VALUES MATCH', 'VALUES MATCH / REVIEW', 'PARTIAL MATCH',
    'POSSIBLE MATCH', 'CHECK UNITS',
}


# Reasons that leave the numbers matching with nothing to look at: unread PDF
# pages, and PDF readings nobody has approved.
ROUTINE_REASONS = {
    'PDF part page coverage and applicability require review',
    'matching part measurements require review',
}


def _nothing_to_review(result, detail):
    """No Review row and nothing missing for this detail."""
    return not (
        set(detail.get('review_reasons', [])) - ROUTINE_REASONS
        or any(detail.get('pending_review', {}).values())
        or any(detail.get('extra_in_part', {}).values())
        or any(
            detail.get('panel_quality', {}).get(group)
            for group in ('invalid', 'unverified', 'unresolved')
        )
        or result['comparison'].get('ocr_error')
        or result.get('report_row', {}).get('source_conflicts')
    )


_ROW_ORDER = (
    'VALUES MATCH',
    'VALUES MATCH / REVIEW',
    'PARTIAL MATCH',
    'POSSIBLE MATCH',
)


def status_rank(status):
    """How good a part status is for its row; lower is better."""
    return _ROW_ORDER.index(status) if status in _ROW_ORDER else len(_ROW_ORDER)


def detail_row_status(checks):
    """Status of a detail from (report row id, status) of each PDF check.

    PDFs of one row are alternatives, so the best counts. Different rows are
    different parts, so the worst row decides.
    """
    best = {}
    for row, status in checks:
        rank = status_rank(status)
        best[row] = min(rank, best.get(row, rank))
    return (*_ROW_ORDER, 'REVIEW')[max(best.values(), default=len(_ROW_ORDER))]


def report_result_status(result, detail_name=None):
    if result.get('error'):
        return result.get('report_status', 'ERROR / REVIEW')
    row = result.get('report_row', {})
    flag = (
        'SOURCE CONFLICT'
        if row.get('verification_excluded_reason')
        else 'MODEL REVIEW'
        if row.get('reference_model_unconfirmed')
        else None
    )
    if flag is None:
        return _measurement_status(result, detail_name)
    # The flag stays first; a numeric result is shown beside it, never instead.
    if not result.get('comparison', {}).get('results'):
        return flag
    base = _measurement_status(result, detail_name)
    checks = result['comparison']['results']
    if any(
        c.get('conflict_values_match')
        for c in ([checks.get(detail_name, {})] if detail_name else checks.values())
    ):
        base = 'VALUES MATCH'
    return f'{flag} / {base}' if base in MATCH_STATUSES else flag


def _measurement_status(result, detail_name=None):
    from comparison.detail_part import clean_match

    if result.get('comparison', {}).get('ocr_scope_required'):
        return 'CHOOSE PDF PAGES'
    part = result['part']
    needs_ocr = result['comparison'].get('needs_ocr', False)
    if not any(
        part.get(key)
        for key in ('measurements', 'unresolved_dimensions', 'thread_callouts')
    ):
        return 'NEEDS OCR' if needs_ocr else 'NO DIMENSIONS'
    checks = result['comparison']['results']
    details = (
        [checks[detail_name]] if detail_name is not None else checks.values()
    )
    details = list(details)
    met = [d for d in details if d.get('requirements_satisfied')]
    if met:
        clean = [d for d in met if clean_match(d)]
        # An unconfirmed reference alone no longer asks for review.
        if not clean or (
            result.get('report_row', {}).get('reference_review_required')
            and not any(_nothing_to_review(result, d) for d in clean)
        ):
            return 'VALUES MATCH / REVIEW'
        return 'VALUES MATCH'
    if any(d.get('association_status') == 'TYPE_CANDIDATE' for d in details):
        return 'NEEDS DIMENSIONS'
    if any(d.get('association_status') == 'UNITS_CANDIDATE' for d in details):
        return 'CHECK UNITS'
    if any(d.get('association_status') == 'PATTERN_CANDIDATE' for d in details):
        return 'POSSIBLE MATCH'
    # Same order as bom_auto_compare._result_status.
    if any(
        any(d.get('pending_review', {}).values())
        and not any(d.get('missing_from_part', {}).values())
        for d in details
    ):
        return 'POSSIBLE MATCH'
    if any(
        any(d.get('matched', {}).values())
        or any(d.get('pending_review', {}).values())
        for d in details
    ):
        return 'PARTIAL MATCH'
    return (
        'NEEDS OCR'
        if needs_ocr
        else 'CHECK DIMENSIONS'
        if result['comparison'].get('source_details')
        else 'NO MATCH / REVIEW'
    )


