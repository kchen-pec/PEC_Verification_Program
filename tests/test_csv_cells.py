"""Exported tags must open in Excel as text and import back unchanged."""

import csv

from comparison.csv_cells import excel_text
from comparison.drawing_catalogue import (
    FIELDS,
    export_drawing_list,
    read_drawing_list,
)


def test_drawing_list_round_trip_keeps_formula_like_text(tmp_path):
    item = {
        'bom': {'part_number': '-Q02', 'manufacturer_info': ''},
        'candidates': [],
        'pdf_reviews': [{'drawing_number': '=K1', 'review_note': '@note'}],
    }
    project = {'bom': {'path': 'bom.pdf', 'sha256': 'x'}, 'items': [item]}
    path = tmp_path / 'list.csv'
    export_drawing_list(path, project, None)
    with path.open(newline='', encoding='utf-8-sig') as stream:
        cells = next(csv.DictReader(stream))
    assert cells['part_number'] == "'-Q02" and cells['drawing_number'] == "'=K1"
    link = read_drawing_list(path, 'project')[0]
    assert link['part_number'] == '-Q02'
    assert link['drawing_number'] == '=K1'
    assert link['review_note'] == '@note'


def test_ordinary_values_are_untouched():
    assert [excel_text(v) for v in ('73-253', '', 4, None)] == ['73-253', '', 4, None]
