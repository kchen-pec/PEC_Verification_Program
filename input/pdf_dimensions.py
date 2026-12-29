"""Multipage native/OCR evidence with bounded raster memory and PDF-point provenance."""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from parsing.pdf_dimensions import declared_units, alternate_units, parse_annotation, unit_name
from parsing.pdf_dimensions import NUMBER, size_pair
from input.pdf_open import reading_pdf


class PdfExtractionCancelled(Exception):
    """Raised when an extraction cancellation is requested."""


def _ocr_issues(issues):
    return [
        issue
        for issue in issues
        if not issue.startswith(
            (
                'MuPDF diagnostics:',
                'MuPDF page diagnostics:',
                'PDF required repair ',
            )
        )
    ]


def page_needs_ocr(page):
    return bool(
        page.get('needs_ocr')
        and (
            not page.get('ocr_attempted') or _ocr_issues(page.get('issues', []))
        )
    )


def file_digest(path):
    from input.bom_sources import verify_bundle

    expected = verify_bundle(path)
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    value = digest.hexdigest()
    if expected is not None and value != expected:
        raise ValueError(
            'Combined BOM cache changed. Add the original BOM PDFs again.'
        )
    return value


def select_pages(value, count):
    if value is None or value == 'all':
        return list(range(1, count + 1))
    if isinstance(value, str):
        pages = []
        for part in value.split(','):
            pair = part.strip().split('-')
            if len(pair) == 1:
                pages.append(int(pair[0]))
            elif len(pair) == 2 and int(pair[0]) <= int(pair[1]):
                start, stop = map(int, pair)
                if start < 1 or stop > count:
                    raise ValueError(f'PDF pages must be between 1 and {count}')
                pages.extend(range(start, stop + 1))
            else:
                raise ValueError('Pages must be all or ranges such as 1-3,8,12')
    else:
        pages = list(value)
    if not pages or any(
        type(p) is not int or p < 1 or p > count for p in pages
    ):
        raise ValueError(f'PDF pages must be between 1 and {count}')
    return sorted(set(pages))


def _cutout_pairs(items):
    """Keep both explicit sizes in a prose cutout specification."""
    scalar = rf'({NUMBER})(?:\s*(?:\u00b1|\+/-)\s*({NUMBER}))?\s*(mm|inches|inch|in\b)'
    pairs = []
    for item in items:
        if item.get('cutout_label') or item.get('size_pair'):
            continue
        # A standalone "92+0.8 x 45+0.6" label: two sizes, page unit applies.
        split = size_pair(item['text'])
        if split:
            pairs.extend(dict(item, text=text, size_pair=True) for text in split)
            continue
        if not re.search(r'\bCUTOUT\b', item['text'], re.I):
            continue
        match = re.search(
            scalar + r'\s*[x\u00d7]\s*' + scalar, item['text'], re.I
        )
        if not match:
            # "PANEL CUTOUT 92 x 45": no units printed, the page unit applies.
            split = size_pair(
                re.sub(
                    r'^.*?\bCUT[- ]?OUT\b(?:\s+(?:DIMENSIONS?|SIZE)\b)?\s*[:=]?\s*',
                    '', item['text'], flags=re.I,
                )
            )
            label = dict(text=item['text'], bbox=item['bbox'], method=item['method'])
            pairs.extend(
                dict(item, text=text, size_pair=True, cutout_label=label)
                for text in split or ()
            )
            continue
        for value, tolerance, unit in (match.groups()[:3], match.groups()[3:]):
            text = value + ' ' + unit
            if tolerance:
                text += ' +/- ' + tolerance + ' ' + unit
            pairs.append(
                dict(
                    item,
                    text=text,
                    size_pair=True,
                    cutout_label=dict(
                        text=item['text'],
                        bbox=item['bbox'],
                        method=item['method'],
                    ),
                )
            )
    return pairs


def _page_units(items):
    """Read explicit captions and paired unit labels next to a drawing legend."""
    text = '\n'.join(item['text'] for item in items)
    unit, alternate = declared_units(text), alternate_units(text)
    legends = set()
    for label in items:
        if not re.fullmatch(
            r'\s*(?:LEGEND|DIMENSIONS)\s*', label['text'], re.I
        ):
            continue
        x0, y0, x1, y1 = label['bbox']
        height = max(1, y1 - y0)
        nearby = [
            item
            for item in items
            if abs((item['bbox'][0] + item['bbox'][2] - x0 - x1) / 2)
            <= max(x1 - x0, 3 * height)
            and y1 <= item['bbox'][1] <= y1 + 7 * height
        ]
        for primary in nearby:
            if not re.fullmatch(
                r'IN|INCH|INCHES|MM', primary['text'].strip(), re.I
            ):
                continue
            for secondary in nearby:
                match = re.fullmatch(
                    r'\(\s*(IN|INCH|INCHES|MM)\s*\)',
                    secondary['text'].strip(),
                    re.I,
                )
                if (
                    match
                    and primary['bbox'][3]
                    <= secondary['bbox'][1]
                    <= primary['bbox'][3] + 3 * height
                ):
                    pair = (
                        unit_name(primary['text'].strip()),
                        unit_name(match[1]),
                    )
                    if pair[0] != pair[1]:
                        legends.add(pair)
    if len(legends) == 1:
        primary, secondary = next(iter(legends))
        if unit and unit != primary:
            return None, None
        return primary, secondary
    return (None, None) if legends else (unit, alternate)


