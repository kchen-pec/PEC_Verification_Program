"""Complete source inventories and reference bundles, without approving fit."""

from copy import deepcopy
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import zipfile

from input.bom_lookup import read_bom_rows, candidate_matches
from output.serialization import create_temp_file
from input.bom_sources import bom_paths
from input.pdf_catalogue import PdfCatalogue, check_search_cancel
from input.pdf_dimensions import file_digest
from input.pdf_folder_index import indexed_pdfs
from input.part_pdf_index import PartPdfIndex, only_unusable_pdfs
from input.pdf_search import (
    _project_document,
    cached_identifier_paths,
    inspect_part_drawings,
    relevant_text_paths,
    search_pdf_text,
    search_scanned_text,
    has_model_reference,
)
from comparison.csv_cells import excel_text
from comparison.pdf_choices import (
    discovery_review,
    manufacturer_model_match,
    part_number_match,
    pdf_priority,
    scanned_part_reference,
    type_part_reference,
    visible_pdf_choices,
)
from input.pdf_open import reading_pdf


def read_parts_lists(path, *, cancel=None):
    """Read native enclosure tables independently of the conservative BOM parser."""
    import pymupdf

    rows = []
    with reading_pdf(path) as document:
        if document.needs_pass:
            raise ValueError(f'Encrypted parts-list PDF: {path}')
        for number, page in enumerate(document, 1):
            check_search_cancel(cancel)
            tables, seen = [], set()
            words = page.get_text('words')
            for label in page.search_for('PARTS LIST'):
                # Drawings below a table can corrupt vector grid detection.
                # Expand only when another item/quantity row continues below it.
                clip = (
                    pymupdf.Rect(
                        label.x0 - 260,
                        label.y0 - 12,
                        label.x1 + 260,
                        label.y1 + 320,
                    )
                    & page.rect
                )
                while True:
                    check_search_cancel(cancel)
                    found = list(page.find_tables(clip=clip).tables)
                    continued, expanded = False, False
                    for table in found:
                        cells = table.extract()
                        for heading, values in enumerate(cells):
                            labels = [
                                ' '.join((v or '').upper().split())
                                for v in values
                            ]
                            if not all(
                                v in labels
                                for v in (
                                    'ITEM',
                                    'QTY',
                                    'PART NUMBER',
                                    'DESCRIPTION',
                                )
                            ):
                                continue
                            item_box = table.rows[heading].cells[
                                labels.index('ITEM')
                            ]
                            qty_box = table.rows[heading].cells[
                                labels.index('QTY')
                            ]
                            gap = (
                                max(
                                    row.bbox[3] - row.bbox[1]
                                    for row in table.rows[heading:]
                                )
                                * 1.5
                            )
                            below = [
                                w
                                for w in words
                                if w[4].isdigit()
                                and table.bbox[3]
                                <= (w[1] + w[3]) / 2
                                <= table.bbox[3] + gap
                            ]
                            continued = any(
                                item_box[0] <= (a[0] + a[2]) / 2 <= item_box[2]
                                and qty_box[0]
                                <= (b[0] + b[2]) / 2
                                <= qty_box[2]
                                and abs(a[1] - b[1]) < gap / 2
                                for a in below
                                for b in below
                            )
                            if continued and clip.y1 < page.rect.y1:
                                clip = pymupdf.Rect(
                                    table.bbox[0] - 1,
                                    clip.y0,
                                    table.bbox[2] + 1,
                                    min(page.rect.y1, clip.y1 + clip.height),
                                )
                                expanded = True
                                break
                        if continued:
                            break
                    if not expanded:
                        break
                for table in found:
                    key = tuple(round(v, 2) for v in table.bbox)
                    if key not in seen:
                        tables.append(table.extract())
                        seen.add(key)
            for cells in tables:
                columns = None
                for heading, values in enumerate(cells):
                    labels = [
                        ' '.join((v or '').upper().split()) for v in values
                    ]
                    if all(
                        label in labels
                        for label in (
                            'ITEM',
                            'QTY',
                            'PART NUMBER',
                            'DESCRIPTION',
                        )
                    ):
                        columns = {
                            key: labels.index(label)
                            for key, label in (
                                ('item', 'ITEM'),
                                ('quantity', 'QTY'),
                                ('part_number', 'PART NUMBER'),
                                ('description', 'DESCRIPTION'),
                            )
                        }
                        break
                if columns is None:
                    continue
                for values in cells[heading + 1 :]:
                    row = {
                        key: ' '.join(str(values[col] or '').split())
                        if col < len(values)
                        else ''
                        for key, col in columns.items()
                    }
                    # Item numbers such as 2A or 10.1 are rows; headers and notes are not.
                    if not re.fullmatch(r'\d+(?:\.\d+)?[A-Za-z]?', row['item']):
                        continue
                    if not all(row.values()):
                        raise ValueError(
                            f'Incomplete parts-list row {row["item"]}, page {number}: {path}'
                        )
                    row.update(page=number, location='', manufacturer_info='')
                    rows.append(row)
    if not rows:
        raise ValueError(
            f'No readable native PARTS LIST tables in {path}. Use the reviewed BOM/material-list workflow for scanned tables.'
        )
    return rows


def collect_parts(
    bom_path, *, material_report=None, parts_lists=(), outline=None, cancel=None
):
    records, sources, duplicates, signatures = [], [], [], {}

    def source(path):
        path = str(Path(path).resolve())
        found = next((s for s in sources if s['path'] == path), None)
        if found is None:
            found = dict(path=path, sha256=file_digest(path))
            sources.append(found)
        return found

    def append(row, origin, src, **extra):
        from comparison.part_discovery import component_kind

        records.append(
            dict(
                id=str(len(records) + 1),
                origin=origin,
                bom=deepcopy(row),
                component_type=component_kind(row.get('description', '')),
                source=src['path'],
                candidates=[],
                **extra,
            )
        )

    for path in bom_paths(bom_path):
        check_search_cancel(cancel)
        src = source(path)
        rows = read_bom_rows(path)
        # Identical source lists are duplicates; quantities across different
        # lists or enclosure variants must never be added together.
        signature = json.dumps(
            [
                {
                    k: v
                    for k, v in row.items()
                    if k not in {'page', 'bom_source'}
                }
                for row in rows
            ],
            sort_keys=True,
        )
        if signature in signatures:
            duplicates.append(
                dict(path=src['path'], same_rows_as=signatures[signature])
            )
        else:
            signatures[signature] = src['path']
            for row in rows:
                append(row, 'BOM', src)
    if material_report:
        if material_report.get('actual_bom', {}).get('sha256') != file_digest(
            bom_path
        ):
            raise ValueError(
                'Material comparison belongs to a different BOM; compare the current sources again.'
            )
        src = source(material_report['material_list']['path'])
        if src['sha256'] != material_report['material_list']['sha256']:
            raise ValueError(
                'Material-list PDF changed; compare its current pages again.'
            )
        from comparison.material_bom import compare_rows

        checked = compare_rows(
            [result['material'] for result in material_report['results']],
            [record['bom'] for record in records if record['origin'] == 'BOM'],
        )
        for result in checked:
            material = result['material']
            linked = result.get('bom') or {}
            if result['status'] == 'DIFFERENCE' and linked:
                for record in records:
                    if record['origin'] == 'BOM' and record['bom'] == linked:
                        record['verification_excluded_reason'] = (
                            'Issued material list specifies a different model; BOM entry retained for audit. '
                            + result['reason']
                            + f" (issued drawing: {material['manufacturer_info']}; BOM: {linked.get('manufacturer_info', '')})"
                        )
            row = dict(
                item=str(material.get('item', '')),
                quantity=str(material.get('quantity', '')),
                part_number=linked.get('part_number', '')
                if result['status'] == 'MATCH'
                else '',
                description=material['description'],
                manufacturer_info=material['manufacturer_info'],
                location=material['device'],
                page=material['source']['page'],
            )
            append(
                row,
                'Outline material list',
                src,
                bom_comparison=result['status'],
                material_evidence=deepcopy(material['source']),
                linked_bom=deepcopy(linked),
                source_conflicts=[result['reason']]
                if result['status'] == 'DIFFERENCE'
                else [],
            )
    for path in dict.fromkeys(map(str, parts_lists)):
        src = source(path)
        for row in read_parts_lists(path, cancel=cancel):
            append(row, 'Enclosure parts list', src)
    if outline and outline.get('component_callouts'):
        from comparison.part_discovery import component_kind

        src = source(outline['path'])
        if src['sha256'] != outline['sha256']:
            raise ValueError(
                'Outline PDF changed; read its current component callouts again.'
            )
        represented = {
            component_kind(record['bom']['description']) for record in records
        }
        seen = set()
        for caption in outline['component_callouts']:
            if (
                caption['kind'] in represented
                or caption['description'] in seen
                or component_kind(caption['description']) in {'warning', 'information'}
            ):
                continue
            seen.add(caption['description'])
            append(
                dict(
                    item='',
                    quantity='',
                    part_number='',
                    location='',
                    manufacturer_info='',
                    description=caption['description'],
                    component_type=caption['kind'],
                    page=caption['source']['page'],
                ),
                'Outline component callout',
                src,
                material_evidence=deepcopy(caption['source']),
            )
    result = dict(
        records=records,
        sources=sources,
        duplicate_sources=duplicates,
        errors=[],
    )
    from comparison.bom_source_checks import check_bom_sources
    from input.bom_sources import bom_metadata

    bom_records = [r for r in records if r['origin'] == 'BOM']
    result['source_issues'] = check_bom_sources(
        [r['bom'] for r in bom_records], bom_metadata(bom_path), material_report
    )
    for issue in result['source_issues']:
        for index in issue['items']:
            bom_records[index].setdefault('source_conflicts', []).append(
                issue['message']
            )
    validate_sources(result, cancel=cancel)
    return result


