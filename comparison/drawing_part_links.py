"""Trace a nameplate through drawing identifiers to canonical BOM rows."""

from copy import deepcopy
import math
from pathlib import Path
import re

from comparison.parts_view import description_tokens
from comparison.bom_comparison_summary import source_key
from comparison.part_discovery import component_pdf_required
from comparison.switch_links import location_tags
from input.bom_lookup import _compact, _manufacturer_parts, _type_pattern
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from input.pdf_folder_index import default_index_directory, write_snapshot
from ocr.cache import read_cached_items
from input.pdf_open import reading_pdf

TRACE_VERSION = 6
TEXT_CACHE_VERSION = 2
SHEET_CODE = re.compile(r'(?<![A-Z0-9])[A-Z]{2,4}\d{2}(?![A-Z0-9])')


def current_drawing_search(tree, node):
    saved = node.get('drawing_search')
    if not isinstance(saved, dict) or (
        saved.get('version') != TRACE_VERSION
        or saved.get('outline') != tree.get('outline', {}).get('sha256')
        or saved.get('bom') != tree.get('bom_sha256')
        or saved.get('material') != tree.get('material_sha256')
        or saved.get('query') != node['nameplate']['text']
        or not isinstance(saved.get('matches'), list)
        or saved.get('source_path')
        != source_key(tree.get('outline', {}).get('path', ''))
        or saved.get('bom_path') != source_key(tree.get('bom_path', ''))
        or saved.get('verified') is not False
    ):
        return None
    for match in saved['matches']:
        if (
            not isinstance(match, dict)
            or not isinstance(match.get('bom'), dict)
            or not isinstance(match.get('evidence'), list)
            or not match['evidence']
        ):
            return None
        for entry in match['evidence']:
            if not isinstance(entry, dict) or (
                entry.get('path') != tree['outline']['path']
                or entry.get('sha256') != saved['outline']
                or type(entry.get('page')) is not int
                or entry['page'] < 1
                or entry.get('coordinate_space') != 'display'
                or not isinstance(entry.get('bbox'), list)
                or len(entry['bbox']) != 4
                or any(
                    type(v) not in (int, float) or not math.isfinite(v)
                    for v in entry['bbox']
                )
                or entry['bbox'][2] <= entry['bbox'][0]
                or entry['bbox'][3] <= entry['bbox'][1]
                or not isinstance(entry.get('label'), str)
            ):
                return None
    return saved


def _cached_items(path, digest):
    items = read_cached_items(path, digest)
    if items is None or any(
        'bbox' not in item
        or item['bbox']['x1'] <= item['bbox']['x0']
        or item['bbox']['y1'] <= item['bbox']['y0']
        or not 0.9
        <= (item.get('confidence') if item.get('confidence') is not None else 1)
        <= 1
        for item in items
    ):
        return None
    return items


def drawing_match_indexes(project, node):
    tree = project['outline_organization']['tree']
    saved = current_drawing_search(tree, node) or {}
    return [
        (index, match)
        for match in saved.get('matches', [])
        if isinstance(match, dict)
        for index, item in enumerate(project['items'])
        if match.get('bom') == item['bom']
    ]


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise PdfExtractionCancelled('Drawing lookup canceled')


def _keyword_hits(items, query):
    terms = description_tokens(query)
    return [
        item
        for item in items
        if terms and terms <= description_tokens(item['text'])
    ]


def _distance(first, second):
    return math.hypot(
        max(first['x0'] - second['x1'], second['x0'] - first['x1'], 0),
        max(first['y0'] - second['y1'], second['y0'] - first['y1'], 0),
    )


def _device_pattern(tag):
    return re.compile(
        r'(?<![A-Z0-9_/-])' + re.escape(tag) + r'(?![A-Z0-9_/-])', re.I
    )