def _cutout_labels(items, unit, alternate_unit):
    """Associate a standalone CUTOUT with a unique number on the preceding line.

    Coordinates are relative to text direction and size, including rotated
    text. Ambiguous or distant labels stay unassigned; no table region is used.
    """
    parsed = [parse_annotation(i['text'], unit, alternate_unit) for i in items]
    features = {}
    for index, label in enumerate(items):
        if label.get('cutout_label'):
            features[index] = label['cutout_label']
            continue
        if not re.fullmatch(r'\s*CUTOUT\s*', label['text'], re.I):
            if re.search(r'\bCUTOUT\b', label['text'], re.I) and parsed[index]:
                features[index] = label
            continue
        dx, dy = label.get('direction', (1, 0))
        box = label['bbox']
        center = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        along = abs(dx) * (box[2] - box[0]) + abs(dy) * (box[3] - box[1])
        height = max(
            1, abs(dy) * (box[2] - box[0]) + abs(dx) * (box[3] - box[1])
        )
        neighbors = []
        for other, (item, value) in enumerate(zip(items, parsed)):
            if (
                not value
                or value.get('value') is None
                or value.get('bare_integer')
                or value.get('parse_incomplete')
            ):
                continue
            odx, ody = item.get('direction', (1, 0))
            if dx * odx + dy * ody < 0.95:
                continue
            b = item['bbox']
            offset = (
                (b[0] + b[2]) / 2 - center[0],
                (b[1] + b[3]) / 2 - center[1],
            )
            across = -dy * offset[0] + dx * offset[1]
            if (
                -3 * height <= across < -0.3 * height
                and abs(dx * offset[0] + dy * offset[1]) <= along / 2
            ):
                neighbors.append(other)
        if len(neighbors) == 1:
            features[neighbors[0]] = label
    return features


def _raster_lines(page, dpi=150):
    """Straight lines in the rendered page, in PDF points (for scanned drawings)."""
    import cv2
    import numpy as np
    import pymupdf

    from config import CV_CANNY_HIGH, CV_CANNY_LOW, CV_MIN_LINE_LENGTH

    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    image = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)
    found = cv2.HoughLinesP(
        cv2.Canny(image[:, : pix.width], CV_CANNY_LOW, CV_CANNY_HIGH),
        1, np.pi / 180, 50,
        minLineLength=CV_MIN_LINE_LENGTH,
        maxLineGap=2,  # small gap: lettering must not merge into a line
    )
    scale, x0, y0 = 72 / dpi, page.rect.x0, page.rect.y0
    return [
        (ax * scale + x0, ay * scale + y0, bx * scale + x0, by * scale + y0)
        for (ax, ay, bx, by), in (found if found is not None else ())
    ]


def _on_dimension_lines(page, items, parsed):
    """Indexes of bare integers printed along a vector dimension line.

    Balloons sit in circles and page numbers stand alone; a dimension value
    sits on (or in a gap of) a straight line parallel to its text.
    Scanned pages use straight lines found in the rendered image.
    """
    wanted = [i for i, p in enumerate(parsed) if p and p.get('bare_integer')]
    if not wanted:
        return set()
    limit = 0.5 * max(page.rect.width, page.rect.height)  # not frames/footer rules
    lines = [
        (*entry[1], *entry[2])
        for drawing in page.get_drawings()
        for entry in drawing['items']
        if entry[0] == 'l'
    ]
    if any(items[i]['method'] != 'native_text' for i in wanted):
        lines += _raster_lines(page)
    segments = []
    for ax, ay, bx, by in lines:
        length = math.hypot(bx - ax, by - ay)
        if 0 < length <= limit:
            segments.append((ax, ay, bx - ax, by - ay, length))
    found = set()
    for i in wanted:
        x0, y0, x1, y1 = items[i]['bbox']
        dx, dy = items[i].get('direction', (1, 0))
        width = abs(dx) * (x1 - x0) + abs(dy) * (y1 - y0)
        height = max(1, abs(dy) * (x1 - x0) + abs(dx) * (y1 - y0))
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        sides = set()
        for ax, ay, vx, vy, length in segments:
            if abs(vx * dx + vy * dy) / length < 0.99 or length < 1.5 * width:
                continue
            across = ((cx - ax) * vy - (cy - ay) * vx) / length
            along = ((cx - ax) * vx + (cy - ay) * vy) / length
            # Collinear with a dimension line broken around the text.
            if abs(across) <= 0.3 * height and (
                min(abs(along), abs(along - length)) <= width
            ):
                sides = {0}
                break
            if abs(across) <= 1.5 * height and 0 <= along <= length:
                sides.add(across > 0)
        # A rule on both sides is a table row, not a dimension line.
        if len(sides) == 1:
            found.add(i)
    return found