def validate_sources(result, *, cancel=None):
    for source in result['sources']:
        check_search_cancel(cancel)
        if file_digest(source['path']) != source['sha256']:
            raise ValueError(
                f'Source changed; run the search again: {source["path"]}'
            )


def _individual_part_pdf(candidate, row):
    if candidate.get('family_reference'):
        from comparison.pdf_choices import part_reference

        return part_reference(candidate, row)
    if scanned_part_reference(candidate, row) or type_part_reference(
        candidate, row
    ):
        return not _project_document(Path(candidate['path']), [])
    return (
        not candidate.get('project_document')
        and (
            candidate.get('identity_in_content') is not False
            or candidate.get('manual')
            or candidate.get('pdf_review', {}).get('status') == 'approved'
        )
        and not _project_document(Path(candidate['path']), [])
        and (
            part_number_match(candidate, row)
            or manufacturer_model_match(candidate, row)
            or candidate.get('manual')
            or candidate.get('pdf_review', {}).get('status') == 'approved'
        )
    )


def reference_candidates(record):
    """Only inspected PDFs for this individual part count as available."""
    found = [
        c
        for c in record['candidates']
        if not c.get('rejected')
        and (c.get('part_document') or c.get('reference_only'))
        and _individual_part_pdf(c, record.get('bom', {}))
    ]
    return drop_undimensioned(
        [c for c in found if not _filename_lead(c)] or found
    )


def drop_undimensioned(candidates):
    """Skip a PDF with clearly no mounting dimensions when another has them.

    An approved PDF, or one the user added, always stays.
    """
    if not any(
        not c.get('rejected')
        and (c.get('mounting_drawing') or c.get('dimension_pages'))
        for c in candidates
    ):
        return candidates
    return [
        c
        for c in candidates
        if c.get('mounting_drawing') is not False
        or c.get('pdf_review', {}).get('status') == 'approved'
        or (c.get('manual') and not c.get('catalogue_link'))
    ]


def _filename_lead(candidate):
    """A shared or series drawing known only by filename; anything better wins."""
    return bool(
        candidate.get('family_reference')
        and not candidate.get('identity_pages')
        and not candidate.get('manual')
        and candidate.get('pdf_review', {}).get('status') != 'approved'
    )


def settled_references(record):
    """References good enough to stop searching for a better PDF."""
    return [c for c in reference_candidates(record) if not _filename_lead(c)]


def reference_choices(record):
    """Show every distinct qualified PDF without changing the inventory."""
    candidates = reference_candidates(record)
    return [
        candidate
        for _, candidate in visible_pdf_choices(
            candidates,
            show_more=True,
            pinned=[c['path'] for c in candidates if c.get('manual')],
            bom=record['bom'],
        )
    ]


def database_pdf(candidate, roots):
    from comparison.all_parts_report import reference_path
    from input.bom_lookup import _plain_windows_path

    if candidate.get('linked_catalogue'):
        return True  # The user linked this exact file to a sibling row.
    path = Path(
        os.path.abspath(_plain_windows_path(str(reference_path(candidate))))
    )
    return not any(
        p.casefold() in {'downloads', 'online-pdfs'} for p in path.parts
    ) and any(
        path.is_relative_to(os.path.abspath(_plain_windows_path(str(root))))
        for root in roots
    )


def _reference_identity(row):
    from input.bom_lookup import _compact

    if not isinstance(row, dict) or not all(
        isinstance(row.get(k, ''), str)
        for k in ('part_number', 'manufacturer_info')
    ):
        return None
    part = _compact(row.get('part_number', ''))
    manufacturer = _compact(row.get('manufacturer_info', ''))
    return (
        (part, manufacturer)
        if manufacturer and any(c.isdigit() for c in part)
        else None
    )


def _explicit_report_link(candidate, bom, user_links=()):
    """Retain an already linked engineering copy without approving comparison."""
    from comparison.all_parts_report import reference_path

    link = candidate.get('catalogue_link') or {}
    if not isinstance(link, dict) or not isinstance(link.get('path'), str):
        return False
    path = reference_path(candidate)
    identity = _reference_identity(bom)
    # Download folders stay excluded (see database_pdf) unless the user linked
    # this exact file on the row itself.
    downloaded = any(
        p.casefold() in {'downloads', 'online-pdfs'} for p in path.parts
    )
    return bool(
        (
            not downloaded
            or any(
                isinstance(l, dict) and Path(str(l.get('path', ''))) == path
                for l in user_links or ()
            )
        )
        and identity
        and identity == _reference_identity(link)
        and isinstance(link.get('review_note'), str)
        and link['review_note'].strip()
        and Path(link.get('path', '')) == path
    )


def report_reference(record, roots, *, cancel=None, screened=None):
    """Prefer database dimensions; keep explicit engineering links reviewable."""
    from input.pdf_dimensions import extract_pdf_dimensions
    from input.pdf_folder_index import default_index_directory
    from comparison.bom_measurement_checks import numeric_part

    screened = {} if screened is None else screened
    candidates = reference_candidates(record)
    unread = None
    pinned = [c['path'] for c in candidates if c.get('manual')]
    for candidate in sorted(
        candidates,
        key=lambda c: pdf_priority(c, pinned=pinned, bom=record['bom']),
    ):
        check_search_cancel(cancel)
        if candidate.get('verification_error'):
            continue
        if not database_pdf(candidate, roots):
            if not (
                re.fullmatch('[a-f0-9]{64}', str(candidate.get('content_sha256', '')))
                and _explicit_report_link(
                    candidate, record['bom'], record.get('catalogue_links')
                )
            ):
                continue
            if file_digest(candidate['path']) != candidate['content_sha256']:
                raise ValueError('Linked PDF changed; review it again before exporting: ' + candidate['path'])
            candidate = dict(candidate, report_reference_only=True, reference_only=True,
                             verified=False, comparison_eligible=False)
        if unread is None:
            unread = candidate
        pages = (
            candidate.get('pages_hint')
            or candidate.get('identity_pages')
            or None
        )
        if pages and candidate.get('mounting_pages'):
            pages = sorted(set(pages) | set(candidate['mounting_pages']))
        if candidate.get('dimensional_pdf'):
            dimension_pages = candidate.get('dimension_pages')
            if (
                isinstance(pages, list)
                and dimension_pages
                and all(type(p) is int and p > 0 for p in pages)
                and not set(pages).intersection(dimension_pages)
            ):
                continue
            return candidate
        key = candidate['path'], repr(pages), candidate.get('content_sha256')
        if key not in screened:
            from input.pdf_dimensions import select_pages
            from input.pdf_search import dimensional_pages

            with reading_pdf(candidate['path']) as document:
                texts = [
                    document[p - 1].get_text()
                    for p in select_pages(pages, len(document))
                ]
            screened[key] = bool(
                dimensional_pages(Path(candidate['path']), texts)[0]
            )
            if not screened[key]:
                part = extract_pdf_dimensions(
                    candidate['path'],
                    str(record['bom'].get('part_number') or record['id']),
                    pages=pages,
                    ocr_mode='cached',
                    cache_dir=default_index_directory().parent / 'pdf-cache',
                    cancel_event=cancel,
                )
                _, screened[key] = numeric_part(part, all_dimensions=True)
                if not screened[key]:
                    screened[key] = bool(
                        dimensional_pages(
                            Path(candidate['path']),
                            [
                                '\n'.join(
                                    item['text']
                                    for item in page.get('text', [])
                                )
                                for page in part.get('pages', [])
                                if page.get('cache_hit')
                            ],
                        )[0]
                    )
        if screened[key]:
            if candidate.get('drawing_rejection'):
                # Dimension text alone does not clear an unreadable drawing.
                return dict(
                    candidate, dimensional_pdf=True, dimension_review_required=True
                )
            return dict(candidate, dimensional_pdf=True)
    if unread is not None:
        return dict(
            unread,
            dimensional_pdf=False,
            reference_only=True,
            verified=False,
            comparison_eligible=False,
            dimension_review_required=True,
        )
    return None


