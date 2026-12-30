"""Small stacked tolerances and a lone "4X" stay with the size they belong to."""

import pymupdf
import pytest

from input.pdf_dimensions import (
    _join_stacked_tolerances,
    extract_pdf_dimensions,
)
from parsing.pdf_dimensions import parse_annotation

CUTOUT = (250, 112, 'CUTOUT', 10)


def read(tmp_path, *texts):
    path = tmp_path / 'part.pdf'
    with pymupdf.open() as document:
        page = document.new_page()
        for x, y, text, size in texts:
            page.insert_text((x, y), text, fontsize=size)
        document.save(path)
    return extract_pdf_dimensions(path, 'P', ocr_mode='never')[
        'unresolved_dimensions'
    ]


@pytest.mark.parametrize(
    'size, lines, expected',
    [
        ('2.992"', [(284, 95, '+.005', 6), (284, 102, '-.000', 6)], (0.005, 0)),
        ('2.992', [(281, 95, '+.005"', 6), (281, 102, '-.001"', 6)], (0.005, 0.001)),
        # As large as the size: the PDF stores the upper line with the size.
        ('2.992"', [(286, 94, '+.005', 10), (286, 106, '-.002', 10)], (0.005, 0.002)),
        ('0.88"', [(276, 95, '+0.016', 6), (280, 102, '0', 6)], (0.016, 0)),
        ('2.992"', [(295, 100, '\u00b1.003', 10)], (0.003, 0.003)),
    ],
)
def test_a_tolerance_beside_its_size_is_read(tmp_path, size, lines, expected):
    (found,) = read(tmp_path, (250, 100, size, 10), *lines, CUTOUT)
    assert (found['tolerance']['plus'], found['tolerance']['minus']) == expected
    assert found['feature'] == 'cutout'
    assert not found.get('parse_incomplete')


def test_each_row_keeps_its_own_tolerance(tmp_path):
    found = read(
        tmp_path,
        (250, 100, '2.992"', 10), (284, 95, '+.005', 6), (284, 102, '-.000', 6),
        (250, 114, '1.500"', 10), (284, 109, '+.010', 6), (284, 116, '-.001', 6),
    )
    assert [
        (f['value'], f['tolerance']['plus'], f['tolerance']['minus'])
        for f in found
    ] == [(2.992, 0.005, 0), (1.5, 0.01, 0.001)]


@pytest.mark.parametrize(
    'lines',
    [
        [(284, 102, '-.004', 6)],
        [(284, 95, '+.005', 6), (284, 102, '+.002', 6)],
        [(252, 110, '+.005', 6), (252, 117, '-.000', 6)],  # under the size
    ],
)
def test_an_unclear_tolerance_leaves_the_size_for_review(tmp_path, lines):
    found = read(tmp_path, (250, 100, '2.992"', 10), *lines)
    assert found[0]['value'] == 2.992 and found[0]['parse_incomplete']


def test_an_unclear_tolerance_under_a_whole_number_is_not_dropped(tmp_path):
    found = read(
        tmp_path, (250, 100, '92', 10), (250, 110, '+.5', 6), (250, 117, '-0', 6)
    )
    assert found[0]['value'] == 92 and found[0]['parse_incomplete']


def test_a_dimension_line_read_as_a_minus_is_not_a_tolerance(tmp_path):
    found = read(tmp_path, (250, 100, '34.4', 10), (280, 100, '-23.4', 10))
    assert found[0]['value'] == 34.4 and not found[0].get('parse_incomplete')


def test_a_tolerance_beside_a_size_pair_is_not_dropped(tmp_path):
    found = read(
        tmp_path,
        (250, 100, 'CUTOUT 92 x 45 mm', 10),
        (345, 95, '+.5', 6), (345, 102, '-0', 6),
    )
    assert [f['value'] for f in found] == [92, 45]
    assert all(f['parse_incomplete'] for f in found)


@pytest.mark.parametrize(
    'count', [(100, 88, '4X', 10), (70, 100, '4X', 10), (150, 100, '(4X)', 10)]
)
def test_a_lone_count_belongs_to_the_hole_beside_it(tmp_path, count):
    (found,) = read(tmp_path, count, (100, 100, '\u00d8.140"', 10))
    assert found['quantity'] == 4 and not found.get('parse_incomplete')


def test_a_count_between_two_holes_leaves_both_for_review(tmp_path):
    found = read(
        tmp_path, (100, 88, '\u00d8.5"', 10), (100, 100, '4X', 10),
        (100, 112, '\u00d8.140"', 10),
    )
    assert all(f['parse_incomplete'] for f in found if f['value'])


