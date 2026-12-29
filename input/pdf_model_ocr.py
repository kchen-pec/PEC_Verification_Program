"""Cached OCR for PDF identity fields and scanned document contents."""

import json
import math
from pathlib import Path
import re

from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from pdf import check_pdf_diagnostics
from input.pdf_folder_index import write_snapshot
from ocr.cache import read_cached_items
from comparison.bom_check_cache import cache_key, rules_fingerprint
from input.pdf_open import reading_pdf


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise PdfExtractionCancelled('Model OCR canceled')


def readable(text):
    return (
        len(re.sub(r'[^A-Za-z0-9]', '', text)) >= 12
        and text.count('\ufffd') <= len(text) / 20
    )


def model_field_text(
    path,
    native_pages,
    digest,
    cache_directory,
    engine,
    *,
    cancel=None,
    progress=None,
    report=None,
    full_document=False,
):
    """Reuse complete field searches, including documents without OCR fields."""
    _cancelled(cancel)
    report = report if report is not None else {}
    # Full-page cached readings remain valid when native pages use smaller crops.
    key = cache_key(
        [
            digest,
            'model-document-v4',
            rules_fingerprint('extraction'),
            full_document,
            [bool(text.strip()) for text in native_pages],
        ]
    )
    result_path = Path(cache_directory) / 'documents' / f'{key}.json'
    cached = None
    try:
        saved = json.loads(result_path.read_text(encoding='utf-8'))
        fields = saved.get('fields') if isinstance(saved, dict) else None
        if (
            isinstance(saved, dict)
            and saved.get('source_digest') == digest
            and type(saved.get('regions')) is int
            and 0 <= saved['regions'] <= (len(native_pages) if full_document else 6)
            and isinstance(fields, list)
            and len(fields) <= saved['regions']
            and all(
                isinstance(field, dict)
                and isinstance(field.get('text'), str)
                and type(field.get('page')) is int
                and 1 <= field['page'] <= (len(native_pages) if full_document else 2)
                and isinstance(field.get('region'), list)
                and len(field['region']) == 4
                and all(
                    type(v) in (int, float) and math.isfinite(v)
                    for v in field['region']
                )
                and field['region'][2] > field['region'][0]
                and field['region'][3] > field['region'][1]
                for field in fields
            )
            and saved.get('sha256') == cache_key([fields, saved['regions']])
        ):
            cached = fields, saved['regions']
    except (OSError, TypeError, ValueError, RecursionError):
        pass
    if cached is not None:
        fields, regions = cached
        if file_digest(path) != digest:
            raise ValueError('PDF changed during model OCR; search again')
        _cancelled(cancel)
        report['ocr_document_cache_hits'] = (
            report.get('ocr_document_cache_hits', 0) + 1
        )
        report['ocr_cache_hits'] = report.get('ocr_cache_hits', 0) + regions
        return fields
    before = report.get('ocr_regions_read', 0) + report.get('ocr_cache_hits', 0)
    fields = _read_model_fields(
        path,
        native_pages,
        digest,
        cache_directory,
        engine,
        cancel=cancel,
        progress=progress,
        report=report,
        full_document=full_document,
    )
    regions = (
        report.get('ocr_regions_read', 0)
        + report.get('ocr_cache_hits', 0)
        - before
    )
    write_snapshot(
        result_path,
        dict(
            source_digest=digest,
            fields=fields,
            regions=regions,
            sha256=cache_key([fields, regions]),
        ),
        cancel,
    )
    return fields