OUTLINE_LABEL = 'Outline label - no part'


def availability(record, references=None):
    if reference_candidates(record) if references is None else references:
        return 'PDF available'
    bom = record['bom']
    # Nameplate text with no part identifier has nothing to search for.
    if record.get('origin') in {
        'Outline nameplate',
        'Outline component callout',
    } and not (
        str(bom.get('part_number', '')).strip()
        or str(bom.get('manufacturer_info', '')).strip()
    ):
        return OUTLINE_LABEL
    return 'No PDF found'


def review_status(record, *, references=None):
    choices = reference_candidates(record) if references is None else references
    if any(
        c.get('dimension_review_required') or c.get('report_reference_only')
        for c in choices
    ):
        return 'Needs review'
    if any(c.get('rejected') for c in record['candidates']):
        return 'Needs review'
    if record.get('bom_comparison') not in (None, 'MATCH'):
        return 'Needs review'
    return discovery_review(record, candidate=choices[0]) if choices else ''


def inspect_references(
    items,
    cache_path,
    *,
    progress=None,
    cancel=None,
    source_digests=None,
    allow_model_ocr=True,
):
    """A readable PDF with diagnostics remains an available reference in review."""
    errors = inspect_part_drawings(
        items,
        cache_path,
        progress=progress,
        cancel=cancel,
        source_digests=source_digests,
        reference_only=True,
        allow_model_ocr=allow_model_ocr,
    )
    for item in items:
        for candidate in item['candidates']:
            candidate['reference_inspected'] = True
    return errors


def apply_rejections(result, *, store=None, project_key='', cancel=None):
    from comparison.pdf_match_memory import read_reviews, restore_pdf_reviews

    saved = {
        key: [r for r in rows if r['status'] == 'rejected']
        for key, rows in read_reviews(store).items()
    }
    if any(saved.values()) or any(
        r.get('pdf_reviews') for r in result['records']
    ):
        result['errors'].extend(
            restore_pdf_reviews(
                result['records'], project_key, saved, cancel=cancel
            )
        )


def _tag_key(tag):
    """One tag however it is punctuated; CT1-11 and CT11-1 stay different."""
    return re.sub(r'[^A-Z0-9]+', '-', str(tag).upper()).strip('-')


def _select_not_in_bom(records, nodes, selected, bindings):
    """Keep a material row for each outline device whose tag no BOM row lists."""
    from comparison.switch_links import location_tags

    listed = set()
    for record in records:
        if record['origin'] != 'BOM':
            continue
        printed = location_tags(record['bom'].get('location', ''))
        # S67/O also lists S67, the device its light belongs to.
        names = {n for t in printed for n in (t, t.split('/')[0])}
        keys = {_tag_key(n) for n in names}
        listed |= {_tag_key(t) for t in printed}
        for tag in selected.get(record['id'], {}).get('outline_tags', []):
            node = nodes.get(tag)
            label = node and node.get(
                'project_description', node['nameplate']['text']
            )
            # A shared model also tags a row; that alone does not list it.
            if (
                not printed
                or bindings.get(tag)
                or _tag_key(tag) in keys
                or any(
                    re.search(
                        r'(?<![A-Z0-9/-])' + re.escape(n) + r'(?![A-Z0-9/-])',
                        str(label),
                        re.I,
                    )
                    for n in names
                )
            ):
                listed.add(_tag_key(tag))
    devices = {_tag_key(tag): tag for tag in nodes}
    seen, marked = set(), set()
    for record in records:
        if record['origin'] != 'Outline material list':
            continue
        unlisted = [
            devices[key]
            for key in map(
                _tag_key, location_tags(record['bom'].get('location', ''))
            )
            if key in devices and key not in listed
        ]
        repeat = (
            tuple(unlisted),
            record['bom'].get('manufacturer_info', ''),
        )
        if not unlisted or repeat in seen:
            continue
        seen.add(repeat)
        marked.update(unlisted)
        record.update(outline_tags=unlisted, not_in_bom=True)
        selected[record['id']] = record
    for record in selected.values():
        if record['origin'] == 'BOM':
            record['outline_tags'] = [
                tag for tag in record['outline_tags'] if tag not in marked
            ]