def _tag_matches(project, pages, tags, query, metadata, cancel):
    found = []
    printed = {}
    for tag in tags:
        pattern = _device_pattern(tag)
        for number, items in pages.items():
            _cancelled(cancel)
            for item in items:
                if not pattern.search(item['text']):
                    continue
                printed.setdefault(tag, []).append(
                    dict(
                        path=metadata['path'],
                        sha256=metadata['sha256'],
                        page=number,
                        bbox=[
                            item['bbox'][key]
                            for key in ('x0', 'y0', 'x1', 'y1')
                        ],
                        coordinate_space='display',
                        label=f'{query} -> exact printed device tag: {tag} (review)',
                        method=item.get('method', 'native text'),
                    )
                )
    for item in project['items']:
        evidence = [
            entry
            for tag in location_tags(item['bom'].get('location', ''))
            for entry in printed.get(tag, [])
        ]
        if evidence:
            row = item['bom']
            match = dict(bom=deepcopy(row), evidence=evidence)
            part_pattern = (
                _type_pattern(row.get('part_number', ''))
                if len(_compact(row.get('part_number', ''))) >= 4
                else None
            )
            if part_pattern:
                for number in sorted({entry['page'] for entry in evidence}):
                    _cancelled(cancel)
                    for text in pages[number]:
                        if not part_pattern.search(text['text'].upper()):
                            continue
                        match['matched_part_number'] = row['part_number']
                        evidence.append(
                            dict(
                                path=metadata['path'],
                                sha256=metadata['sha256'],
                                page=number,
                                bbox=[
                                    text['bbox'][key]
                                    for key in ('x0', 'y0', 'x1', 'y1')
                                ],
                                coordinate_space='display',
                                label=f'{query} -> part number: {row["part_number"]} -> BOM {row["item"]} (review)',
                                method=text.get('method', 'native text'),
                            )
                        )
            found.append(match)
    return found


def _matches(project, pages, query, metadata, *, cancel=None):
    selected = description_tokens(query)
    if not selected:
        return []
    keywords_by_page = {}
    for number, items in pages.items():
        _cancelled(cancel)
        keywords = _keyword_hits(items, query)
        if keywords:
            keywords_by_page[number] = keywords
    materials = [
        (
            result,
            *_manufacturer_parts(
                result['material'].get('manufacturer_info', '')
            ),
        )
        for result in (project.get('material_report') or {}).get('results', [])
    ]
    found = []
    for item in project['items']:
        _cancelled(cancel)
        row = item['bom']
        brand, model = _manufacturer_parts(row.get('manufacturer_info', ''))
        aliases = [row.get('description', '')]
        for result, material_brand, material_model in materials:
            material = result['material']
            if result.get('bom') == row or (
                model
                and _compact(model) == _compact(material_model)
                and _compact(brand) == _compact(material_brand)
            ):
                aliases.append(material.get('description', ''))
        related = any(selected <= description_tokens(text) for text in aliases)
        row_pages = dict(keywords_by_page)
        part_pattern = (
            _type_pattern(row.get('part_number', ''))
            if len(_compact(row.get('part_number', ''))) >= 4
            else None
        )
        if related and part_pattern:
            for number, items in pages.items():
                _cancelled(cancel)
                if number not in row_pages:
                    hits = [
                        item
                        for item in items
                        if part_pattern.search(item['text'].upper())
                    ]
                    if hits:
                        row_pages[number] = hits
        identifiers = [
            (row.get('part_number', ''), 'part number'),
            (model, 'model'),
        ]
        identifiers += [
            (tag, 'device tag')
            for tag in location_tags(row.get('location', ''))
        ]
        evidence = []
        exact_part_number = False
        for number, keywords in row_pages.items():
            _cancelled(cancel)
            items = pages[number]
            for identifier, kind in identifiers:
                if number not in keywords_by_page and kind != 'part number':
                    continue
                if len(_compact(identifier)) < (
                    2 if kind == 'device tag' else 4
                ):
                    continue
                pattern = (
                    _type_pattern(identifier)
                    if kind != 'device tag'
                    else _device_pattern(identifier)
                )
                for text in items:
                    if not pattern or not pattern.search(text['text'].upper()):
                        continue
                    anchor = min(
                        keywords,
                        key=lambda keyword: _distance(
                            text['bbox'], keyword['bbox']
                        ),
                    )
                    nearby = _distance(text['bbox'], anchor['bbox']) <= max(
                        72,
                        12
                        * min(
                            anchor['bbox']['y1'] - anchor['bbox']['y0'],
                            anchor['bbox']['x1'] - anchor['bbox']['x0'],
                        ),
                    )
                    # A short tag elsewhere on a busy page needs independent description evidence.
                    if not related and (kind == 'device tag' or not nearby):
                        continue
                    if kind == 'part number' and (related or nearby):
                        exact_part_number = True
                    for source, label in [
                        (
                            anchor,
                            query
                            if number in keywords_by_page
                            else f'part number: {identifier}',
                        ),
                        (text, f'{kind}: {identifier}'),
                    ]:
                        entry = {
                            'path': metadata['path'],
                            'sha256': metadata['sha256'],
                            'page': number,
                            'bbox': [
                                source['bbox'][key]
                                for key in ('x0', 'y0', 'x1', 'y1')
                            ],
                            'coordinate_space': 'display',
                            'label': f'{query} -> {label} -> BOM {row["item"]}: {row["part_number"]} (review)',
                            'method': source.get('method', 'native text'),
                        }
                        if entry not in evidence:
                            evidence.append(entry)
        if evidence:
            match = {'bom': deepcopy(row), 'evidence': evidence}
            if exact_part_number:
                match['matched_part_number'] = row['part_number']
            found.append(match)
    return found