def test_half_of_a_size_pair_is_not_a_count(tmp_path):
    found = read(tmp_path, (100, 100, '92 x', 10), (145, 100, '45.5', 10))
    assert [(f['value'], f['quantity']) for f in found] == [(45.5, 1)]


# Text as a PDF can store it: odd dashes, brackets, touching boxes, any order.
@pytest.mark.parametrize(
    'size, lines, expected',
    [
        ('2.992"', ['+.005', '-.000'], (0.005, 0)),
        ('2.992"', ['+.005', '\u2212.002'], (0.005, 0.002)),
        ('2.992"', ['+.005', '\u2013.002'], (0.005, 0.002)),
        ('2.992"', ['-.002', '+.005'], (0.005, 0.002)),
        ('1-1/2"', ['+1/16', '-1/8'], (0.0625, 0.125)),
        ('76,2', ['+0,5', '-0,2'], (0.5, 0.2)),
        ('2.992" [76.0 mm]', ['+.005', '-.002'], (0.005, 0.002)),
        ('(.38      )', ['+.002', '-.000'], (0.002, 0)),
        ('2.992"', ['+.005'], None),  # its minus line was not found
    ],
)
def test_forms_of_a_printed_tolerance(size, lines, expected):
    items = [
        dict(text=text, bbox=box, method='native_text', direction=(1, 0))
        for text, box in [
            (size, [100, 90, 135, 104]),
            *zip(lines, ([133, 88, 145, 96], [133, 95, 145, 103])),
        ]
    ]
    found = _join_stacked_tolerances(items)[0]
    if expected is None:
        assert found['tolerance_unclear']
        return
    tolerance = parse_annotation(found['text'])['tolerance']
    assert (tolerance['plus'], tolerance['minus']) == expected


@pytest.mark.parametrize('minus', ['-.002', '\u00ad.002'])
def test_raised_and_lowered_text_is_not_glued_to_its_size(tmp_path, minus):
    # Lines this close are handed over by the PDF reader as one line.
    found = read(
        tmp_path,
        (250, 100, '49mm', 10), (276, 97, '+.005', 6), (276, 103, minus, 6),
    )
    assert [
        (f['value'], f['tolerance']['plus'], f['tolerance']['minus'])
        for f in found
    ] == [(49, 0.005, 0.002)]


def test_a_count_in_words_between_two_holes_leaves_both_for_review(tmp_path):
    found = read(
        tmp_path, (100, 88, '\u00d8.5"', 10), (100, 100, '2 HOLES', 10),
        (100, 112, '\u00d8.140"', 10),
    )
    holes = [f for f in found if f['value']]
    assert len(holes) == 2 and all(f['parse_incomplete'] for f in holes)


def test_a_count_of_another_label_is_not_given_to_a_length(tmp_path):
    found = read(tmp_path, (100, 100, '4 PLCS', 10), (150, 100, '50.50', 10))
    assert [(f['value'], f['quantity']) for f in found] == [(50.5, 1)]


# 15 points apart the PDF reader makes one line of them; 25 apart, two.
@pytest.mark.parametrize('left', [115, 130])
@pytest.mark.parametrize('mark', ['3 x', '3x', '3 X', '3 \u00d7', '3X', '(3X)'])
def test_only_a_clear_count_is_given_to_a_length(tmp_path, left, mark):
    found = read(tmp_path, (100, 100, mark, 10), (left, 100, '4.5"', 10))
    assert found[0]['value'] == 4.5
    if '3X' in mark:
        assert found[0]['quantity'] == 3 and not found[0].get('parse_incomplete')
    else:
        assert found[0]['parse_incomplete']


def test_a_plus_minus_is_a_tolerance_however_large(tmp_path):
    (found,) = read(tmp_path, (100, 100, '.06', 10), (116, 100, '\u00b1.03', 10))
    assert found['tolerance']['plus'] == 0.03


def test_a_tolerance_printed_inside_the_brackets_is_read(tmp_path):
    found = read(
        tmp_path, (100, 100, '(.38          )', 10),
        (120, 97, '+.002', 6), (120, 103, '-.000', 6),
    )
    assert [(f['value'], f['tolerance']['plus']) for f in found] == [(0.38, 0.002)]


@pytest.mark.parametrize('text', ['(3X) \u00d8.5', '(3X)\u00d8.5', '(3x) \u00d8.5', '(3) \u00d8.5'])
def test_a_count_in_brackets_before_a_hole_is_read(tmp_path, text):
    (found,) = read(tmp_path, (100, 100, text, 10))
    assert (found['value'], found['quantity']) == (0.5, 3)
    assert not found.get('parse_incomplete')