def scope_outline_parts(result, project):
    """Keep outline evidence in the report while leaving the canonical BOM intact."""
    from comparison.bom_outline import outline_pdf_targets
    from comparison.part_discovery import component_kind, component_pdf_required

    targets = outline_pdf_targets(project)
    if targets is None:
        return
    tree = project['outline_organization']['tree']
    outline = tree['outline']
    if not any(s['path'] == outline['path'] for s in result['sources']):
        result['sources'].append(
            dict(path=outline['path'], sha256=outline['sha256'])
        )
    selected = {}
    from comparison.switch_links import location_tags
    from input.bom_lookup import _compact
    nodes = {n['tag']: n for n in tree['nodes'] if n['kind'] == 'nameplate'}
    bindings = project['outline_organization'].get('bom_bindings', {})
    for tag, node in nodes.items():
        if bindings.get(tag):
            continue
        label = node.get('project_description', node['nameplate']['text'])
        light = bool(re.search(r'\b(?:INDICATION|INDICATOR)\s+LIGHT\b', label, re.I))
        if light:
            targets = [(t, c) for t, c in targets if t != tag or re.search(
                r'\b(?:LIGHT|LAMP|LED)\b', (c.get('bom') or {}).get('description', ''), re.I)]
        for record in result['records']:
            if record['origin'] != 'BOM':
                continue
            row = record['bom']
            if light and not re.search(r'\b(?:LIGHT|LAMP|LED)\b', row['description'], re.I):
                continue
            for device in location_tags(row.get('location', '')):
                # An indicating light is often tagged after its device, e.g.
                # S67/O for the light beside pushbutton S67.
                names = [device, device.split('/')[0]] if light and '/' in device else [device]
                # "143LR/52-04" on the outline is "143LR-52-04" in the BOM.
                same = device == tag or (
                    len(_compact(tag)) >= 4 and _compact(device) == _compact(tag)
                )
                if same or any(re.search(r'(?<![A-Z0-9/-])' + re.escape(name) + r'(?![A-Z0-9/-])', label, re.I) for name in names):
                    targets.append((tag, {'bom': row}))
                    break
        if not any(t == tag for t, _ in targets):
            # A tagless label naming one BOM row exactly: NP2 "I/O PROCESSOR"
            # is "SEL-2411#J4HG, I/O PROCESSOR". Two such rows stay unlinked.
            plain = lambda text: ' '.join(str(text).upper().split())
            named = [
                r['bom'] for r in result['records']
                if r['origin'] == 'BOM'
                and plain(label) in {plain(s) for s in r['bom']['description'].split(',')}
            ]
            if len(named) == 1:
                targets.append((tag, {'bom': named[0]}))
    # Material-list links preserve the printed tags even when BOM spelling differs.
    for match in project.get('material_report', {}).get('results', []):
        if not match.get('bom'):
            continue
        for tag in location_tags(match['material'].get('device', '')):
            if tag in nodes and not bindings.get(tag):
                targets.append((tag, {'bom': match['bom']}))
    for tag, candidate in targets:
        material = candidate.get('material', {})
        for record in result['records']:
            if (
                record['origin'] == 'BOM'
                and record['bom'] == candidate.get('bom')
            ) or (
                record['origin'] == 'Outline material list'
                and record.get('material_evidence') == material.get('source')
                and record['bom']['manufacturer_info']
                == material.get('manufacturer_info')
                and record['bom']['location'] == material.get('device')
            ):
                selected[record['id']] = record
                tags = record.setdefault('outline_tags', [])
                if tag not in tags:
                    tags.append(tag)
    _select_not_in_bom(result['records'], nodes, selected, bindings)
    represented = {tag for r in selected.values() for tag in r['outline_tags']}
    for node in tree['nodes']:
        if (
            node['kind'] != 'nameplate'
            or node['tag'] in represented
            or not component_pdf_required(node)
        ):
            continue
        description = node.get('project_description', node['nameplate']['text'])
        record = dict(
            id='outline:' + node['tag'],
            origin='Outline nameplate',
            bom=dict(
                item='',
                quantity='',
                part_number='',
                manufacturer_info='',
                location=node['tag'],
                description=description,
                page=node['nameplate']
                .get('source', {})
                .get('page', outline.get('page', 1)),
                component_type=component_kind(description),
            ),
            component_type=component_kind(description),
            source=outline['path'],
            candidates=[],
            outline_tags=[node['tag']],
            bom_comparison='NOT FOUND',
        )
        # An NP tag is a plate, not a device the BOM would list.
        if not node['tag'].startswith('NP'):
            record['not_in_bom'] = True
        selected[record['id']] = record
    np_records = [
        r
        for r in selected.values()
        if any(tag.startswith('NP') for tag in r['outline_tags'])
    ]
    other_records = [r for r in selected.values() if r not in np_records]
    # A callout repeating a nameplate's text is already listed under that tag.
    plate_texts = {
        ' '.join(str(n.get('project_description', n['nameplate']['text'])).upper().split())
        for n in nodes.values()
    }
    callouts = [
        r
        for r in result['records']
        if r['origin'] == 'Outline component callout'
        and ' '.join(r['bom']['description'].upper().split()) not in plate_texts
    ]
    result['search_scope'] = dict(
        kind='outline',
        np_first=True,
        excluded_source_rows=len(result['records'])
        - len(callouts)
        - sum(r['id'] in selected for r in result['records']),
    )
    result['records'] = [*np_records, *other_records, *callouts]


def find_all_parts(
    bom_path,
    roots,
    *,
    parts_lists=(),
    material_report=None,
    project=None,
    cache_path,
    directory,
    refresh=False,
    progress=None,
    cancel=None,
    on_result=None,
    deep_scan=False,
):
    if project and project.get('bom', {}).get('sha256') != file_digest(
        bom_path
    ):
        raise ValueError(
            'Project BOM changed; refresh the project before generating its report.'
        )
    result = collect_parts(
        bom_path,
        material_report=material_report,
        parts_lists=parts_lists,
        outline=(project or {})
        .get('outline_organization', {})
        .get('tree', {})
        .get('outline'),
        cancel=cancel,
    )
    scope_outline_parts(result, project)
    last_update, published_match, last_records = 0, False, None

    def publish(update):
        nonlocal last_update, published_match, last_records
        if on_result is None:
            return
        now = time.monotonic()
        if not published_match:
            published_match = any(
                has_model_reference(record) for record in update['records']
            )
            if published_match:
                last_update = 0
        if now - last_update >= 0.5:
            last_update = now
            records = [
                dict(
                    record,
                    candidates=[
                        *reference_candidates(record),
                        *(c for c in record['candidates'] if c.get('rejected')),
                    ],
                )
                for record in update['records']
            ]
            if records != last_records:
                snapshot = dict(
                    deepcopy(dict(update, records=records)),
                    lookup_in_progress=True,
                )
                last_records = snapshot['records']
                on_result(snapshot)

    from input.search_folders import staged_search_folders

    result['report_roots'] = [
        os.path.abspath(root)
        for _, folders in staged_search_folders(roots)
        for root in folders
    ]
    from comparison.drawing_catalogue import read_links

    try:
        drawing_links = read_links(
            Path(directory).parent / 'reviewed-pdfs.sqlite', result['errors']
        )
    except (OSError, ValueError, sqlite3.DatabaseError) as error:
        result['errors'].append(f'Saved drawing links unavailable: {error}')
        drawing_links = []
    from input.bom_lookup import _compact

    def merge_supplied_references():
        # Reuse found references without promoting automatic matches to manual choices.
        supplied = {}
        material_items = [
            dict(
                bom=dict(
                    part_number=(entry.get('bom') or {}).get('part_number', '')
                    if entry['status'] == 'MATCH'
                    else '',
                    manufacturer_info=entry['material']['manufacturer_info'],
                    location=entry['material']['device'],
                    description=entry['material']['description'],
                    item=str(entry['material'].get('item', '')),
                ),
                candidates=entry.get('pdf_candidates', []),
            )
            for entry in (project or {})
            .get('material_report', {})
            .get('results', [])
        ]
        for item in [
            *(project or {}).get('items', []),
            *material_items,
            *result['records'],
        ]:
            check_search_cancel(cancel)
            row = item['bom']
            key = (
                _compact(row.get('part_number', '')),
                _compact(row.get('manufacturer_info', '')),
            )
            if not any(key):
                continue
            if not any(char.isdigit() for char in ''.join(key)):
                key += (
                    row.get('item', ''),
                    row.get('location', ''),
                    row.get('description', ''),
                )
            for candidate in item['candidates']:
                explicit = (
                    candidate.get('manual')
                    or candidate.get('rejected')
                    or candidate.get('pdf_review')
                    or candidate['path']
                    == (item.get('confirmed_pdf') or {}).get('path')
                )
                if explicit or (
                    candidate.get('content_sha256')
                    and candidate in reference_candidates(item)
                    and database_pdf(candidate, result['report_roots'])
                ):
                    saved = deepcopy(candidate)
                    if explicit:
                        saved['manual'] = True
                    supplied.setdefault(key, {})[candidate['path']] = saved
        inspection, supplied_digests = [], {}
        for record in result['records']:
            check_search_cancel(cancel)
            row = record['bom']
            key = (
                _compact(row.get('part_number', '')),
                _compact(row.get('manufacturer_info', '')),
            )
            if not any(char.isdigit() for char in ''.join(key)):
                key += (
                    row.get('item', ''),
                    row.get('location', ''),
                    row.get('description', ''),
                )
            known = {c['path']: c for c in record['candidates']}
            additions = []
            for path, candidate in supplied.get(key, {}).items():
                check_search_cancel(cancel)
                if candidate.get('rejected'):
                    known[path] = deepcopy(candidate)
                    continue
                try:
                    expected = candidate.get('pdf_review', {}).get(
                        'sha256'
                    ) or candidate.get('content_sha256')
                    if path not in supplied_digests:
                        supplied_digests[path] = file_digest(path)
                    if expected and supplied_digests[path] != expected:
                        raise ValueError(
                            'Previously selected PDF changed; review it again'
                        )
                    saved = deepcopy(candidate)
                    saved.pop('reference_inspected', None)
                    additions.append(saved)
                except (OSError, ValueError) as error:
                    result['errors'].append(f'{path}: {error}')
            if additions:
                inspection.append(dict(bom=row, candidates=additions))
                for candidate in additions:
                    known[candidate['path']] = candidate
            record['candidates'] = list(known.values())
        if inspection:
            result['errors'].extend(
                inspect_references(
                    inspection,
                    cache_path,
                    progress=progress,
                    cancel=cancel,
                    source_digests=supplied_digests,
                    allow_model_ocr=False,
                )
            )

    merge_supplied_references()
    search_staged_references(
        result,
        roots,
        bom_path=bom_path,
        cache_path=cache_path,
        directory=directory,
        refresh=refresh,
        progress=progress,
        cancel=cancel,
        drawing_links=drawing_links,
        on_result=publish,
        deep_scan=deep_scan,
    )
    merge_supplied_references()
    validate_sources(result, cancel=cancel)
    for record in result['records']:
        record['candidates'] = [
            *reference_candidates(record),
            *(c for c in record['candidates'] if c.get('rejected')),
        ]
    return result