def _native(page):
    items = []
    # TEXTFLAGS_TEXT excludes image bytes from the extracted dictionary.
    import pymupdf

    for block in page.get_text('dict', flags=pymupdf.TEXTFLAGS_TEXT)['blocks']:
        for line in block.get('lines', []):
            direction = line.get('dir', (1, 0))
            groups = []
            for span in line['spans']:
                if not span['text'].strip():
                    continue
                if groups:
                    previous = groups[-1][-1]
                    # Split distant table cells; preserve nearby symbol/unit spans.
                    gap = (
                        (span['bbox'][0] - previous['bbox'][2])
                        if abs(direction[0]) > 0.9
                        else 0
                    )
                    if gap > max(span['size'], previous['size']) * 1.5:
                        groups.append([])
                else:
                    groups.append([])
                groups[-1].append(span)
            for spans in groups:
                text = ' '.join(span['text'] for span in spans).strip()
                box = [
                    min(s['bbox'][0] for s in spans),
                    min(s['bbox'][1] for s in spans),
                    max(s['bbox'][2] for s in spans),
                    max(s['bbox'][3] for s in spans),
                ]
                _merge_observation(
                    items,
                    {
                        'text': text,
                        'bbox': box,
                        'method': 'native_text',
                        'confidence': None,
                        'direction': list(direction),
                        # A scan's hidden text layer has alpha 0: it is OCR too.
                        'visible': all(s.get('alpha', 0) > 0 for s in spans),
                    },
                )
    return items


def _printed_text(page, items):
    """Native text a reader can see: not a hidden layer, not under an image."""
    log = page.get_bboxlog()
    first = next((i for i, (kind, _) in enumerate(log) if 'text' in kind), 0)
    images = [box for kind, box in log[first:] if kind == 'fill-image']
    return [
        item
        for item in items
        if item.get('visible')
        and '\ufffd' not in item['text']
        and not any(_overlap(item['bbox'], box) for box in images)
    ]


def _rereads_printed_text(reading, printed):
    """True when OCR only read printed native text again, rightly or wrongly."""
    x0, y0, x1, y1 = reading['bbox']
    covered = 0
    for item in printed:
        a, b, c, d = item['bbox']
        area = max(0, min(x1, c) - max(x0, a)) * max(0, min(y1, d) - max(y0, b))
        if not area:
            continue
        covered += area
        old, new = (''.join(i['text'].split()) for i in (item, reading))
        # Same digits plus a symbol: a diameter sign or point drawn as artwork.
        if (
            _overlap(item['bbox'], reading['bbox']) >= 0.65
            and len(new) > len(old)
            and re.sub(r'\D', '', new) == re.sub(r'\D', '', old)
        ):
            return False
    return covered >= 0.5 * (x1 - x0) * (y1 - y0) > 0


def _quantity_labels(items, parsed):
    """Attach a separate count to a uniquely nearby hole/thread callout, or to
    a lone nearby length (a scan that lost its Ø)."""
    associations, consumed = {}, set()
    for label_index, label in enumerate(items):
        match = re.fullmatch(
            r'\s*\(?\s*(\d+)\s*(?:HOLES?|PL|PLCS?|PLACES)\.?\s*\)?\s*',
            label['text'],
            re.I,
        )
        if not match:
            continue
        neighbors = []
        for index, (item, annotation) in enumerate(zip(items, parsed)):
            # Linear too: scans often drop the Ø, leaving "0.221" over "(3 PL)".
            if not annotation or annotation['category'] not in {
                'diameter',
                'thread',
                'linear',
            }:
                continue
            a, b = item['bbox'], label['bbox']
            dx, dy = item.get('direction', (1, 0))
            height = max(1, abs(dy) * (a[2] - a[0]) + abs(dx) * (a[3] - a[1]))
            ox, oy = (b[0] + b[2] - a[0] - a[2]) / 2, (
                b[1] + b[3] - a[1] - a[3]
            ) / 2
            along, across = abs(dx * ox + dy * oy), abs(-dy * ox + dx * oy)
            width = abs(dx) * max(a[2] - a[0], b[2] - b[0]) + abs(dy) * max(
                a[3] - a[1], b[3] - b[1]
            )
            if across <= 3 * height and along <= width / 2 + height:
                neighbors.append(((along + across) / height, index))
        holes = [
            pair for pair in neighbors
            if parsed[pair[1]]['category'] != 'linear'
        ]
        # A nearby hole or thread always owns the count; a length gets it
        # only when it is the single candidate, never by breaking a tie.
        neighbors = sorted(holes or neighbors)
        if not neighbors:
            continue
        if not holes and (
            len(neighbors) > 1 and neighbors[1][0] <= neighbors[0][0] + 0.1
        ):
            continue
        nearest = [
            index
            for distance, index in neighbors
            if distance <= neighbors[0][0] + 0.1
        ]
        for index in nearest:
            associations.setdefault(index, []).append(label_index)
            annotation = parsed[index]
            quantity = int(match[1])
            if (
                len(nearest) != 1
                or quantity < 1
                or (
                    annotation.get('explicit_quantity')
                    and annotation['quantity'] != quantity
                )
                or label.get('conflicting_text')
            ):
                annotation['parse_incomplete'] = True
            else:
                annotation['quantity'] = quantity
                annotation['explicit_quantity'] = True
        if len(nearest) == 1:
            consumed.add(label_index)
    return associations, consumed