def trace_drawing_parts(
    project, tag, *, cache_dir=None, progress=None, cancel=None, recognize=None
):
    """Trace one label using the same search as the complete outline workflow."""
    return trace_outline_parts(
        project,
        tags=[tag],
        cache_dir=cache_dir,
        progress=progress,
        cancel=cancel,
        recognize=recognize,
    )[tag]


def trace_project_parts(
    project,
    *,
    cache_dir=None,
    progress=None,
    cancel=None,
    recognize=None,
    on_result=None,
):
    """Attach complete outline lookup results without altering the caller's reviews."""
    searches = trace_outline_parts(
        project,
        cache_dir=cache_dir,
        progress=progress,
        cancel=cancel,
        recognize=recognize,
        on_result=on_result,
    )
    result = deepcopy(project)
    for node in result['outline_organization']['tree']['nodes']:
        if node['tag'] in searches:
            node['drawing_search'] = searches[node['tag']]
    return result


def trace_outline_parts(
    project,
    *,
    tags=None,
    cache_dir=None,
    progress=None,
    cancel=None,
    recognize=None,
    on_result=None,
):
    """Match every requested equipment label with one shared document/OCR pass."""
    import pymupdf

    tree = project['outline_organization']['tree']
    nodes = {
        node['tag']: node
        for node in tree['nodes']
        if node['kind'] == 'nameplate' and (tags is None or node['tag'] in tags)
    }
    if tags is not None and set(tags) - nodes.keys():
        raise ValueError(
            'Unknown outline label: '
            + ', '.join(sorted(set(tags) - nodes.keys()))
        )
    source = tree['outline']
    results, pending = {}, {}
    for tag, node in nodes.items():
        _cancelled(cancel)
        result = {
            'version': TRACE_VERSION,
            'source_path': source_key(source['path']),
            'bom_path': source_key(project['bom']['path']),
            'outline': source['sha256'],
            'bom': tree['bom_sha256'],
            'material': tree.get('material_sha256'),
            'query': node['nameplate']['text'],
            'matches': [],
            'pages_checked': [],
            'ocr_pages': [],
            'verified': False,
        }
        if not component_pdf_required(node):
            result.update(
                status='LABEL ONLY', message='Label only; no part PDF required.'
            )
        elif tags is None and current_drawing_search(tree, node):
            result = deepcopy(current_drawing_search(tree, node))
        else:
            pending[tag] = node
        results[tag] = result
    if not any(component_pdf_required(node) for node in nodes.values()):
        return results

    def check_sources():
        checked = set()
        for metadata in [source, project['bom'], tree.get('material_list', {})]:
            _cancelled(cancel)
            key = (metadata.get('path'), metadata.get('sha256'))
            if key[0] and key not in checked:
                if file_digest(key[0]) != key[1]:
                    raise ValueError(
                        'Source document changed; reload the current drawing and BOM before tracing parts.'
                    )
                checked.add(key)

    check_sources()
    published = set()

    def publish(tag):
        result = results[tag]
        if 'status' not in result:
            result['status'] = (
                'MATCH'
                if len(result['matches']) == 1
                else 'MULTIPLE MATCHES'
                if result['matches']
                else 'NO MATCH'
            )
            result['message'] = (
                f'{len(result["matches"])} BOM match(es) from drawing identifiers. Review model, revision and placement.'
                if result['matches']
                else 'No drawing identifier could be linked to a BOM row. Choose BOM match to review the source; a broad keyword PDF was not selected.'
            )
        if on_result and tag not in published:
            check_sources()
            on_result(tag, deepcopy(result))
            published.add(tag)

    for tag in results.keys() - pending.keys():
        publish(tag)
    if not pending:
        return results
    if progress:
        progress(
            f'Cross-referencing {len(pending)} part labels through the complete outline...'
        )
    cache = (
        Path(cache_dir)
        if cache_dir
        else default_index_directory().parent / 'drawing-links'
    )
    engine = None
    with reading_pdf(source['path']) as document:
        if document.needs_pass:
            raise ValueError('Drawing PDF requires a password')
        native_cache = (
            cache / f'{source["sha256"]}-native-v{TEXT_CACHE_VERSION}.json'
        )
        native = _cached_items(native_cache, source['sha256'])
        if native is None or any(
            type(item.get('page')) is not int
            or not 1 <= item['page'] <= len(document)
            for item in native
        ):
            native = []
            for number, page in enumerate(document, 1):
                _cancelled(cancel)
                for block in page.get_text('dict')['blocks']:
                    for line in block.get('lines', []):
                        text = ' '.join(
                            span['text'] for span in line['spans']
                        ).strip()
                        if text:
                            box = (
                                pymupdf.Rect(line['bbox'])
                                * page.rotation_matrix
                            )
                            native.append(
                                dict(
                                    page=number,
                                    text=text,
                                    bbox=dict(
                                        zip(('x0', 'y0', 'x1', 'y1'), box)
                                    ),
                                    method='native text',
                                )
                            )
            write_snapshot(
                native_cache,
                {'source_digest': source['sha256'], 'items': native},
                cancel,
            )
        pages = {number: [] for number in range(1, len(document) + 1)}
        for item in native:
            pages[item['page']].append(item)
        excluded = set(tree.get('material_list', {}).get('pages', []))
        legend_boxes = {}
        for plate in tree['nodes']:
            if plate['kind'] != 'nameplate':
                continue
            location = plate['nameplate'].get('source', {})
            if location.get('legend_order') is not None and location.get(
                'bbox'
            ):
                legend_boxes.setdefault(
                    location.get('page', source.get('page')), []
                ).append(location['bbox'])

        def outside_legend(number, items):
            return [
                item
                for item in items
                if not any(
                    box['x0']
                    <= (item['bbox']['x0'] + item['bbox']['x1']) / 2
                    <= box['x1']
                    and box['y0']
                    <= (item['bbox']['y0'] + item['bbox']['y1']) / 2
                    <= box['y1']
                    for box in legend_boxes.get(number, [])
                )
            ]

        indexes = [
            number
            for number, items in pages.items()
            if any(
                re.search(
                    r'\b(?:DL\d{2}|DRAWING\s+(?:LIST|INDEX)|TABLE OF CONTENTS)\b',
                    item['text'],
                    re.I,
                )
                for item in items
            )
        ]
        diagram_pages = {
            number: outside_legend(number, items)
            for number, items in pages.items()
            if number not in excluded and number not in indexes
        }
        for tag in pending:
            results[tag]['pages_checked'] = list(diagram_pages)
        known_tags = {
            tag: _device_pattern(tag)
            for item in project['items']
            for tag in location_tags(item['bom'].get('location', ''))
            if len(_compact(tag)) >= 2
        }
        label_tags = {
            tag: tuple(
                device
                for device, pattern in known_tags.items()
                if pattern.search(tag + ' ' + node['nameplate']['text'])
            )
            for tag, node in pending.items()
        }

        def match_pending(candidate_pages):
            queries = {}
            previous = len(pending)
            for tag in list(pending):
                _cancelled(cancel)
                query = results[tag]['query']
                if query not in queries:
                    queries[query] = _matches(
                        project, candidate_pages, query, source, cancel=cancel
                    )
                matches = deepcopy(queries[query])
                for match in _tag_matches(
                    project,
                    candidate_pages,
                    label_tags[tag],
                    query,
                    source,
                    cancel,
                ):
                    existing = next(
                        (
                            saved
                            for saved in matches
                            if saved['bom'] == match['bom']
                        ),
                        None,
                    )
                    if existing is None:
                        matches.append(match)
                    else:
                        if match.get('matched_part_number'):
                            existing['matched_part_number'] = match[
                                'matched_part_number'
                            ]
                        existing['evidence'].extend(
                            entry
                            for entry in match['evidence']
                            if entry not in existing['evidence']
                        )
                exact = [
                    match
                    for match in matches
                    if match.get('matched_part_number')
                ]
                if exact:
                    matches = exact
                if matches:
                    results[tag]['matches'] = matches
                    del pending[tag]
                    publish(tag)
                    if progress:
                        parts = ', '.join(
                            match['bom']['part_number'] for match in matches
                        )
                        progress(
                            f'{tag}: drawing references found for {parts}; review model and placement.'
                        )
            if progress and len(pending) != previous:
                progress(
                    f'Outline matches found for {previous - len(pending)} more part labels; {len(pending)} still need a drawing match.'
                )

        match_pending(diagram_pages)
        ocr_pages, needs_ocr = {}, {}

        def cache_path(number):
            return (
                cache
                / f'{source["sha256"]}-diagram-v{TEXT_CACHE_VERSION}-page-{number}.json'
            )

        def mark_ocr(number):
            for tag in pending:
                if number not in results[tag]['ocr_pages']:
                    results[tag]['ocr_pages'].append(number)

        def readable_as_image(number):
            if number not in needs_ocr:
                page = document[number - 1]
                needs_ocr[number] = bool(
                    recognize is not None
                    or page.get_images()
                    or page.get_drawings()
                )
            return needs_ocr[number]

        def read_ocr(number):
            nonlocal engine
            _cancelled(cancel)
            mark_ocr(number)
            if number in ocr_pages:
                return ocr_pages[number]
            items = _cached_items(cache_path(number), source['sha256'])
            if items is None:
                if progress:
                    progress(
                        f'Reading outline page {number}/{len(document)} for {len(pending)} unresolved part labels. First read is cached; Cancel stops the lookup.'
                    )
                import numpy as np
                from ocr.engine import create_ocr, run_ocr

                page = document[number - 1]
                scale = min(2, 4000 / max(page.rect.width, page.rect.height))
                pixmap = page.get_pixmap(
                    matrix=pymupdf.Matrix(scale, scale), alpha=False
                )
                pixels = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
                    pixmap.height, pixmap.width, pixmap.n
                )
                image = pixels[:, :, ::-1].copy()
                if recognize is None:
                    if engine is None:
                        engine = create_ocr()
                    raw = run_ocr(engine, image, min_confidence=0.9)
                else:
                    raw = recognize(image, number)
                _cancelled(cancel)
                items = [
                    dict(
                        item,
                        bbox={
                            key: value / scale
                            for key, value in item['bbox'].items()
                        },
                        method='OCR',
                    )
                    for item in raw
                    if 'bbox' in item
                    and all(
                        type(item['bbox'].get(key)) in (int, float)
                        and math.isfinite(item['bbox'][key])
                        for key in ('x0', 'y0', 'x1', 'y1')
                    )
                    and item['bbox']['x1'] > item['bbox']['x0']
                    and item['bbox']['y1'] > item['bbox']['y0']
                    and type(item.get('confidence', 1)) in (int, float)
                    and 0.9 <= item.get('confidence', 1) <= 1
                ]
                write_snapshot(
                    cache_path(number),
                    {'source_digest': source['sha256'], 'items': items},
                    cancel,
                )
            ocr_pages[number] = pages[number] + items
            return ocr_pages[number]

        # Cached evidence anywhere in the outline should win before new OCR work.
        if pending:
            for number in diagram_pages:
                _cancelled(cancel)
                saved = _cached_items(cache_path(number), source['sha256'])
                if saved is not None:
                    ocr_pages[number] = pages[number] + saved
                    diagram_pages[number] = outside_legend(
                        number, ocr_pages[number]
                    )
                    mark_ocr(number)
            match_pending(diagram_pages)
        if pending:
            sheet_pages = {}
            for number, items in pages.items():
                for item in items:
                    for code in SHEET_CODE.findall(item['text'].upper()):
                        sheet_pages.setdefault(code, set()).add(number)
            promising = set()
            if len(diagram_pages) <= 2:
                promising.update(
                    number
                    for number in diagram_pages
                    if readable_as_image(number)
                )
            for _, title, number, *_ in document.get_toc():
                if number in diagram_pages and any(
                    _keyword_hits([{'text': title}], results[tag]['query'])
                    for tag in pending
                ):
                    promising.add(number)
            for number in indexes:
                items = pages[number]
                if len(
                    ' '.join(item['text'] for item in items)
                ) < 400 and readable_as_image(number):
                    items = read_ocr(number)
                for tag in pending:
                    for keyword in _keyword_hits(items, results[tag]['query']):
                        box = keyword['bbox']
                        for item in items:
                            other = item['bbox']
                            if abs(
                                (
                                    other['y0']
                                    + other['y1']
                                    - box['y0']
                                    - box['y1']
                                )
                                / 2
                            ) <= max(6, box['y1'] - box['y0']):
                                for code in SHEET_CODE.findall(
                                    item['text'].upper()
                                ):
                                    promising.update(
                                        sheet_pages.get(code, set())
                                        & diagram_pages.keys()
                                    )
            for number in sorted(promising):
                diagram_pages[number] = outside_legend(number, read_ocr(number))
            match_pending(diagram_pages)
        if pending:
            remaining = sorted(
                set(diagram_pages) - ocr_pages.keys(),
                key=lambda number: not any(
                    _keyword_hits(diagram_pages[number], results[tag]['query'])
                    for tag in pending
                ),
            )
            for number in remaining:
                _cancelled(cancel)
                if not readable_as_image(number):
                    continue
                diagram_pages[number] = outside_legend(number, read_ocr(number))
                match_pending({number: diagram_pages[number]})
                if not pending:
                    break
    check_sources()
    for tag in results:
        publish(tag)
    return results
