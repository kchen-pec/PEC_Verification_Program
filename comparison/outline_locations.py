"""Locate printed part tags without inventing component boundaries or ownership."""

import json
from pathlib import Path
import re
import tempfile
from functools import lru_cache

from input.pdf_dimensions import file_digest
from ocr.cache import read_cached_items
from output.serialization import atomic_write
from input.pdf_open import reading_pdf


@lru_cache(maxsize=32)
def _reference_table_bounds(path, digest, page_number):
    """The content digest keeps cached table geometry tied to its source PDF."""
    import pymupdf

    with reading_pdf(path) as document:
        page = document[page_number - 1]
        return tuple(tuple(table.bbox) for table in getattr(page.find_tables(), "tables", None) or []
                     if table.row_count >= 3 and table.col_count >= 2
                     and pymupdf.Rect(table.bbox).get_area() < page.rect.get_area() * .6)


def part_tags(value):
    return sorted(set(re.findall(r'[A-Z0-9_]+(?:[-/][A-Z0-9_]+)*',
                                str(value).upper().replace('\u2013', '-').replace('\u2014', '-')))
                  - {'AND', 'N/A', 'NONE'})


def find_outline_locations(entry, *, recognize=None, cache_dir=None, cancelled=lambda: False):
    """Search layout pages, using cached OCR when text is drawn as CAD strokes."""
    import pymupdf

    path, digest = Path(entry['path']), entry['sha256']
    if file_digest(path) != digest:
        raise ValueError('Outline PDF changed; reload the drawing before locating parts.')
    tags = set(entry['search_tags'])
    matches = []
    cache = Path(cache_dir) if cache_dir else Path(tempfile.gettempdir()) / 'pec-outline-tags'
    model = None

    def collect(items, page_number, scale, space):
        found = []
        for item in items:
            text = item['text'].strip().upper().replace('\u2013', '-').replace('\u2014', '-').lstrip('-')
            # OCR items can lack a box or a score; skip them, not crash.
            confidence = item.get('confidence')
            if (
                text not in tags
                or not isinstance(item.get('bbox'), dict)
                or (confidence is not None and float(confidence) < .9)
            ):
                continue
            found.append({'path': str(path), 'sha256': digest, 'page': page_number,
                          'bbox': [item['bbox'][key] / scale for key in ('x0', 'y0', 'x1', 'y1')],
                          'coordinate_space': space,
                          'label': f'{text}: printed tag, page {page_number} (location requires review)'})
        return found

    def mark_reference_tables(page, found):
        if not found:
            return found
        tables = [pymupdf.Rect(bounds) for bounds in _reference_table_bounds(str(path), digest, found[0]['page'])]
        for match in found:
            rect = pymupdf.Rect(match['bbox'])
            center = pymupdf.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
            reference = any(center in table for table in tables)
            match['location_kind'] = 'reference_table' if reference else 'printed_tag'
            if reference:
                tag = match['label'].split(':', 1)[0]
                match['label'] = f'{tag}: reference table, page {match["page"]}; physical component location unresolved'
        return found

    with reading_pdf(path) as document:
        if document.needs_pass:
            raise ValueError('Outline PDF requires a password.')
        excluded = set(entry.get('exclude_pages', []))
        layouts = []
        for number, page in enumerate(document, 1):
            if cancelled():
                return []
            text = page.get_text()
            if number in excluded or re.search(r'BILL\s+OF\s+MATERIAL|\bBOM\d{2}\b', text, re.I):
                continue
            if re.search(r'\b(?:PL|LD|SL)\d{2}\b|FRONT VIEW|PANEL LAYOUT|GENERAL ARRANGEMENT|OUTLINE', text, re.I):
                layouts.append(number)
        if not layouts:
            number = entry.get('page', 1)
            if 1 <= number <= len(document) and number not in excluded:
                layouts = [number]
        for number in layouts:
            page = document[number - 1]
            items = [{'text': w[4], 'bbox': dict(zip(('x0', 'y0', 'x1', 'y1'), pymupdf.Rect(w[:4]) * page.rotation_matrix))}
                     for w in page.get_text('words')]
            matches.extend(mark_reference_tables(page, collect(items, number, 1, 'display')))
        if not matches:
            for number in layouts:
                if cancelled():
                    return []
                cache_file = cache / f'{digest}-tags-v1-page-{number}.json'
                items = read_cached_items(cache_file, digest)
                if items is None:
                    import cv2
                    import numpy as np
                    page = document[number - 1]
                    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
                    pixels = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, pixmap.n)
                    image = cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR)
                    if recognize is None:
                        from ocr.engine import create_ocr, run_ocr
                        if model is None:
                            model = create_ocr()
                        items = run_ocr(model, image, min_confidence=0)
                    else:
                        items = recognize(image)
                    try:
                        cache.mkdir(parents=True, exist_ok=True)
                        atomic_write(cache_file, lambda stream: json.dump({'source_digest': digest, 'items': items}, stream), mode='w', encoding='utf-8')
                    except OSError:
                        pass  # A failed cache write must not discard the OCR.
                matches = mark_reference_tables(document[number - 1], collect(items, number, 1.5, 'display'))
                if matches:
                    break
    if file_digest(path) != digest:
        raise ValueError('Outline changed while locating this part; reload it.')
    return sorted(matches, key=lambda match: match['location_kind'] == 'reference_table')