def search_staged_references(
    result,
    roots,
    *,
    bom_path,
    cache_path,
    directory,
    refresh=False,
    progress=None,
    cancel=None,
    drawing_links=(),
    review_store=None,
    on_result=None,
    deep_scan=False,
):
    """Check exact filenames first, then search unresolved rows more broadly."""
    from input.search_folders import staged_search_folders

    stages = staged_search_folders(roots)
    report_roots = result.get('report_roots') or [
        root for _, folders in stages for root in folders
    ]
    result['report_roots'] = report_roots
    result.update(
        search_coverage=[],
        indexed_pdfs=0,
        text_search={},
        reused_lookups=0,
        search_stages=[],
    )
    source_digests = {}
    indexed_stages = {}
    exact_paths, exact_errors, exact_coverage = [], [], []
    exact_roots = []
    for name, folders in stages:
        coverage = []
        paths, issues = indexed_pdfs(
            folders,
            directory=directory,
            refresh=refresh,
            root_reports=coverage,
            cancel=cancel,
            progress=lambda n, root: progress(f'Indexed {n} PDFs in {root}')
            if progress
            else None,
        )
        indexed_stages[name] = paths, issues, coverage
        exact_roots.extend(folders)
        exact_paths.extend(paths)
        exact_errors.extend(issues)
        exact_coverage.extend(coverage)
    exact = dict(result, errors=[], text_search={})
    search_paths = _search_reference_stage(
        exact,
        exact_roots,
        bom_path=bom_path,
        cache_path=cache_path,
        directory=directory,
        progress=progress,
        cancel=cancel,
        review_store=review_store,
        indexed=(
            list(dict.fromkeys(exact_paths)),
            exact_errors,
            exact_coverage,
        ),
        source_digests=source_digests,
        exact_only=True,
    )
    result['errors'].extend(exact['errors'])
    result['reused_lookups'] += exact['reused_lookups']
    result['search_coverage'].extend(exact_coverage)
    result['indexed_pdfs'] = len(set(exact_paths))
    if on_result:
        on_result(result)

    for name, folders in stages:
        check_search_cancel(cancel)
        validate_sources(result, cancel=cancel)
        unresolved = [
            r
            for r in result['records']
            if deep_scan or not settled_references(r)
        ]
        if not unresolved:
            break
        if progress:
            progress(f'{name}: searching {len(unresolved)} unresolved parts')
        previous = {id(r): list(r['candidates']) for r in unresolved}
        stage = dict(result, records=unresolved, errors=[], text_search={})
        _search_reference_stage(
            stage,
            folders,
            bom_path=bom_path,
            cache_path=cache_path,
            directory=directory,
            refresh=refresh,
            progress=progress,
            cancel=cancel,
            drawing_links=drawing_links,
            review_store=review_store,
            # Copy: index issues were already reported by the exact pass above.
            indexed=(
                indexed_stages[name][0],
                list(indexed_stages[name][1]),
                indexed_stages[name][2],
            ),
            source_digests=source_digests,
            on_result=(lambda: on_result(result)) if on_result else None,
        )
        for record in unresolved:
            known = {c['path']: c for c in previous[id(record)]}
            for candidate in record['candidates']:
                if candidate['path'] in known:
                    old = known[candidate['path']]
                    if not (
                        old.get('manual')
                        or old.get('pdf_review')
                        or old.get('rejected')
                    ):
                        old.update(candidate)
                else:
                    known[candidate['path']] = candidate
            record['candidates'] = list(known.values())
        remaining = sum(not reference_candidates(r) for r in unresolved)
        result['search_stages'].append(
            dict(
                name=name,
                roots=list(folders),
                parts_searched=len(unresolved),
                parts_found=len(unresolved) - remaining,
                unresolved=remaining,
            )
        )
        result['errors'].extend(stage['errors'][len(indexed_stages[name][1]):])
        result['reused_lookups'] += stage['reused_lookups']
        for key, value in stage.get('text_search', {}).items():
            if key == 'cached_documents_checked':
                result['text_search'][key] = max(
                    result['text_search'].get(key, 0), value
                )
            elif isinstance(value, int):
                result['text_search'][key] = (
                    result['text_search'].get(key, 0) + value
                )
        if progress:
            progress(
                f'{name}: {len(unresolved)-remaining} parts found; {remaining} unresolved'
            )
    validate_sources(result, cancel=cancel)
    if on_result:
        on_result(result)
    result['errors'].extend(
        search_scanned_text(
            result['records'],
            list(dict.fromkeys(search_paths)),
            cache_path,
            progress=progress,
            cancel=cancel,
            report=result['text_search'],
            include_excluded=True,
            source_digests=source_digests,
            reference_only=True,
            deep_scan=deep_scan,
            has_reference=settled_references,
            on_result=(lambda: on_result(result)) if on_result else None,
        )
    )
    result['lookup_coverage'] = dict(
        native_text_complete=True,
        deep_scan=deep_scan,
        scan_scope='all PDFs' if deep_scan else 'candidate PDFs; first two model pages',
        other_scans_require_deep_scan=not deep_scan,
    )
    if drawing_links:
        from comparison.drawing_catalogue import apply_drawing_links

        # Exact filename hits must not hide imported engineering references.
        apply_drawing_links(result['records'], file_digest(bom_path), drawing_links,
                            list(dict.fromkeys(exact_paths)), cancel=cancel,
                            siblings=True)
        inspection = []
        for record in result['records']:
            candidates = []
            for candidate in record['candidates']:
                if candidate.get('catalogue_link'):
                    candidate.update(manual=True, reference_only=True, comparison_eligible=False)
                    if not candidate.get('reference_inspected') and not candidate.get('rejected'):
                        candidates.append(candidate)
            inspection.append(dict(bom=record['bom'], candidates=candidates))
        result['errors'].extend(inspect_references(inspection, cache_path,
            progress=progress, cancel=cancel, source_digests=source_digests, allow_model_ocr=False))
        try:
            apply_rejections(result, store=review_store or Path(directory).parent / 'reviewed-pdfs.sqlite',
                             project_key=file_digest(bom_path), cancel=cancel)
        except (OSError, ValueError, sqlite3.DatabaseError) as error:
            result['errors'].append(f'Saved PDF rejections unavailable: {error}')
    validate_sources(result, cancel=cancel)