def _overlap(a, b):
    area = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(
        0, min(a[3], b[3]) - max(a[1], b[1])
    )
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return area / small if small > 0 else 0


def _lost_decimal_point(full, other):
    """True when a weaker OCR pass read "5.47" again as "547"."""
    text = ''.join(full['text'].split())
    scores = full.get('confidence'), other.get('confidence')
    return (
        None not in scores
        and scores[0] >= scores[1]
        and any(
            text[:i] + text[i + 1 :] == ''.join(other['text'].split())
            for i, char in enumerate(text)
            if char == '.' and text[i + 1 : i + 2].isdigit()
        )
    )


def _merge_observation(items, new):
    for old in items:
        if _overlap(old['bbox'], new['bbox']) < 0.65:
            continue
        if ''.join(old['text'].split()) == ''.join(new['text'].split()):
            old.setdefault('supporting_methods', []).append(new['method'])
            return
        if _lost_decimal_point(old, new):
            return
        if _lost_decimal_point(new, old):
            old.update(new)
            return
        # Keep conflicting readings rather than choosing the largest OCR score.
        old.setdefault('conflicting_text', []).append(new['text'])
        new.setdefault('conflicting_text', []).append(old['text'])
    items.append(new)


def _ocr_tiles(
    page,
    recognize,
    dpi,
    tile_pixels=1800,
    rotations=(0, 90, 270),
    cancel_event=None,
    progress=None,
    region=None,
):
    import numpy as np
    import pymupdf

    def check_cancelled():
        if cancel_event is not None and cancel_event.is_set():
            raise PdfExtractionCancelled()

    scale = dpi / 72
    edge, overlap = tile_pixels / scale, 96 / scale
    step = edge - overlap
    rect = page.rect if region is None else pymupdf.Rect(region) & page.rect
    rows = max(1, math.ceil(max(0, rect.height - overlap) / step))
    columns = max(1, math.ceil(max(0, rect.width - overlap) / step))
    for y in range(rows):
        for x in range(columns):
            check_cancelled()
            clip = pymupdf.Rect(
                rect.x0 + x * step,
                rect.y0 + y * step,
                min(rect.x1, rect.x0 + x * step + edge),
                min(rect.y1, rect.y0 + y * step + edge),
            )
            pix = page.get_pixmap(
                matrix=pymupdf.Matrix(scale, scale),
                clip=clip,
                colorspace=pymupdf.csRGB,
                alpha=False,
            )
            image = (
                np.frombuffer(pix.samples, dtype=np.uint8)
                .reshape(pix.height, pix.width, 3)[:, :, ::-1]
                .copy()
            )
            for rotation in rotations:
                check_cancelled()
                if progress:
                    progress(
                        f'OCR section {y * columns + x + 1}/{rows * columns}, rotation {rotation}'
                    )
                rotated = (
                    image
                    if rotation == 0
                    else np.ascontiguousarray(np.rot90(image, k=rotation // 90))
                )
                for item in recognize(rotated):
                    check_cancelled()
                    box = item.get('bbox')
                    if not box:
                        continue
                    a, b, c, d = [
                        float(box[k]) for k in ('x0', 'y0', 'x1', 'y1')
                    ]
                    if rotation == 90:
                        a, b, c, d = pix.width - d, a, pix.width - b, c
                    elif rotation == 270:
                        a, b, c, d = b, pix.height - c, d, pix.height - a
                    yield {
                        'text': item['text'],
                        'confidence': item.get('confidence'),
                        'method': f'ocr_{rotation}',
                        'direction': [1, 0] if rotation == 0 else [0, 1 if rotation == 90 else -1],
                        'bbox': [
                            (a + pix.x) / scale,
                            (b + pix.y) / scale,
                            (c + pix.x) / scale,
                            (d + pix.y) / scale,
                        ],
                    }


def extract_pdf_dimensions(
    path,
    part_number,
    *,
    pages=None,
    ocr_mode='auto',
    dpi=300,
    progress=None,
    recognize=None,
    cache_dir=None,
    cancel_event=None,
    ocr_progress=None,
    ocr_engine=None,
    mounting_area=None,
    ocr_pages=None,
):
    """ocr_pages: known dimension pages. When given, other pages with readable
    text are OCR'd only if their text mentions dimensions; model and ordering
    pages keep their native reading."""
    import pymupdf
    from input.pdf_mounting import validate_area

    area = validate_area(mounting_area) if mounting_area is not None else None
    # MuPDF may recover a damaged page while printing repeated low-level
    # messages. Keep the diagnostic in the page record for review instead.
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    pymupdf.TOOLS.mupdf_warnings()
    path = Path(path).resolve()
    if (
        ocr_mode not in {'auto', 'always', 'never', 'cached'}
        or type(dpi) is not int
        or not 150 <= dpi <= 600
    ):
        raise ValueError(
            'OCR mode must be auto/always/never/cached and DPI between 150 and 600'
        )
    if not part_number or not part_number.strip():
        raise ValueError('part_number is required')
    from comparison.bom_check_cache import cache_key, rules_fingerprint

    digest = file_digest(path)
    # The parser fingerprint makes fixed parsing rules re-read cached PDFs.
    cache = (
        Path(cache_dir)
        / f'{digest}-v8-{"auto" if ocr_mode == "cached" else ocr_mode}-{dpi}'
        f'-{rules_fingerprint("extraction")[:12]}'
        if cache_dir and recognize is None
        else None
    )
    if cache and area:

        cache = Path(cache_dir) / (
            'mounting-v1-'
            + cache_key(
                [
                    digest,
                    area,
                    rules_fingerprint('extraction'),
                    'auto' if ocr_mode == 'cached' else ocr_mode,
                    dpi,
                ]
            )
        )
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
    model = ocr_engine[0] if ocr_engine else None
    model_error = None
    tile_results = {}
    ocr_step = ''

    def report_ocr(message):
        if cancel_event is not None and cancel_event.is_set():
            raise PdfExtractionCancelled()
        if ocr_progress:
            ocr_progress(
                f'page {number}/{len(document)}, {ocr_step}: {message}'
            )
        if cancel_event is not None and cancel_event.is_set():
            raise PdfExtractionCancelled()

    def section_progress(message):
        nonlocal ocr_step
        ocr_step = message
        report_ocr('starting')

    def load_model():
        nonlocal model
        if model_error:
            raise RuntimeError(model_error)
        if model is None:
            from ocr.engine import create_ocr

            report_ocr('loading OCR model')
            model = create_ocr()
            if ocr_engine is not None:
                ocr_engine.append(model)
        report_ocr('recognizing text')
        return model

    raw_ocr = []

    def recognize_default(image):
        nonlocal model_error
        key = hashlib.sha256(
            str(image.shape).encode() + image.tobytes()
        ).hexdigest()
        items = tile_results.get(key)
        if items is not None:
            report_ocr('using saved OCR')
            return items
        if not raw_ocr:
            from ocr.cache import CachedOcr

            # Raw model output only; everything after the model reruns on read.
            raw_ocr.append(
                CachedOcr(
                    Path(cache_dir) / 'ocr-raw-v1' if cache_dir else None,
                    load_model,
                    on_hit=lambda: report_ocr('using saved OCR'),
                )
            )
        try:
            from ocr.engine import run_ocr, fix_vertical_dimensions

            items = fix_vertical_dimensions(
                raw_ocr[0],
                image,
                run_ocr(raw_ocr[0], image, min_confidence=0.0),
                progress=report_ocr,
            )
        except PdfExtractionCancelled:
            raise
        except Exception as exc:
            if ocr_engine is not None:
                ocr_engine.clear()
            if not model_error:
                model_error = f'OCR unavailable: {exc}'
                if exc.__cause__ is not None:
                    model_error += f' Details: {exc.__cause__}'
            raise RuntimeError(model_error) from exc
        tile_results[key] = items
        report_ocr('OCR step complete')
        return items

    candidates, page_records = [], []
    with reading_pdf(path) as document:
        open_warnings = pymupdf.TOOLS.mupdf_warnings()
        if document.needs_pass:
            raise ValueError(
                'PDF requires a password; provide an unlocked copy'
            )
        selected = select_pages(pages, len(document))
        if area:
            if area['page'] not in selected:
                raise ValueError(
                    'The mounting page is not in the selected PDF pages.'
                )
            selected = [area['page']]
        for number in selected:
            if cancel_event is not None and cancel_event.is_set():
                raise PdfExtractionCancelled()
            if progress:
                progress(number, len(document))
            if cancel_event is not None and cancel_event.is_set():
                raise PdfExtractionCancelled()
            page = document[number - 1]
            rotation = page.rotation
            # Crop and evidence coordinates share the original, unrotated page.
            page.set_rotation(0)
            if area:
                validate_area(area, (page.rect.width, page.rect.height))
            cache_file = cache / f'page-{number}.json' if cache else None
            if cache_file and cache_file.exists():
                try:
                    saved = json.loads(cache_file.read_text(encoding='utf-8'))
                    if ocr_mode in {'auto', 'always'} and page_needs_ocr(
                        saved['page']
                    ):
                        raise ValueError(
                            'Cached native evidence still requires OCR.'
                        )
                    if saved['page'].get('ocr_scope_skipped') and (
                        ocr_pages is None or number in ocr_pages
                    ):
                        raise ValueError('Page was read without OCR scope.')
                    if area and saved['page'].get('mounting_area') != area:
                        raise ValueError('Mounting cache scope changed.')
                    for index, item in enumerate(
                        i
                        for i in _cutout_pairs(saved['page'].get('text', []))
                        if 'cutout_label' in i
                    ):
                        parsed = parse_annotation(item['text'])
                        if not parsed or any(
                            c.get('feature') == 'cutout'
                            and c.get('value') == parsed['value']
                            and c.get('unit') == parsed['unit']
                            for c in saved['candidates']
                        ):
                            continue
                        candidate_id = f'p{number}-cutout-pair-{index}'
                        saved['candidates'].append(
                            dict(
                                parsed,
                                id=candidate_id,
                                feature='cutout',
                                verified=False,
                                status='REVIEW',
                                reason='Explicit cutout pair; confirm source and applicability',
                                review_reasons=[
                                    'Feature identity and part applicability need confirmation'
                                ],
                                feature_evidence=dict(
                                    item['cutout_label'],
                                    association='explicit CUTOUT dimension pair',
                                ),
                                transcription_confidence=item.get('confidence'),
                                source=dict(
                                    type='PDF',
                                    pdf_file=str(path),
                                    sha256=digest,
                                    page=number,
                                    bbox=item['bbox'],
                                    coordinate_system='unrotated_pdf_points',
                                    extraction=item['method'],
                                ),
                            )
                        )
                        saved['page']['candidate_ids'].append(candidate_id)
                    if saved['page'].get('text'):
                        unit, alternate = _page_units(saved['page']['text'])
                        if area and area['unit']:
                            unit, alternate = area['unit'], None
                        if (unit, alternate) != (
                            saved['page'].get('declared_unit'),
                            saved['page'].get('alternate_unit'),
                        ):
                            saved['page']['declared_unit'] = unit
                            saved['page']['alternate_unit'] = alternate
                            for candidate in saved['candidates']:
                                parsed = parse_annotation(
                                    candidate['display_value'], unit, alternate
                                )
                                if parsed:
                                    # Keep a size-pair/dimension-line clearance.
                                    parsed['bare_integer'] = parsed.get(
                                        'bare_integer'
                                    ) and candidate.get('bare_integer', True)
                                    if candidate.get('quantity_evidence'):
                                        parsed['quantity'] = candidate[
                                            'quantity'
                                        ]
                                        parsed['explicit_quantity'] = True
                                    candidate.update(parsed)
                                    candidate['review_reasons'] = [
                                        reason
                                        for reason in candidate[
                                            'review_reasons'
                                        ]
                                        if reason != 'Unit is not established'
                                        or not candidate.get('unit')
                                    ]
                                    if (
                                        not candidate.get('unit')
                                        and 'Unit is not established'
                                        not in candidate['review_reasons']
                                    ):
                                        candidate['review_reasons'].append(
                                            'Unit is not established'
                                        )
                                    candidate['reason'] = '; '.join(
                                        candidate['review_reasons']
                                    )
                    for candidate in saved['candidates']:
                        candidate['source']['pdf_file'] = str(path)
                    candidates.extend(saved['candidates'])
                    page_records.append(dict(saved['page'], cache_hit=True))
                    continue
                except (
                    OSError, ValueError, KeyError, TypeError, AttributeError,
                    RecursionError,
                ):
                    pass  # Incomplete cache entries are recomputed.
            issues = []
            if number == selected[0] and (
                open_warnings or document.is_repaired
            ):
                issues.append(
                    'PDF required repair or reported missing objects on open; inspect page evidence'
                )
                if open_warnings:
                    issues.append(f'MuPDF diagnostics: {open_warnings}')
            native = _native(page)
            scope = pymupdf.Rect(area['bbox']) if area else page.rect
            items = (
                [i for i in native if scope.contains(pymupdf.Rect(i['bbox']))]
                if area
                else native
            )
            if cancel_event is not None and cancel_event.is_set():
                raise PdfExtractionCancelled()
            images = page.get_image_info()
            image_area = sum(
                max(0, (pymupdf.Rect(i['bbox']) & scope).get_area())
                for i in images
            )
            native_chars = sum(len(i['text']) for i in items)
            native_candidates = sum(
                parse_annotation(i['text']) is not None for i in items
            )
            # Outlined vector lettering has no image object or searchable text.
            needs_ocr = (
                native_chars < 300
                or not native_candidates
                or image_area > scope.get_area() * 0.01
                or any('\ufffd' in i['text'] for i in items)
            )
            # A readable model/ordering page with product photos is not
            # scanned: OCR of a 361-page catalogue took 40+ minutes this way.
            ocr_scope_skipped = bool(
                needs_ocr
                and ocr_pages is not None
                and area is None
                and number not in ocr_pages
                and native_chars >= 300
                and not any('\ufffd' in i['text'] for i in items)
                and not any(
                    re.search(r'\b(?:DIMENSION|CUT[- ]?OUT|MOUNTING|DRILLING)', line, re.I)
                    # "Dimensions. . . . Pages 47-171" is a contents entry.
                    and not re.search(r'(?:\.\s?){3,}|\bPAGES?\s+\d|\bMOUNTING\s+PER\b', line, re.I)
                    for line in page.get_text().splitlines()
                )
            )
            if ocr_scope_skipped:
                needs_ocr = False
            ocr_attempted = ocr_mode == 'always' or (
                ocr_mode == 'auto' and needs_ocr
            )
            if ocr_attempted:
                try:
                    region = scope if area else None
                    if (
                        area is None
                        and ocr_mode != 'always'
                        and images
                        and native_chars >= 300
                        and native_candidates
                        and not any('\ufffd' in i['text'] for i in items)
                    ):
                        bounds = pymupdf.Rect(images[0]['bbox'])
                        for image in images[1:]:
                            bounds |= pymupdf.Rect(image['bbox'])
                        bounds &= page.rect
                        # Outlined lettering outside images needs the full page.
                        if not bounds.is_empty and all(
                            bounds.contains(d['rect'])
                            for d in page.get_drawings()
                        ):
                            region = bounds
                    printed = _printed_text(page, items)
                    for observation in _ocr_tiles(
                        page,
                        recognize or recognize_default,
                        dpi,
                        cancel_event=cancel_event,
                        **({'region': region} if region is not None else {}),
                        **(
                            {'progress': section_progress}
                            if ocr_progress
                            else {}
                        ),
                    ):
                        if (
                            area is None
                            or scope.contains(pymupdf.Rect(observation['bbox']))
                        ) and not _rereads_printed_text(observation, printed):
                            _merge_observation(items, observation)
                except PdfExtractionCancelled:
                    raise
                except Exception as exc:
                    issues.append(str(exc))
            elif needs_ocr:
                issues.append(
                    'Page contains image or unreadable text; OCR was disabled'
                )
            if not items:
                issues.append('No text recovered; inspect this page manually')
            page_warnings = pymupdf.TOOLS.mupdf_warnings()
            if page_warnings:
                issues.append(f'MuPDF page diagnostics: {page_warnings}')
            items.extend(_cutout_pairs(items))
            page_text = '\n'.join(i['text'] for i in items)
            unit, alternate_unit = _page_units(items)
            if area and area['unit']:
                unit, alternate_unit = area['unit'], None
            cutout_labels = _cutout_labels(items, unit, alternate_unit)
            parsed_items = [
                parse_annotation(item['text'], unit, alternate_unit)
                for item in items
            ]
            sizes = [
                p['value']
                for p in parsed_items
                if p and p.get('value') and p['category'] in {'linear', 'diameter', 'radius'}
            ]
            # Flag only, never applied: no value under 3 and some over 20 reads as mm.
            looks_metric = (
                unit is None and len(sizes) >= 3 and min(sizes) >= 3 and max(sizes) >= 20
            )
            on_lines = _on_dimension_lines(page, items, parsed_items)
            parsed_items = [
                dict(p, bare_integer=False)
                if p
                and p.get('bare_integer')
                and (items[i].get('size_pair') or i in on_lines)
                else p
                for i, p in enumerate(parsed_items)
            ]
            quantity_labels, consumed_counts = _quantity_labels(
                items, parsed_items
            )
            ids = []
            for index, item in enumerate(items):
                if cancel_event is not None and cancel_event.is_set():
                    raise PdfExtractionCancelled()
                if index in consumed_counts:
                    continue
                parsed = parsed_items[index]
                quantity_evidence = [
                    items[label] for label in quantity_labels.get(index, [])
                ]
                if quantity_evidence:
                    evidence = [item, *quantity_evidence]
                    item = dict(
                        item,
                        bbox=[
                            min(e['bbox'][0] for e in evidence),
                            min(e['bbox'][1] for e in evidence),
                            max(e['bbox'][2] for e in evidence),
                            max(e['bbox'][3] for e in evidence),
                        ],
                        method=next(
                            (
                                e['method']
                                for e in evidence
                                if e['method'].startswith('ocr')
                            ),
                            item['method'],
                        ),
                        confidence=min(
                            (
                                e['confidence']
                                for e in evidence
                                if e.get('confidence') is not None
                            ),
                            default=None,
                        ),
                    )
                if parsed is None:
                    # Retain compact dimension-like strings that cannot be parsed
                    # safely (limits, symbols, broken fractions); never guess a value.
                    text = item['text']
                    if (
                        len(text) > 70
                        or not re.search(r'\d', text)
                        or not re.search(
                            r'\d/\d|[\u00d8\u2300\u2205\u00b1]|\d+\.\d+\s*[-+]|\bM\s*\d|#\s*\d+\s*-|\d+\s*-\s*\d+\s*(?:UNC|UNF|NPT)|\b(?:HOLES?|TAPPED|THRU)\b',
                            text,
                            re.I,
                        )
                    ):
                        continue
                    is_thread = bool(
                        re.search(
                            r'\bM\s*\d|#\s*\d+\s*-|\b(?:UNC|UNF|NPT|TAP(?:PED)?)\b',
                            text,
                            re.I,
                        )
                    )
                    parsed = {
                        'category': 'thread' if is_thread else 'linear',
                        **({'thread': text} if is_thread else {}),
                        'value': None,
                        'unit': unit,
                        'quantity': 1,
                        'display_value': text,
                        'parse_incomplete': True,
                    }
                reasons = [
                    'Feature identity and part applicability need confirmation'
                ]
                if parsed.get('parse_incomplete'):
                    reasons.append(
                        'Complex or unreadable annotation; enter a reviewed value'
                    )
                if (
                    parsed.get('unit') is None
                    and parsed['category'] != 'thread'
                ):
                    reasons.append('Unit is not established')
                    if looks_metric:
                        reasons.append(
                            'Page values look metric (mm); confirm the drawing legend'
                        )
                if parsed.get('glyph_inferred'):
                    reasons.append(
                        'Leading 0/O read as the diameter symbol; confirm in the source'
                    )
                if parsed.get('bare_integer'):
                    reasons.append(
                        'Isolated integer may be a balloon, count, or page number'
                    )
                if parsed.get('alternate'):
                    reasons.append(
                        'Bracketed alternate value retained; confirm dual-unit meaning'
                    )
                if item.get('conflicting_text'):
                    reasons.append('Overlapping text readings disagree')
                if item['method'].startswith('ocr'):
                    reasons.append(
                        'OCR transcription needs visual confirmation'
                    )
                    if (
                        item.get('confidence') is None
                        or item['confidence'] < 0.95
                    ):
                        reasons.append('Low OCR confidence')
                candidate_id = f'p{number}-t{index}'
                candidate = dict(
                    parsed,
                    id=candidate_id,
                    feature='cutout' if index in cutout_labels else None,
                    verified=False,
                    status='REVIEW',
                    review_reasons=reasons,
                    reason='; '.join(reasons),
                    transcription_confidence=item['confidence'],
                    conflicting_text=item.get('conflicting_text', []),
                    source={
                        'type': 'PDF',
                        'pdf_file': str(path),
                        'sha256': digest,
                        'page': number,
                        'bbox': item['bbox'],
                        'coordinate_system': 'unrotated_pdf_points',
                        'extraction': item['method'],
                    },
                )
                if quantity_evidence:
                    candidate['quantity_evidence'] = quantity_evidence
                if index in cutout_labels:
                    label = cutout_labels[index]
                    candidate['feature_evidence'] = {
                        'text': label['text'],
                        'bbox': label['bbox'],
                        'extraction': label['method'],
                        'association': 'adjacent CUTOUT label',
                    }
                candidates.append(candidate)
                ids.append(candidate_id)
            page_records.append(
                {
                    **(
                        dict(
                            mounting_area=area,
                            excluded_native_text=[
                                i
                                for i in native
                                if not scope.contains(pymupdf.Rect(i['bbox']))
                            ],
                        )
                        if area
                        else {}
                    ),
                    'page': number,
                    'rotation': rotation,
                    'width': page.rect.width,
                    'height': page.rect.height,
                    'native_text_count': sum(
                        i['method'] == 'native_text' for i in items
                    ),
                    'ocr_attempted': ocr_attempted,
                    'needs_ocr': needs_ocr,
                    'ocr_scope_skipped': ocr_scope_skipped,
                    'has_raster_content': image_area > scope.get_area() * 0.01,
                    'declared_unit': unit,
                    'alternate_unit': alternate_unit,
                    'candidate_ids': ids,
                    'issues': issues,
                    'status': 'REVIEW',
                    'text': items,
                }
            )
            if cache_file and (
                not _ocr_issues(issues) or ocr_mode in {'cached', 'never'}
            ):
                from input.pdf_folder_index import write_snapshot

                write_snapshot(
                    cache_file,
                    {
                        'page': page_records[-1],
                        'candidates': [
                            c
                            for c in candidates
                            if c['source']['page'] == number
                        ],
                    },
                    None,
                )
        count = len(document)
    extraction_id = hashlib.sha256(
        json.dumps(
            {
                'part_number': part_number.strip(),
                'pages': selected,
                'candidates': candidates,
                **(dict(mounting_area=area) if area else {}),
            },
            sort_keys=True,
        ).encode('utf-8')
    ).hexdigest()
    return {
        'schema_version': 1,
        'purpose': 'part_measurements',
        'part_number': part_number.strip(),
        'extraction_id': extraction_id,
        'source': {'pdf_file': str(path), 'format': 'PDF', 'sha256': digest},
        **(dict(mounting_area=area) if area else {}),
        'page_count': count,
        'selected_pages': selected,
        'omitted_pages': sorted(set(range(1, count + 1)) - set(selected)),
        'pages': page_records,
        'measurements': [],
        'thread_callouts': [],
        'unresolved_dimensions': candidates,
        'coverage_confirmed': False,
        'status': 'REVIEW',
        'notes': [
            'Values are printed annotations, never measurements inferred from image scale.',
            'Pages may contain multiple products; confirm applicability before approving candidates.',
            *(
                [
                    'Only the selected mounting area was read. Other areas and pages are unchecked; area selection does not approve the model, values or placement.'
                ]
                if area
                else []
            ),
        ],
    }
