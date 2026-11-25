"""Searchable catalogue pages OCR their image area while keeping scan coverage."""

from unittest.mock import Mock, patch

import pymupdf
import pytest

from input.pdf_dimensions import file_digest
from input.pdf_model_ocr import model_field_text


def catalogue(path, native='ABB native catalogue and readable model information', boxes=None, rotation=0):
    with pymupdf.open() as image:
        page = image.new_page(width=80, height=40)
        page.insert_text((4, 20), 'CL-100R', fontsize=10)
        stream = page.get_pixmap().tobytes('png')
    with pymupdf.open() as document:
        page = document.new_page(width=500, height=700)
        if native:
            page.insert_text((20, 30), native)
        for box in boxes or [[100, 200, 180, 240]]:
            page.insert_image(pymupdf.Rect(box), stream=stream, keep_proportion=False)
        page.set_rotation(rotation)
        document.save(path)
    return path


@pytest.fixture
def recognize(monkeypatch):
    read = Mock(return_value=[dict(text='ABB CL-100R', confidence=.99)])
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr('ocr.engine.run_ocr', read)
    return read


def test_native_catalogue_uses_the_image_bounds_and_keeps_all_rotations(tmp_path, recognize):
    path = catalogue(tmp_path / 'catalogue.pdf')
    fields = model_field_text(path, ['ABB native catalogue information'], file_digest(path), tmp_path / 'cache', [], full_document=True)
    assert fields == [dict(page=1, region=[100., 200., 180., 240.], text='ABB CL-100R')]
    assert recognize.call_count == 3
    assert all(max(call.args[1].shape[:2]) < 300 for call in recognize.call_args_list)


def test_multiple_images_share_one_crop_including_the_space_between_them(tmp_path, recognize):
    path = catalogue(tmp_path / 'catalogue.pdf', boxes=[[100, 200, 180, 240], [300, 400, 380, 440]])
    fields = model_field_text(path, ['Readable native catalogue'], file_digest(path), tmp_path / 'cache', [], full_document=True)
    assert fields[0]['region'] == [100., 200., 380., 440.]
    assert recognize.call_count == 3


def test_native_model_caption_stays_with_a_nearby_scanned_value(tmp_path, recognize):
    path = catalogue(tmp_path / 'catalogue.pdf', native='MODEL manufacturer reference', boxes=[[100, 20, 180, 60]])
    fields = model_field_text(path, ['MODEL manufacturer reference'], file_digest(path), tmp_path / 'cache', [], full_document=True)
    x0, y0, x1, y1 = fields[0]['region']
    assert x0 == 20 and y0 < 20 and x1 >= 180 and y1 >= 60
    assert x1 - x0 < 500 and y1 - y0 < 700


@pytest.mark.parametrize('native', ['', 'MODEL', '\ufffd' * 30])
def test_unreadable_or_sparse_native_pages_keep_full_page_ocr(tmp_path, recognize, native):
    path = catalogue(tmp_path / 'scan.pdf', native=native)
    fields = model_field_text(path, [native], file_digest(path), tmp_path / 'cache', [], full_document=True)
    assert fields[0]['region'] == [0., 0., 500., 700.]
    assert recognize.call_count == 3


def test_full_page_scan_with_native_caption_still_reads_the_full_page(tmp_path, recognize):
    path = catalogue(tmp_path / 'scan.pdf', boxes=[[0, 0, 500, 700]])
    fields = model_field_text(path, ['Native manufacturer information'], file_digest(path), tmp_path / 'cache', [], full_document=True)
    assert fields[0]['region'] == [0., 0., 500., 700.]
    assert recognize.call_count == 3


def test_rotated_catalogue_crop_uses_rotated_pdf_coordinates(tmp_path, recognize):
    path = catalogue(tmp_path / 'catalogue.pdf', rotation=90)
    fields = model_field_text(path, ['Readable native catalogue'], file_digest(path), tmp_path / 'cache', [], full_document=True)
    assert fields[0]['region'] == [460., 100., 500., 180.]
    assert recognize.call_args_list[0].args[1].min() < 128


@pytest.mark.parametrize('native,scanned,expected', [
    ('ABB supplier catalogue and model information', 'ABB CL-100R', True),
    ('ABB CL-100R product information', 'ENGINEERING BILL OF MATERIAL', False),
])
def test_small_scanned_fields_are_still_screened_with_native_text(tmp_path, recognize, native, scanned, expected):
    from comparison.all_parts import find_all_parts, reference_choices
    from test_bom_pdf_inventory import make_bom

    bom, root = tmp_path / 'bom.pdf', tmp_path / 'library'
    root.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    catalogue(root / '918.pdf', native=native)
    recognize.return_value = [dict(text=scanned, confidence=.99)]
    result = find_all_parts(bom, [root], cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index', deep_scan=True)
    choices = reference_choices(result['records'][0])
    assert bool(choices) is expected
    if expected:
        assert choices[0]['reference_only'] and not choices[0]['comparison_eligible']


def test_partial_full_page_cache_is_reused_when_native_crops_are_available(tmp_path, recognize):
    path = catalogue(tmp_path / 'catalogue.pdf')
    digest, cache = file_digest(path), tmp_path / 'cache'
    original = model_field_text(path, [''], digest, cache, [], full_document=True)
    assert original[0]['region'] == [0., 0., 500., 700.]
    recognize.reset_mock()
    report = {}
    cropped = model_field_text(path, ['Readable native catalogue'], digest, cache, [], full_document=True, report=report)
    assert cropped == original
    recognize.assert_not_called()
    assert report['ocr_cache_hits'] == 1


def test_completed_cropped_search_is_cached_without_reopening_the_pdf(tmp_path, recognize):
    path = catalogue(tmp_path / 'catalogue.pdf')
    digest, cache = file_digest(path), tmp_path / 'cache'
    native = ['Readable native catalogue']
    original = model_field_text(path, native, digest, cache, [], full_document=True)
    recognize.reset_mock()
    with patch('pymupdf.open', side_effect=AssertionError('Completed OCR must be reused')):
        assert model_field_text(path, native, digest, cache, [], full_document=True) == original
    recognize.assert_not_called()


@pytest.mark.parametrize('rotation', [0, 90])
def test_rotation_does_not_change_which_regions_skip_ocr(tmp_path, recognize, rotation):
    # Readable native text covers every crop with the image, so OCR is skipped.
    path = catalogue(tmp_path / 'catalogue.pdf', rotation=rotation)
    model_field_text(path, ['ABB native catalogue and readable model information'],
                     file_digest(path), tmp_path / 'cache', [])
    assert recognize.call_count == 0