def _search_reference_stage(
    result,
    roots,
    *,
    bom_path,
    cache_path,
    directory,
    refresh=False,
    progress=None,
    cancel=None,
    drawing_links=(),
    review_store=None,
    indexed=None,
    source_digests=None,
    on_result=None,
    exact_only=False,
):
    records = result['records']
    coverage = []
    if indexed is not None:
        paths, errors, coverage = indexed
    else:
        paths, errors = indexed_pdfs(
            roots,
            directory=directory,
            refresh=refresh,
            root_reports=coverage,
            cancel=cancel,
            progress=lambda n, root: progress(f'Indexed {n} PDFs in {root}')
            if progress
            else None,
        )
    result.update(
        errors=errors, search_coverage=coverage, indexed_pdfs=len(paths)
    )
    if progress:
        progress(
            f"{'Checking exact part-number filenames for' if exact_only else 'Searching all'} "
            f'{len(records)} source rows in {len(paths)} indexed PDFs'
        )
    source_paths = {
        os.path.normcase(os.path.abspath(s['path'])) for s in result['sources']
    }
    paths = [
        p
        for p in paths
        if os.path.normcase(os.path.abspath(p)) not in source_paths
    ]
    index = PartPdfIndex(
        directory,
        roots,
        [*paths, *(s['path'] for s in result['sources'])],
        coverage,
        records,
        'all-parts-exact-v1' if exact_only else 'all-parts-native-v1',
        True,
        cancel=cancel,
    )
    if source_digests is not None:
        index.hashes = source_digests

    def retained_candidates(record):
        kept = [
            c
            for c in record['candidates']
            if c.get('manual') or c.get('rejected') or c.get('pdf_review')
        ]
        for candidate in reference_candidates(record):
            if not candidate.get('reference_inspected') or not candidate.get(
                'content_sha256'
            ):
                continue
            if not database_pdf(candidate, result.get('report_roots', roots)):
                continue
            path = candidate['path']
            if path not in index.hashes:
                try:
                    index.hashes[path] = file_digest(path)
                except (OSError, ValueError, RuntimeError):
                    index.hashes[path] = None
            if index.hashes[path] == candidate['content_sha256']:
                kept.append(candidate)
        return kept

    pending = []
    for record in records:
        check_search_cancel(cancel)
        matches = index.get(record['bom'])
        if matches is None:
            pending.append(record)
        else:
            protected = retained_candidates(record)
            record['candidates'] = list(
                {c['path']: c for c in [*matches, *protected]}.values()
            )
    if pending:
        catalogue = PdfCatalogue(paths, cancel=cancel)
        for record in pending:
            matches = candidate_matches(
                record['bom'],
                catalogue,
                include_excluded=True,
                cancel=cancel,
            )
            if exact_only:
                matches = [
                    c for c in matches if part_number_match(c, record['bom'])
                ]
            protected = retained_candidates(record)
            record['candidates'] = list(
                {c['path']: c for c in [*matches, *protected]}.values()
            )
    if pending and not exact_only:
        report = {}
        try:
            leads = cached_identifier_paths(
                pending,
                paths,
                cache_path,
                progress=progress,
                cancel=cancel,
                report=report,
            )
        except (OSError, ValueError, sqlite3.DatabaseError) as error:
            result['errors'].append(f'Whole-cache search unavailable: {error}')
            leads = []
        text_paths = relevant_text_paths(
            pending, catalogue, include_excluded=True, cancel=cancel
        )
        result['errors'].extend(
            search_pdf_text(
                pending,
                list(dict.fromkeys([*leads, *text_paths, *paths])),
                cache_path,
                include_excluded=True,
                source_digests=index.hashes,
                progress=progress,
                cancel=cancel,
                report=report,
                search_scanned=True,
                allow_model_ocr=False,
                reference_only=True,
                on_result=on_result,
            )
        )
        result['text_search'] = report
    if drawing_links:
        from comparison.drawing_catalogue import apply_drawing_links

        apply_drawing_links(
            records,
            file_digest(bom_path),
            drawing_links,
            paths,
            cancel=cancel,
            siblings=True,
        )
        for record in records:
            for candidate in record['candidates']:
                link = candidate.get('catalogue_link', {})
                if link.get('path') == candidate['path']:
                    candidate.update(
                        manual=True,
                        reference_only=True,
                        comparison_eligible=False,
                    )
    for record in records:
        row = record['bom']
        record['candidates'].sort(
            key=lambda c: (
                not part_number_match(c, row),
                not manufacturer_model_match(c, row),
                c.get('lookup_kind') != 'drawing_family',
                pdf_priority(c, bom=row),
            )
        )
    inspection = [
        dict(
            bom=r['bom'],
            candidates=[
                c
                for c in r['candidates']
                if (
                    _individual_part_pdf(c, r['bom'])
                    or c.get('catalogue_link')
                    or c.get('lookup_kind') in {'model_family', 'drawing_family'}
                )
                and not c.get('reference_inspected')
            ],
        )
        for r in records
    ]
    result['errors'].extend(
        inspect_references(
            inspection,
            cache_path,
            progress=progress,
            cancel=cancel,
            source_digests=index.hashes,
            allow_model_ocr=exact_only,
        )
    )
    validate_sources(result, cancel=cancel)
    if only_unusable_pdfs(result['errors']):
        index.save(
            records, dict(path=str(bom_path), sha256=file_digest(bom_path))
        )
    try:
        apply_rejections(
            result,
            store=review_store
            or Path(directory).parent / 'reviewed-pdfs.sqlite',
            project_key=file_digest(bom_path),
            cancel=cancel,
        )
    except (OSError, ValueError, sqlite3.DatabaseError) as error:
        result['errors'].append(f'Saved PDF rejections unavailable: {error}')
    result['reused_lookups'] = len(records) - len(pending)
    return paths


def _inherit_report_references(manifest, *, cancel=None):
    """Keep matched material PDFs on their BOM row when omitting duplicate rows."""
    from input.bom_lookup import _compact
    from comparison.pdf_shortlist import path_key

    sources = [
        record
        for record in manifest['records']
        if record['origin'] == 'Outline material list'
    ]
    for node in manifest.get('outline_nodes', []):
        for option in node.get('candidates', []):
            bom = option.get('bom') or {}
            material = option.get('material') or {}
            if _compact(material.get('manufacturer_info', '')) != _compact(
                bom.get('manufacturer_info', '')
            ):
                continue
            sources.append(
                dict(bom=bom, candidates=option.get('pdf_candidates', []))
            )
    matches = {}
    for source in sources:
        key = _reference_identity(source['bom'])
        if key is not None:
            matches.setdefault(key, []).extend(source['candidates'])
    digests = {}
    for record in manifest['records']:
        check_search_cancel(cancel)
        if record['origin'] != 'BOM':
            continue
        known = {
            (path_key(c['path']), repr(c.get('pages_hint')))
            for c in record['candidates']
        }
        rejected = {
            path_key(c['path'])
            for c in record['candidates']
            if c.get('rejected')
        }
        linked_candidates = [dict(path=link.get('path', ''), catalogue_link=link,
                                  pages_hint=link.get('pages') or None)
                             for link in record.get('catalogue_links', [])]
        for candidate in [*matches.get(_reference_identity(record['bom']), []), *linked_candidates]:
            check_search_cancel(cancel)
            key = path_key(candidate['path']), repr(candidate.get('pages_hint'))
            if key not in known and key[0] not in rejected:
                if candidate.get('rejected') or candidate.get(
                    'project_document'
                ):
                    continue
                candidate = deepcopy(candidate)
                user_links = record.get('catalogue_links')
                if candidate in linked_candidates and not _explicit_report_link(candidate, record['bom'], user_links):
                    continue
                if _explicit_report_link(candidate, record['bom'], user_links):
                    path = candidate['path']
                    if path not in digests:
                        digests[path] = file_digest(path)
                    expected = candidate.get('content_sha256') or (
                        candidate.get('pdf_review') or {}
                    ).get('sha256')
                    if expected and expected != digests[path]:
                        raise ValueError(
                            f'Linked PDF changed; review it again before exporting: {path}'
                        )
                    candidate.update(
                        content_sha256=digests[path],
                        content_path=path,
                        manual=True,
                        reference_only=True,
                        part_document=True,
                        verified=False,
                        comparison_eligible=False,
                    )
                if not reference_candidates(
                    dict(bom=record['bom'], candidates=[candidate])
                ):
                    continue
                record['candidates'].append(candidate)
                known.add(key)


