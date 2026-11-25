"""Mixed pages keep native evidence and OCR every image at its source position."""

from unittest.mock import Mock
import threading

import pymupdf
import pytest

from input.pdf_dimensions import _ocr_tiles, extract_pdf_dimensions


def mixed_pdf(path, *, sparse=False, outlined=False, rotation=0):
    with pymupdf.open() as document:
        page = document.new_page(width=500, height=700)
        text = 'ALL DIMENSIONS IN MM\n22.00 DIA.\n'
        if not sparse:
            text += 'Mounting instructions and technical specifications.\n' * 12
        page.insert_text((20, 30), text, fontsize=10)
        with pymupdf.open() as image_source:
            image = image_source.new_page(width=150, height=150)
            image.insert_text((10, 30), 'SCANNED MODEL', fontsize=12)
            image.insert_text((10, 55), 'CL-100R', fontsize=16)
            image.insert_text((10, 85), 'PANEL CUTOUT', fontsize=12)
            image.insert_text((10, 115), '44.00 mm', fontsize=16)
            page.insert_image(
                pymupdf.Rect(300, 450, 450, 600),
                pixmap=image.get_pixmap(matrix=pymupdf.Matrix(2, 2)),
            )
        if outlined:
            page.draw_rect(pymupdf.Rect(20, 350, 100, 400))
        page.set_rotation(rotation)
        document.save(path)
    return path


@pytest.mark.parametrize('rotation', [0, 90, 270])
def test_mixed_page_reduces_inference_and_preserves_all_native_dimensions(
    tmp_path, rotation
):
    path = mixed_pdf(tmp_path / 'mixed.pdf', rotation=rotation)
    full, cropped = Mock(return_value=[]), Mock(return_value=[])
    before = extract_pdf_dimensions(
        path, 'part', ocr_mode='always', recognize=full
    )
    after = extract_pdf_dimensions(
        path, 'part', ocr_mode='auto', recognize=cropped
    )
    assert full.call_count == 12 and cropped.call_count == 3
    assert (
        max(max(call.args[0].shape[:2]) for call in cropped.call_args_list)
        <= 626
    )
    assert before['unresolved_dimensions'] == after['unresolved_dimensions']
    assert after['unresolved_dimensions'] and not after['measurements']
    assert not after['coverage_confirmed']


@pytest.mark.parametrize('options', [dict(sparse=True), dict(outlined=True)])
def test_uncertain_native_or_outlined_content_keeps_full_page_scan(
    tmp_path, options
):
    path = mixed_pdf(tmp_path / 'uncertain.pdf', **options)
    read = Mock(return_value=[])
    extract_pdf_dimensions(path, 'part', ocr_mode='auto', recognize=read)
    assert read.call_count == 12


def test_cropped_rotations_keep_pdf_coordinates_and_cancellation(tmp_path):
    path = mixed_pdf(tmp_path / 'mixed.pdf')
    with pymupdf.open(path) as document:
        values = list(
            _ocr_tiles(
                document[0],
                lambda _: [
                    dict(
                        text='44.00 mm',
                        confidence=0.99,
                        bbox=dict(x0=10, y0=20, x1=40, y1=50),
                    )
                ],
                300,
                region=[300, 450, 450, 600],
            )
        )
    assert len(values) == 3
    assert {v['method'] for v in values} == {'ocr_0', 'ocr_90', 'ocr_270'}
    for value in values:
        x0, y0, x1, y1 = value['bbox']
        assert 300 <= x0 < x1 <= 450 and 450 <= y0 < y1 <= 600
    cancel = threading.Event()
    cancel.set()
    from input.pdf_dimensions import PdfExtractionCancelled

    with pymupdf.open(path) as document, pytest.raises(PdfExtractionCancelled):
        list(
            _ocr_tiles(
                document[0],
                Mock(),
                300,
                region=[300, 450, 450, 600],
                cancel_event=cancel,
            )
        )