def _read_model_fields(
    path,
    native_pages,
    digest,
    cache_directory,
    engine,
    *,
    cancel=None,
    progress=None,
    report=None,
    full_document=False,
):
    """Read title fields, or all image-bearing pages for content discovery."""
    import pymupdf
    import numpy as np

    from ocr.engine import create_ocr, run_ocr

    report = report if report is not None else {}
    found = []
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    pymupdf.TOOLS.mupdf_warnings()
    with reading_pdf(path) as document:
        if document.is_repaired:
            raise ValueError(
                'PDF required repair; needs review before model OCR'
            )
        check_pdf_diagnostics('open')
        page_count = len(document) if full_document else min(2, len(document))
        for number in range(page_count):
            _cancelled(cancel)
            page = document[number]
            rect = page.rect
            crops = [
                pymupdf.Rect(
                    rect.width * (0.65 if rect.width > rect.height else 0.45),
                    0 if rect.width > rect.height else rect.height * 0.72,
                    rect.width,
                    rect.height,
                ),
                pymupdf.Rect(0, 0, rect.width, rect.height * 0.35),
            ]
            title_crop = crops[0]
            model_crop = None
            for word in page.get_text('words'):
                if re.fullmatch(
                    r'MODEL|TYPE|CAT(?:ALOG)?\.?|PART', word[4], re.I
                ):
                    # Words are unrotated; crops use display space like the images below.
                    box = pymupdf.Rect(word[:4]) * page.rotation_matrix
                    crops.insert(
                        0,
                        pymupdf.Rect(
                            box.x0,
                            max(0, box.y0 - 10),
                            min(rect.width, box.x0 + rect.width * 0.6),
                            min(rect.height, box.y1 + 60),
                        ),
                    )
                    model_crop = crops[0]
                    break
            images = [
                pymupdf.Rect(info['bbox']) * page.rotation_matrix
                for info in page.get_image_info()
            ]
            if full_document:
                crops = [rect]
                if images and readable(native_pages[number]):
                    image_crop = pymupdf.Rect(images[0])
                    for image in images[1:]:
                        image_crop |= image
                    if model_crop is not None and model_crop.intersects(
                        image_crop
                    ):
                        image_crop |= model_crop
                    crops = [image_crop & rect]
            vector_scan = (
                not images
                and not native_pages[number].strip()
                and len(page.get_drawings()) > 40
            )
            check_pdf_diagnostics(f'page {number + 1}')
            for crop in crops:
                _cancelled(cancel)
                # A readable field caption can surround a scanned, missing model.
                if (
                    not full_document
                    and crop != model_crop
                    # get_text clips in unrotated space; crops are display space.
                    and readable(
                        page.get_text(clip=crop * page.derotation_matrix)
                    )
                ):
                    continue
                if not vector_scan and not any(
                    crop.intersects(box) for box in images
                ):
                    continue
                region_key = [
                    digest,
                    number,
                    list(crop),
                    200,
                    'model-fields-v5',
                    rules_fingerprint('extraction'),
                ]
                key = cache_key(region_key)
                target = Path(cache_directory) / (key + '.json')
                items = read_cached_items(target, digest)
                if items is None and full_document and crop != rect:
                    region_key[2] = list(rect)
                    previous = Path(cache_directory) / (
                        cache_key(region_key) + '.json'
                    )
                    items = read_cached_items(previous, digest)
                    if items is not None:
                        crop = rect
                if items is not None:
                    report['ocr_cache_hits'] = (
                        report.get('ocr_cache_hits', 0) + 1
                    )
                else:
                    if progress:
                        progress(
                            f'Reading scanned model field: {Path(path).name}, page {number + 1}/{page_count}'
                        )
                    pixels = page.get_pixmap(
                        matrix=pymupdf.Matrix(200 / 72, 200 / 72),
                        clip=crop,
                        alpha=False,
                        colorspace=pymupdf.csRGB,
                    )
                    check_pdf_diagnostics(f'page {number + 1}')
                    if not engine:
                        engine.append(create_ocr())
                    rgb = np.frombuffer(pixels.samples, dtype=np.uint8).reshape(
                        pixels.height, pixels.width, 3
                    )
                    bgr = rgb[:, :, ::-1].copy()
                    items = run_ocr(engine[0], bgr, min_confidence=0.8)
                    if full_document or (
                        rect.width > rect.height and crop == title_crop
                    ):

                        def strength(values):
                            return sum(
                                len(re.sub(r'\W', '', v['text']))
                                for v in values
                                if v.get('confidence') is not None
                                and 0.8 <= v['confidence'] <= 1
                            )

                        for rotation in (1, -1):
                            _cancelled(cancel)
                            rotated = run_ocr(
                                engine[0],
                                np.rot90(bgr, rotation).copy(),
                                min_confidence=0.8,
                            )
                            if strength(rotated) > strength(items):
                                items = [
                                    {
                                        k: v
                                        for k, v in item.items()
                                        if k != 'bbox'
                                    }
                                    for item in rotated
                                ]
                    _cancelled(cancel)
                    if file_digest(path) != digest:
                        raise ValueError(
                            'PDF changed during model OCR; search again'
                        )
                    write_snapshot(
                        target,
                        {'source_digest': digest, 'items': items},
                        cancel,
                    )
                    report['ocr_regions_read'] = (
                        report.get('ocr_regions_read', 0) + 1
                    )
                text = '\n'.join(
                    item['text']
                    for item in items
                    if item.get('confidence') is not None
                    and 0.8 <= item['confidence'] <= 1
                )
                if text.strip():
                    found.append(
                        {'page': number + 1, 'region': list(crop), 'text': text}
                    )
    _cancelled(cancel)
    if file_digest(path) != digest:
        raise ValueError('PDF changed during model OCR; search again')
    return found
