"""Nameplate tables can precede page titles and use native rotated PDF text."""

import pymupdf
import pytest

from comparison.part_discovery import parse_nameplates, read_nameplates


def item(text, x, y, width=35):
    return {'text': text, 'confidence': .99,
            'bbox': {'x0': x, 'y0': y, 'x1': x + width, 'y1': y + 10}}


def test_table_text_is_beside_label_and_above_general_nameplate_note():
    items = [item('DEVICE', 100, 10), item('NAMEPLATE TEXT', 200, 10, 100),
             item('NP1', 100, 40), item('I/O PROCESSOR', 180, 40, 120),
             item('NP2', 100, 60), item('OPERATION COUNTER', 180, 60, 120),
             item('NAMEPLATES', 500, 300), item('NP1', 600, 450)]
    plates = parse_nameplates(items, scale=1, page_number=7)
    assert [(p['tag'], p['text']) for p in plates] == [
        ('NP1', 'I/O PROCESSOR'), ('NP2', 'OPERATION COUNTER')]
    assert plates[0]['source']['bbox']['y0'] == 40
    assert plates[0]['source']['page'] == 7


@pytest.mark.parametrize('rotation', [0, 90, 270])
def test_native_nameplate_table_needs_no_ocr_and_keeps_physical_np_locations(tmp_path, rotation):
    path = tmp_path / 'outline.pdf'
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    # Keep the same displayed table orientation on rotated pages.
    page.insert_text((100, 50), 'DEVICE')
    page.insert_text((220, 50), 'NAMEPLATE TEXT')
    page.insert_text((100, 90), 'NP1')
    page.insert_text((200, 90), 'I/O PROCESSOR')
    page.insert_text((400, 300), 'NP1')
    page.set_rotation(rotation)
    if rotation:
        # Rotate the page contents back so the table stays readable in display space.
        page.remove_rotation()
        page.set_rotation(360 - rotation)
    doc.save(path)
    doc.close()
    def no_ocr(_):
        pytest.fail('Native nameplate table should not invoke OCR')
    result = read_nameplates(path, page_number=1, cache_dir=tmp_path / 'cache', recognize=no_ocr)
    assert result['plates'][0]['text'] == 'I/O PROCESSOR'
    assert len(result['nameplate_locations']) == 1
    assert result['nameplate_locations'][0]['source']['bbox']['y0'] > result['plates'][0]['source']['bbox']['y1']
