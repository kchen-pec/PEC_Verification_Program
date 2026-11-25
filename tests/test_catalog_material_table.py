"""Siemens catalog tables retain cell boundaries and accessory ownership."""

import pytest

from comparison.material_bom import parse_material_rows, compare_rows


def table_fixture():
    cells = [[(col * 100, row * 60, (col + 1) * 100, (row + 1) * 60)
              for col in range(8)] for row in range(4)]
    items = []

    def add(text, col, row, line=0):
        items.append({'text': text, 'confidence': .99,
                      'bbox': {'x0': col * 100 + 5, 'x1': col * 100 + 95,
                               'y0': row * 60 + 5 + line * 15,
                               'y1': row * 60 + 15 + line * 15}})

    for col, header in enumerate(['INSTALLATION', 'LOCATION', 'TAG', 'QUANTITY',
                                  'SUB QUANTITY', 'CATALOG', 'MANUFACTURER', 'DESCRIPTION']):
        add(header, col, 0)
    add('A1', 2, 1)
    add('A2', 2, 1, 1)
    add('MRL125DLA-', 5, 1)
    add('MPLLAR', 5, 1, 1)
    add('C3 CONTROLS', 6, 1)
    add('LED LAMP', 7, 1)
    add('125VDC', 7, 1, 1)
    add('405 491', 5, 2)
    add('HENGSTLER', 6, 2)
    add('PANEL FRAME', 7, 2)
    add('X1', 2, 3)
    add('123', 5, 3)
    add('UNKNOWN COMPONENT', 7, 3)
    return items, cells


def test_catalog_cells_preserve_multiline_rows_and_untagged_accessories():
    items, cells = table_fixture()
    rows = parse_material_rows(items, tables=[cells], scale=1, page_number=3)
    assert len(rows) == 3
    assert rows[0]['device'] == 'A1; A2'
    assert rows[0]['manufacturer_info'] == 'C3 CONTROLS - MRL125DLA- MPLLAR'
    assert rows[0]['description'] == 'LED LAMP 125VDC'
    assert rows[0]['source']['page'] == 3
    assert rows[0]['source']['bbox'] == {'x0': 205, 'y0': 60, 'x1': 800, 'y1': 120}
    assert rows[1]['device'] == ''
    assert rows[1]['manufacturer_info'] == 'HENGSTLER - 405 491'
    assert rows[2]['confidence'] == 0
    assert compare_rows([rows[2]], [])[0]['status'] == 'REVIEW'


def test_catalog_header_must_be_present_in_same_table():
    items, cells = table_fixture()
    items = [i for i in items if i['text'] != 'CATALOG']
    with pytest.raises(ValueError, match='No readable'):
        parse_material_rows(items, tables=[cells], scale=1)


def test_header_and_tags_slightly_left_of_detected_grid_are_retained():
    items, cells = table_fixture()
    for item in items:
        if item['text'] in {'TAG', 'A1', 'A2'}:
            item['bbox']['x1'] = 225
            item['bbox']['y1'] = item['bbox']['y0'] + 20
    for row in cells:
        row[1] = (*row[1][:2], 235, row[1][3])
        row[2] = (235, *row[2][1:])
    rows = parse_material_rows(items, tables=[cells], scale=1)
    assert rows[0]['device'] == 'A1; A2'
    assert rows[0]['source']['bbox']['x0'] == 205


def test_reader_falls_back_to_native_grid_with_scaled_ocr(tmp_path):
    import pymupdf
    from comparison.material_bom import read_material_list

    items, _ = table_fixture()
    doc = pymupdf.open()
    page = doc.new_page(width=900, height=300)
    for x in range(0, 801, 100):
        page.draw_line((x, 0), (x, 240))
    for y in range(0, 241, 60):
        page.draw_line((0, y), (800, y))
    page.insert_text((5, 15), 'INSTALLATION', fontsize=5)
    source = tmp_path / 'catalog.pdf'
    doc.save(source)
    doc.close()
    for item in items:
        item['bbox'] = {key: value * 1.5 for key, value in item['bbox'].items()}
    report = read_material_list(source, cache_dir=tmp_path / 'cache',
                                recognize=lambda *_: items)
    assert len(report['rows']) == 3
    assert report['rows'][0]['device'] == 'A1; A2'
    assert report['rows'][1]['device'] == ''
