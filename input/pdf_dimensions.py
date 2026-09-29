"""Multipage native/OCR evidence with bounded raster memory and PDF-point provenance."""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from parsing.pdf_dimensions import declared_units, alternate_units, parse_annotation


class PdfExtractionCancelled(Exception):
    """Raised when an extraction cancellation is requested."""


def file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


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
                pages.extend(range(int(pair[0]), int(pair[1]) + 1))
            else:
                raise ValueError('Pages must be all or ranges such as 1-3,8,12')
    else:
        pages = list(value)
    if not pages or any(
        type(p) is not int or p < 1 or p > count for p in pages
    ):
        raise ValueError(f'PDF pages must be between 1 and {count}')
    return sorted(set(pages))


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
                    },
                )
    return items


def _overlap(a, b):
    area = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(
        0, min(a[3], b[3]) - max(a[1], b[1])
    )
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return area / small if small > 0 else 0


def _merge_observation(items, new):
    for old in items:
        if _overlap(old['bbox'], new['bbox']) < 0.65:
            continue
        if ''.join(old['text'].split()) == ''.join(new['text'].split()):
            old.setdefault('supporting_methods', []).append(new['method'])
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
):
    import numpy as np
    import pymupdf

    def check_cancelled():
        if cancel_event is not None and cancel_event.is_set():
            raise PdfExtractionCancelled()

    scale = dpi / 72
    edge, overlap = tile_pixels / scale, 96 / scale
    step = edge - overlap
    rect = page.rect
    for y in range(max(1, math.ceil(max(0, rect.height - overlap) / step))):
        for x in range(max(1, math.ceil(max(0, rect.width - overlap) / step))):
            check_cancelled()
            clip = pymupdf.Rect(
                x * step,
                y * step,
                min(rect.width, x * step + edge),
                min(rect.height, y * step + edge),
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
):
    import pymupdf
    # MuPDF may recover a damaged page while printing repeated low-level
    # messages. Keep the diagnostic in the page record for review instead.
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    pymupdf.TOOLS.mupdf_warnings()
    path = Path(path).resolve()
    if (
        ocr_mode not in {'auto', 'always', 'never'}
        or type(dpi) is not int
        or not 150 <= dpi <= 600
    ):
        raise ValueError(
            'OCR mode must be auto/always/never and DPI between 150 and 600'
        )
    if not part_number or not part_number.strip():
        raise ValueError('part_number is required')
    digest = file_digest(path)
    cache = (
        Path(cache_dir) / f'{digest}-v4-{ocr_mode}-{dpi}'
        if cache_dir and recognize is None
        else None
    )
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
    model = None
    model_error = None

    def recognize_default(image):
        nonlocal model, model_error
        if model_error:
            raise RuntimeError(model_error)
        try:
            from ocr.engine import create_ocr, run_ocr

            if model is None:
                model = create_ocr()
            return run_ocr(model, image, min_confidence=0.0)
        except Exception as exc:
            model_error = f'OCR unavailable: {exc}'
            if exc.__cause__ is not None:
                model_error += f' Details: {exc.__cause__}'
            raise RuntimeError(model_error) from exc

    candidates, page_records = [], []
    with pymupdf.open(path) as document:
        open_warnings = pymupdf.TOOLS.mupdf_warnings()
        if document.needs_pass:
            raise ValueError(
                'PDF requires a password; provide an unlocked copy'
            )
        selected = select_pages(pages, len(document))
        for number in selected:
            if cancel_event is not None and cancel_event.is_set():
                raise PdfExtractionCancelled()
            if progress:
                progress(number, len(document))
            if cancel_event is not None and cancel_event.is_set():
                raise PdfExtractionCancelled()
            cache_file = cache / f'page-{number}.json' if cache else None
            if cache_file and cache_file.exists():
                try:
                    saved = json.loads(cache_file.read_text(encoding='utf-8'))
                    for candidate in saved['candidates']:
                        candidate['source']['pdf_file'] = str(path)
                    candidates.extend(saved['candidates'])
                    page_records.append(dict(saved['page'], cache_hit=True))
                    continue
                except (ValueError, KeyError, TypeError):
                    pass  # Incomplete cache entries are recomputed.
            page = document[number - 1]
            rotation = page.rotation
            # Use unrotated PDF points for native text, OCR, and evidence crops.
            page.set_rotation(0)
            issues = []
            if number == selected[0] and (
                open_warnings or document.is_repaired
            ):
                issues.append(
                    'PDF required repair or reported missing objects on open; inspect page evidence'
                )
                if open_warnings:
                    issues.append(f'MuPDF diagnostics: {open_warnings}')
            items = _native(page)
            if cancel_event is not None and cancel_event.is_set():
                raise PdfExtractionCancelled()
            images = page.get_image_info()
            image_area = sum(
                max(0, i['bbox'][2] - i['bbox'][0])
                * max(0, i['bbox'][3] - i['bbox'][1])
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
                or image_area > page.rect.get_area() * 0.01
                or any('\ufffd' in i['text'] for i in items)
            )
            ocr_attempted = ocr_mode == 'always' or (
                ocr_mode == 'auto' and needs_ocr
            )
            if ocr_attempted:
                try:
                    for observation in _ocr_tiles(
                        page,
                        recognize or recognize_default,
                        dpi,
                        cancel_event=cancel_event,
                    ):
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
            page_text = '\n'.join(i['text'] for i in items)
            unit = declared_units(page_text)
            alternate_unit = alternate_units(page_text)
            ids = []
            for index, item in enumerate(items):
                if cancel_event is not None and cancel_event.is_set():
                    raise PdfExtractionCancelled()
                parsed = parse_annotation(item['text'], unit, alternate_unit)
                if parsed is None:
                    # Retain compact dimension-like strings that cannot be parsed
                    # safely (limits, symbols, broken fractions); never guess a value.
                    text = item['text']
                    if (
                        len(text) > 70
                        or not re.search(r'\d', text)
                        or not re.search(
                            r'\d/\d|[\u00d8\u2300\u2205\u00b1]|\d+\.\d+\s*[-+]',
                            text,
                        )
                    ):
                        continue
                    parsed = {
                        'category': 'linear',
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
                    feature=None,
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
                candidates.append(candidate)
                ids.append(candidate_id)
            page_records.append(
                {
                    'page': number,
                    'rotation': rotation,
                    'width': page.rect.width,
                    'height': page.rect.height,
                    'native_text_count': sum(
                        i['method'] == 'native_text' for i in items
                    ),
                    'ocr_attempted': ocr_attempted,
                    'declared_unit': unit,
                    'alternate_unit': alternate_unit,
                    'candidate_ids': ids,
                    'issues': issues,
                    'status': 'REVIEW',
                    'text': items,
                }
            )
            if cache_file and not issues:
                temporary = cache_file.with_suffix('.tmp')
                temporary.write_text(
                    json.dumps(
                        {
                            'page': page_records[-1],
                            'candidates': [
                                c
                                for c in candidates
                                if c['source']['page'] == number
                            ],
                        }
                    ),
                    encoding='utf-8',
                )
                temporary.replace(cache_file)
        count = len(document)
    extraction_id = hashlib.sha256(
        json.dumps(
            {
                'part_number': part_number.strip(),
                'pages': selected,
                'candidates': candidates,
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
        'page_count': count,
        'selected_pages': selected,
        'pages': page_records,
        'measurements': [],
        'thread_callouts': [],
        'unresolved_dimensions': candidates,
        'coverage_confirmed': False,
        'status': 'REVIEW',
        'notes': [
            'Values are printed annotations, never measurements inferred from image scale.',
            'Pages may contain multiple products; confirm applicability before approving candidates.',
        ],
    }