def _report_page_evidence(candidate, *, page_text_cache=None, cancel=None):
    """Refresh automatic page hints without changing reviewed selections or fit status."""
    check_search_cancel(cancel)
    digest = None
    if page_text_cache is not None:
        digest = file_digest(candidate['path'])
        if digest != candidate.get('content_sha256'):
            raise ValueError('PDF changed; search again before exporting: ' + candidate['path'])
    if candidate.get('manual') or candidate.get('pdf_review'):
        return candidate
    from input.pdf_search import related_mounting_pages

    texts = page_text_cache.get(digest) if page_text_cache is not None else None
    if texts is None:
        texts = []
        with reading_pdf(candidate['path']) as document:
            for page in document:
                check_search_cancel(cancel)
                texts.append(page.get_text())
        check_search_cancel(cancel)
        if page_text_cache is not None:
            if file_digest(candidate['path']) != digest:
                raise ValueError('PDF changed while reading report pages: ' + candidate['path'])
            page_text_cache[digest] = texts
    identity = candidate.get('identity_pages') or candidate.get('pages_hint') or []
    if not isinstance(identity, list) or any(type(p) is not int for p in identity):
        return candidate
    related = related_mounting_pages(texts, identity)
    updated = dict(candidate)
    updated['dimension_evidence'] = [
        {'page': number, 'text': line.strip(), 'status': 'Needs review; confirm units and applicability'}
        for number, text in enumerate(texts, 1)
        if number in identity
        for line in text.splitlines()
        if re.search(r'\bCUT[- ]?OUT\b', line, re.I)
        and re.search(r'\d+(?:\.\d+)?\s*[HW]?\s*[xX\u00d7]\s*\d', line)
    ]
    if related:
        updated['mounting_pages'] = related
        updated['dimension_pages'] = sorted(set(identity) & set(candidate.get('dimension_pages') or []) | set(related))
        updated['pages_hint'] = sorted(set(identity) | set(related))
        updated['report_page_scope'] = True
    elif candidate.get('mounting_pages') and any(text.strip() for text in texts):
        # Mounting pages saved by older rules that today's finder rejects
        # (e.g. a sibling product's dimensions) are dropped, not reported.
        stale = set(candidate['mounting_pages']) - set(identity)
        updated['mounting_pages'] = []
        updated['dimension_pages'] = [p for p in candidate.get('dimension_pages') or [] if p not in stale]
        updated['pages_hint'] = [p for p in candidate.get('pages_hint') or identity if p not in stale] or identity
        updated['report_page_scope'] = True
    elif len(texts) <= 12 and not any(text.strip() for text in texts):
        scanned = _cached_scan_pages(candidate['path'], len(texts))
        if scanned:
            # Completed scan readings locate the drawing without new OCR.
            drawing, mounting = scanned
            updated['dimension_pages'] = drawing
            updated['mounting_pages'] = mounting
            updated['pages_hint'] = sorted(set(identity) | set(drawing) | set(mounting))
        else:
            # Image-only short references need all pages available for manual review.
            updated['pages_hint'] = list(range(1, len(texts) + 1))
        updated['dimension_review_required'] = True
        updated['report_page_scope'] = True
    return updated


def _cached_scan_pages(path, page_count):
    """Return (drawing pages, mounting pages) from completed scan readings, if any."""
    from statistics import median
    from input.pdf_folder_index import default_index_directory

    digest = file_digest(path)
    root = default_index_directory().parent / 'pdf-cache'
    pages = {}
    for folder in sorted(root.glob(digest + '-v*-*-*'), reverse=True):
        for number in range(1, page_count + 1):
            if not (folder / f'page-{number}.json').is_file():
                continue
            try:
                saved = json.loads((folder / f'page-{number}.json').read_text(encoding='utf-8'))
                if not saved['page'].get('ocr_attempted'):
                    continue  # Native-only readings of a scan carry no text.
                reading = (
                    len(saved.get('candidates', [])),
                    ' '.join(str(i.get('text', '')) for i in saved['page'].get('text', [])),
                )
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            if number not in pages or reading[0] > pages[number][0]:
                pages[number] = reading
    if len(pages) != page_count:
        return None
    counts = [count for count, _ in pages.values()]
    typical = median(counts)
    drawing = [
        number for number, (count, _) in sorted(pages.items())
        if count >= 30 and count >= 3 * max(typical, 1)
    ]
    mounting = [
        number for number, (_, text) in sorted(pages.items())
        if re.search(r'\b(?:VESA|FLUSH\s+MOUNT|PANEL\s+MOUNT|CUT[- ]?OUT|MOUNTING\s+(?:HOLES?|DIMENSIONS?|PATTERN|BRACKET))', text, re.I)
    ]
    return (drawing, mounting) if drawing or mounting else None


def export_parts_bundle(result, target, *, cancel=None, progress=None):
    """Atomically save a linked PDF report or a ZIP including the reference files."""
    if result.get('lookup_in_progress'):
        raise ValueError(
            'PDF lookup is incomplete; finish the search before exporting its report.'
        )
    validate_sources(result, cancel=cancel)
    manifest = deepcopy(result)
    _inherit_report_references(manifest, cancel=cancel)
    target = Path(target)
    if target.suffix.lower() not in {'.zip', '.pdf'} or target.resolve() in {
        Path(path).resolve()
        for path in dict.fromkeys(
            [
                *(s['path'] for s in result['sources']),
                *(
                    c['path']
                    for r in manifest['records']
                    for c in r['candidates']
                ),
            ]
        )
    }:
        raise ValueError(
            'Choose a ZIP or PDF output path separate from the source and reference PDFs.'
        )
    manifest['records'] = [
        record
        for record in manifest['records']
        if record['origin'] != 'Outline material list'
        or record.get('not_in_bom')
    ]
    from input.bom_lookup import DEFAULT_SEARCH_ROOTS

    manifest.setdefault('report_roots', list(DEFAULT_SEARCH_ROOTS))
    documents, content, screened = {}, {}, {}
    page_text_cache = {}
    for record in manifest['records']:
        references = []
        for candidate in reference_choices(record):
            candidate = _report_page_evidence(
                candidate, page_text_cache=page_text_cache, cancel=cancel
            )
            reference = report_reference(
                dict(record, candidates=[candidate]),
                manifest['report_roots'],
                cancel=cancel,
                screened=screened,
            )
            if reference is not None:
                references.append(reference)
        references.sort(key=lambda c: not c.get('dimensional_pdf'))
        record['report_skip_reason'] = (
            'No qualifying part PDF found in the searched database folders; comparison skipped.'
            if record['candidates'] and not references
            else ''
        )
        record['candidates'] = references
        for candidate in reference_candidates(record):
            check_search_cancel(cancel)
            path = candidate['path']
            if path in documents:
                candidate['bundle_path'] = documents[path]
                continue
            if progress:
                progress(f'Collecting PDF: {Path(path).name}')
            digest = file_digest(path)
            if digest != candidate.get('content_sha256'):
                raise ValueError(
                    f'PDF changed; search again before exporting: {path}'
                )
            name = f'PDFs/{digest[:16]}.pdf'
            content.setdefault(name, (path, digest))
            documents[path] = candidate['bundle_path'] = name
    stream = io.StringIO(newline='')
    fields = (
        'id',
        'origin',
        'item',
        'quantity',
        'part_number',
        'manufacturer_info',
        'description',
        'location',
        'source',
        'page',
        'pdf_status',
        'review_status',
        'pdfs',
    )
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    report_rows = []
    for record in manifest['records']:
        row = {key: record['bom'].get(key, '') for key in fields}
        if record.get('outline_tags'):
            row['description'] = (
                ', '.join(record['outline_tags']) + ': ' + row['description']
            )
        links = list(
            dict.fromkeys(
                c['bundle_path'] for c in reference_candidates(record)
            )
        )
        row.update(
            id=record['id'],
            origin=record['origin'],
            source=record['source'],
            pdf_status=availability(record),
            review_status=review_status(record),
            pdfs='; '.join(links),
        )
        writer.writerow({key: excel_text(value) for key, value in row.items()})
        report_rows.append(
            dict(
                row,
                references=reference_candidates(record),
                report_skip_reason=record['report_skip_reason'],
            )
        )
    from comparison.all_parts_report import link_reference_files, reference_path, render_parts_report

    report, text = render_parts_report(
        manifest,
        report_rows,
        linked=target.suffix.lower() == '.pdf',
        cancel=cancel,
    )
    for source in manifest['sources']:
        name = 'Sources/' + source['sha256'][:16] + '.pdf'
        source['bundle_path'] = name
        content.setdefault(name, (source['path'], source['sha256']))
    if target.suffix.lower() == '.pdf':
        manifest['pec_all_parts_version'] = 2
        temporary = None
        try:
            with reading_pdf(stream=report, filetype='pdf') as document:
                link_reference_files(document, report_rows, cancel=cancel)
                sources = {}
                for source in manifest['sources']:
                    original = source['path']
                    source['path'] = str(reference_path(source))
                    sources[original] = source['path']
                    source.pop('bundle_path', None)
                for record in manifest['records']:
                    record['source'] = sources[record['source']]
                    for candidate in record['candidates']:
                        candidate['path'] = candidate['content_path'] = str(
                            reference_path(candidate)
                        )
                        candidate.pop('bundle_path', None)
                manifest.pop('reference_page_sections', None)
                manifest.pop('inventory_page_count', None)
                document.embfile_add(
                    'PEC All Parts.json', json.dumps(manifest).encode('utf-8')
                )
                validate_sources(result, cancel=cancel)
                temporary = create_temp_file(target.parent, '.pdf')
                document.save(temporary, garbage=4, deflate=True)
            check_search_cancel(cancel)
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return str(target)
    temporary = None
    try:
        temporary = create_temp_file(target.parent, '.zip')
        with zipfile.ZipFile(
            temporary, 'w', compression=zipfile.ZIP_DEFLATED
        ) as bundle:
            bundle.writestr('All Parts.pdf', report)
            bundle.writestr('All Parts.html', text)
            bundle.writestr('All Parts.csv', '\ufeff' + stream.getvalue())
            bundle.writestr('manifest.json', json.dumps(manifest, indent=2))
            for name, (path, expected) in content.items():
                check_search_cancel(cancel)
                digest = hashlib.sha256()
                with open(path, 'rb') as source, bundle.open(
                    name, 'w', force_zip64=True
                ) as destination:
                    while chunk := source.read(1024 * 1024):
                        check_search_cancel(cancel)
                        digest.update(chunk)
                        destination.write(chunk)
                if digest.hexdigest() != expected:
                    raise ValueError(
                        f'PDF changed during export; search again: {path}'
                    )
        validate_sources(result, cancel=cancel)
        check_search_cancel(cancel)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return str(target)


