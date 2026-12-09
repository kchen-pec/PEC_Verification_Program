"""OCR reports work inside a page and cancels between vertical-text retries."""

import threading
from unittest.mock import Mock, patch

import numpy as np
import pymupdf
import pytest

from input.pdf_dimensions import PdfExtractionCancelled, _ocr_tiles, extract_pdf_dimensions
from ocr.engine import fix_vertical_dimensions
from test_bom_pdf_inventory import make_pdf


def test_tile_progress_keeps_exact_observations(tmp_path):
    pdf = tmp_path / 'scan.pdf'
    make_pdf(pdf, ['scan'])
    events = []
    recognize = lambda image: [
        {
            'text': '1.25 inch',
            'confidence': 0.99,
            'bbox': dict(x0=10, y0=10, x1=50, y1=30),
        }
    ]
    with pymupdf.open(pdf) as doc:
        baseline = list(_ocr_tiles(doc[0], recognize, 150, tile_pixels=900))
        reported = list(
            _ocr_tiles(
                doc[0], recognize, 150, tile_pixels=900, progress=events.append
            )
        )
    assert baseline == reported
    assert len(events) == 18
    assert events[0] == 'OCR section 1/6, rotation 0'
    assert events[-1] == 'OCR section 6/6, rotation 270'


def test_vertical_progress_cancels_before_next_inference(tmp_path, monkeypatch):
    pdf = tmp_path / 'scan.pdf'
    make_pdf(pdf, ['scan'])
    cancel = threading.Event()
    events = []
    recognize = Mock(
        return_value=[
            {
                'text': '1.25 inch',
                'confidence': 0.9,
                'bbox': dict(x0=10, y0=10, x1=30, y1=150),
            }
        ]
    )
    monkeypatch.setattr('ocr.engine.create_ocr', Mock())
    monkeypatch.setattr('ocr.engine.run_ocr', recognize)

    def progress(message):
        events.append(message)
        if 'rotation retry 1/2' in message:
            cancel.set()

    with pytest.raises(PdfExtractionCancelled):
        extract_pdf_dimensions(
            pdf,
            'part',
            cache_dir=tmp_path / 'cache',
            cancel_event=cancel,
            ocr_progress=progress,
        )
    assert recognize.call_count == 1
    assert any('vertical text' in message for message in events)
    assert not list((tmp_path / 'cache').glob('*/page-*.json'))
    # Finished model calls may stay in ocr-raw-v1 (valid under any code); no page result is saved.


def test_vertical_progress_preserves_stronger_reading_and_original_box():
    item = {
        'text': 'bad',
        'confidence': 0.2,
        'bbox': dict(x0=10, y0=10, x1=30, y1=150),
    }
    responses = [
        [{'text': '1.25 inch', 'confidence': 0.95}],
        [{'text': '1.2 inch', 'confidence': 0.8}],
    ]
    events = []
    with patch('ocr.engine.run_ocr', side_effect=responses):
        baseline = fix_vertical_dimensions(
            Mock(), np.zeros((180, 100, 3), dtype=np.uint8), [item]
        )
    with patch('ocr.engine.run_ocr', side_effect=responses):
        reported = fix_vertical_dimensions(
            Mock(),
            np.zeros((180, 100, 3), dtype=np.uint8),
            [item],
            progress=events.append,
        )
    assert baseline == reported
    assert len(events) == 2 and 'rotation retry 2/2' in events[-1]
