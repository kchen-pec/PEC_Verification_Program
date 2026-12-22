import json
import sqlite3

from comparison.detail_part import compare_detail_to_part
from input import pdf_search
from input.bom_lookup import _text_pattern, _type_pattern


def test_overlapping_part_numbers_do_not_hide_a_cached_pdf(tmp_path):
    pdf, database = str(tmp_path / 'a.pdf'), tmp_path / 'text.sqlite'
    cache = sqlite3.connect(database)
    cache.execute('CREATE TABLE pdf_text (path, size, modified, pages)')
    cache.execute(
        'INSERT INTO pdf_text VALUES (?, 1, 1, ?)',
        (pdf, json.dumps(['RELAY AB-1234 XRATED'])),
    )
    cache.commit()
    cache.close()
    items = [
        {'bom': {'part_number': part, 'manufacturer_info': '', 'description': ''},
         'candidates': []}
        for part in ('AB-1234', 'AB-1234X')
    ]
    assert pdf_search.cached_identifier_paths(items, [pdf], database) == [pdf]


def test_identifier_patterns_still_need_a_whole_identifier():
    pattern = _text_pattern('SEL-2411')
    for text in ('SEL-2411', 'SEL 2411', '(SEL2411)', 'A\\nSEL-2411.'):
        assert pattern.search(text), text
    for text in ('XSEL-2411', '9SEL2411', 'SEL-24115', 'SEL-2411A'):
        assert not pattern.search(text), text
    assert not _type_pattern('SEL-2411').search('SEL-2411-B')


def _diameter(value, name, quantity=1):
    return dict(category='diameter', value=value, unit='mm',
                quantity=quantity, id=name, verified=True)


def test_part_values_fill_each_panel_size_before_doubling_up():
    panel = {'details': {'A': {'measurements': [
        _diameter(10.0, 'a'), _diameter(10.2, 'b')]}}}
    # Both part holes fit both panel holes and are nearer 10.0.
    part = {'purpose': 'part_measurements', 'part_number': 'X',
            'measurements': [_diameter(10.09, 'c'), _diameter(10.09, 'd')]}
    report = compare_detail_to_part(
        panel, part, 'A', comparison_mode='displayed_values')
    assert report['status'] == 'PASS', report['missing_from_part']


def test_one_pdf_length_printed_twice_does_not_cover_two_panel_sizes():
    def length(value, name):
        return dict(_diameter(value, name), category='linear', feature='cutout')

    panel = {'details': {'A': {'measurements': [
        length(45.0, 'a'), length(45.2, 'b')]}}}
    part = {'purpose': 'part_measurements', 'part_number': 'X',
            'source': {'format': 'PDF'},
            'measurements': [length(45.1, 'c'), length(45.1, 'd')]}
    report = compare_detail_to_part(
        panel, part, 'A', comparison_mode='displayed_values')
    assert report['status'] != 'PASS'