def import_parts_pdf(
    path, directory, *, cancel=None, progress=None, for_verification=False
):
    """Read linked reports and older embedded reports without approving matches."""
    with reading_pdf(path) as document:
        if 'PEC All Parts.json' not in document.embfile_names():
            raise ValueError(
                'This PDF has no parts inventory. Export an All Parts PDF from the workflow first.'
            )
        result = json.loads(document.embfile_get('PEC All Parts.json'))
        if not isinstance(result, dict) or result.get(
            'pec_all_parts_version'
        ) not in {1, 2}:
            raise ValueError('Unsupported All Parts PDF inventory version.')
        roots = result.get('report_roots', [])
        if not isinstance(roots, list) or any(
            not isinstance(root, str) or not Path(root).is_absolute()
            for root in roots
        ):
            raise ValueError('Invalid database folders in All Parts report.')
        if not isinstance(result.get('records'), list) or not isinstance(
            result.get('sources'), list
        ):
            raise ValueError('Invalid All Parts PDF inventory.')
        entries = (
            []
            if for_verification and result['pec_all_parts_version'] == 2
            else [*result['sources']]
        )
        if any(
            not isinstance(source, dict)
            or not isinstance(source.get('path'), str)
            for source in result['sources']
        ):
            raise ValueError('Invalid source in All Parts PDF.')
        for record in result['records']:
            if (
                not isinstance(record, dict)
                or not isinstance(record.get('bom'), dict)
                or not isinstance(record.get('candidates'), list)
                or not isinstance(record.get('id'), str)
                or not isinstance(record.get('origin'), str)
                or record.get('source')
                not in {source['path'] for source in result['sources']}
            ):
                raise ValueError('Invalid part row in All Parts PDF.')
            if any(
                not isinstance(candidate, dict)
                or not isinstance(candidate.get('path'), str)
                for candidate in record['candidates']
            ):
                raise ValueError('Invalid candidate in All Parts PDF.')
            entries.extend(
                [c for c in record['candidates'] if not c.get('rejected')]
                if for_verification
                else reference_candidates(record)
            )
        if result['pec_all_parts_version'] == 2:
            from comparison.all_parts_report import reference_path
            from input.bom_lookup import DEFAULT_SEARCH_ROOTS

            digests, unavailable = {}, {}
            sources = {id(source) for source in result['sources']}
            reference_rows = {
                id(c): row
                for row in result['records']
                for c in row['candidates']
            }
            for entry in entries:
                check_search_cancel(cancel)
                linked_path = reference_path(entry)
                expected = entry.get('sha256') or entry.get('content_sha256')
                if not isinstance(expected, str) or not re.fullmatch(
                    r'[a-f0-9]{64}', expected
                ):
                    raise ValueError(
                        'Invalid linked PDF hash in All Parts report.'
                    )
                if progress:
                    progress(f'Checking linked PDF: {linked_path.name}')
                entry.pop('verification_error', None)
                if (
                    for_verification
                    and id(entry) not in sources
                    and not database_pdf(
                        entry, result.get('report_roots', DEFAULT_SEARCH_ROOTS)
                    )
                    and not _explicit_report_link(
                        entry,
                        reference_rows.get(id(entry), {}).get('bom', {}),
                        reference_rows.get(id(entry), {}).get('catalogue_links'),
                    )
                ):
                    entry['verification_error'] = (
                        'PDF outside the database folders; comparison skipped.'
                    )
                    continue
                try:
                    if linked_path in unavailable:
                        raise OSError(unavailable[linked_path])
                    if linked_path not in digests:
                        try:
                            digests[linked_path] = file_digest(linked_path)
                        except OSError as error:
                            unavailable[linked_path] = str(error)
                            raise
                    if digests[linked_path] != expected:
                        raise ValueError(
                            f'Linked PDF changed; run the search again: {linked_path}'
                        )
                except (OSError, ValueError, RuntimeError) as error:
                    if not for_verification:
                        raise
                    entry['verification_error'] = str(error)
            for record in result['records']:
                for candidate in record['candidates']:
                    candidate['verified'] = False
                    candidate['comparison_eligible'] = False
                    candidate.pop('pdf_review', None)
            result['imported_report'] = str(Path(path).resolve())
            return result
        destination = Path(directory) / file_digest(path)[:16]
        restored = {}
        # Only hash-named PDFs are written; manifest paths never select a filesystem location.
        for entry in entries:
            check_search_cancel(cancel)
            name = entry.get('bundle_path', '')
            digest = entry.get('sha256') or entry.get('content_sha256')
            if (
                not isinstance(name, str)
                or not re.fullmatch(r'(PDFs|Sources)/[a-f0-9]{16}\.pdf', name)
                or not isinstance(digest, str)
                or not re.fullmatch(r'[a-f0-9]{64}', digest)
                or Path(name).stem != digest[:16]
            ):
                raise ValueError(
                    'Invalid embedded PDF reference in All Parts PDF.'
                )
            if name not in restored:
                if progress:
                    progress(f'Restoring reference: {name}')
                raw = document.embfile_get(name)
                if hashlib.sha256(raw).hexdigest() != digest:
                    raise ValueError(
                        f'Embedded PDF changed or is damaged: {name}'
                    )
                destination.mkdir(parents=True, exist_ok=True)
                target = destination / (digest[:16] + '.pdf')
                temporary = None
                try:
                    temporary = create_temp_file(destination)
                    temporary.write_bytes(raw)
                    check_search_cancel(cancel)
                    os.replace(temporary, target)
                finally:
                    if temporary is not None:
                        temporary.unlink(missing_ok=True)
                restored[name] = str(target)
        sources = {}
        for source in result['sources']:
            original = source['path']
            source['path'] = sources[original] = restored[source['bundle_path']]
            source['original_path'] = original
        for record in result['records']:
            record['source'] = sources[record['source']]
            record['candidates'] = reference_candidates(record)
            for candidate in record['candidates']:
                candidate['original_path'] = candidate['path']
                candidate['path'] = candidate['content_path'] = restored[
                    candidate['bundle_path']
                ]
                candidate['verified'] = False
                candidate['comparison_eligible'] = False
                candidate.pop('pdf_review', None)
        result['imported_report'] = str(Path(path).resolve())
        check_search_cancel(cancel)
        return result
