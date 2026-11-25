"""Vertical text retries retain source coordinates and the stronger reading."""

from unittest.mock import Mock, patch

import numpy as np
import pytest

from ocr.engine import reocr_vertical_item, run_ocr


def test_both_rotations_choose_stronger_reading_and_preserve_source():
    item = {'text': 'bad', 'confidence': 0.4, 'bbox': {'x0': 5, 'y0': 5, 'x1': 15, 'y1': 80}}
    with patch('ocr.engine.run_ocr', side_effect=[[{'text': 'wrong', 'confidence': 0.6}], [{'text': '01D1', 'confidence': 0.95}]]) as recognize:
        corrected = reocr_vertical_item(Mock(), np.zeros((100, 100, 3), dtype=np.uint8), item)
    assert recognize.call_count == 2
    assert corrected['text'] == '01D1'
    assert corrected['bbox'] == item['bbox']
    assert corrected['original_text'] == 'bad'
    assert item['text'] == 'bad'


@pytest.mark.parametrize('confidence', [0.6, 0.9, None])
def test_weaker_or_unknown_confidence_cannot_replace_reading(confidence):
    item = {'text': '1.25', 'confidence': 0.9, 'bbox': {'x0': 5, 'y0': 5, 'x1': 15, 'y1': 80}}
    with patch('ocr.engine.run_ocr', return_value=[{'text': '7.25', 'confidence': confidence}]):
        assert reocr_vertical_item(Mock(), np.zeros((100, 100, 3), dtype=np.uint8), item) == item


@pytest.mark.parametrize('start,end', [(200, 280), (-200, -100)])
def test_outside_image_crop_does_not_call_ocr(start, end):
    item = {'text': '1.25', 'bbox': {'x0': start, 'y0': start, 'x1': end, 'y1': end}}
    with patch('ocr.engine.run_ocr') as recognize:
        assert reocr_vertical_item(Mock(), np.zeros((100, 100, 3), dtype=np.uint8), item) == item
    recognize.assert_not_called()


def test_nonfinite_and_out_of_range_ocr_scores_are_rejected():
    model = Mock()
    model.predict.return_value = [{'rec_texts': ['nan', 'inf', 'negative', 'high', 'good'], 'rec_scores': [float('nan'), float('inf'), -1, 2, 0.9]}]
    assert run_ocr(model, np.zeros((10, 10, 3), dtype=np.uint8)) == [{'text': 'good', 'confidence': 0.9}]
