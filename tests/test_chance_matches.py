"""A number that only happens to fit never replaces the size a part labels as its cutout."""

import pymupdf
import pytest

from comparison.detail_part import clean_match, compare_all_details
from comparison.report_verification import compare_record, report_result_status
from input.pdf_dimensions import extract_pdf_dimensions


def panel_item(category, value, quantity=1, feature=None):
    return dict(category=category, value=value, unit='inch', quantity=quantity,
                display_value=f'{value}"', feature=feature, verified=True,
                source={'type': 'DXF', 'handle': f'{category}{value}'})


RECT = [panel_item('linear', 1.01, feature='cutout'),
        panel_item('linear', 1.46, feature='cutout'),
        panel_item('diameter', 0.138, 2)]
ROUND = [panel_item('diameter', 0.88)]
ROUND_LABELLED = [panel_item('diameter', 0.88, feature='cutout')]
HOLES = [panel_item('diameter', 0.17, 4)]


def read(path, lines):
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=600)
        for index, line in enumerate(lines):
            page.insert_text((60, 60 + 40 * index), line, fontsize=10)
        pdf.save(path)
    return extract_pdf_dimensions(path, 'P', ocr_mode='never')


def check(tmp_path, items, lines):
    record = {'part': read(tmp_path / 'part.pdf', lines),
              'report_row': {'part_number': 'P', 'detail': 'A'}}
    comparison = compare_record(
        {'details': {'A': {'measurements': items}}}, record,
        comparison_mode='displayed_values', comparison_scope='all')
    return (report_result_status(dict(record, comparison=comparison), 'A'),
            comparison['results']['A'])


SPELLINGS = ['CUTOUT', 'CUT-OUT', 'PANEL CUT OUT']


@pytest.mark.parametrize('label', SPELLINGS)
@pytest.mark.parametrize('items, lines', [
    (RECT, ['{} 1.31" x 1.46"', '2X Ø.138"', '1.01"']),
    (RECT, ['{} Ø1.20"', '2X Ø.138"', '1.01"', '1.46"']),
    (ROUND, ['{} Ø1.20"', 'Ø.88"']),
    (ROUND_LABELLED, ['{} Ø1.20"', 'Ø.88"']),
])
def test_wrong_labelled_cutout_is_not_rescued(tmp_path, items, lines, label):
    status, result = check(tmp_path, items, [t.format(label) for t in lines])
    assert not status.startswith('VALUES MATCH')
    assert not result['requirements_satisfied']
    assert any('is not labelled as the cutout' in r for r in result['review_reasons'])


@pytest.mark.parametrize('label', SPELLINGS)
@pytest.mark.parametrize('items, lines', [
    (RECT, ['{} 1.01" x 1.46"', '2X Ø.138"', '3.2"']),
    (ROUND, ['{} Ø.88"', 'Ø1.20"']),
    (ROUND_LABELLED, ['Ø.88" {}', 'Ø1.20"']),
])
def test_right_labelled_cutout_still_matches(tmp_path, items, lines, label):
    status, _ = check(tmp_path, items, [t.format(label) for t in lines])
    assert status.startswith('VALUES MATCH')


@pytest.mark.parametrize('items, lines', [
    # The detail shows only the mounting holes, not the opening.
    (HOLES, ['CUTOUT Ø1.20"', '4X Ø.17"']),
    # No label to disagree with: shown, but never a clean match.
    (RECT, ['1.01"', '1.46"', '2X Ø.138"']),
])
def test_unlabelled_sizes_still_go_to_review(tmp_path, items, lines):
    status, result = check(tmp_path, items, lines)
    assert status == 'VALUES MATCH / REVIEW'
    assert not clean_match(result)


def part_size(value, category='linear', **extra):
    return dict(dict(category=category, value=value, unit='inch', quantity=1,
                     display_value=f'{value}"', feature=None, verified=False,
                     source={'type': 'PDF'}), **extra)


def compare(found, mode='displayed_values'):
    return compare_all_details(
        {'details': {'A': {'measurements': RECT[:2]}}},
        {'purpose': 'part_measurements', 'part_number': 'P', 'measurements': found},
        comparison_mode=mode, comparison_scope='cutout_diameter',
    )['results']['A']


def test_a_person_can_approve_the_unlabelled_size():
    label = [part_size(1.31, feature='cutout'), part_size(1.46, feature='cutout')]
    assert not compare([*label, part_size(1.01)])['requirements_satisfied']
    assert clean_match(compare([*label, part_size(1.01, verified=True)]))


def test_partly_labelled_part_is_unchanged():
    result = compare([part_size(1.01, feature='cutout'), part_size(1.46)])
    assert result['requirements_satisfied'] and not clean_match(result)


def test_label_with_an_unreadable_tolerance_is_not_called_wrong():
    label = part_size(1.31, feature='cutout', tolerance={'unresolved': True})
    assert compare([label, part_size(1.01), part_size(1.46)])['requirements_satisfied']


def test_saved_reading_does_not_add_the_label_twice(tmp_path):
    lines = ['ALL DIMENSIONS IN INCHES', 'CUTOUT Ø1.20']
    first = read(tmp_path / 'part.pdf', lines)
    path, cache = tmp_path / 'part.pdf', tmp_path / 'cache'
    for _ in range(2):
        again = extract_pdf_dimensions(path, 'P', ocr_mode='never', cache_dir=cache)
        assert len(again['unresolved_dimensions']) == len(first['unresolved_dimensions'])


def test_the_review_tab_says_why(tmp_path):
    from desktop_app import UNMATCHED_SIZES

    _, result = check(tmp_path, ROUND, ['CUTOUT Ø1.20"', 'Ø.88"'])
    assert any(r.startswith(UNMATCHED_SIZES) for r in result['review_reasons'])


@pytest.mark.parametrize('label', [*SPELLINGS, 'PANEL CUTOUT'])
@pytest.mark.parametrize('labelled, other, matches', [
    ('Ø1.20"', 'Ø.88"', False), ('Ø.88"', 'Ø1.20"', True)])
def test_label_on_the_line_under_its_size(tmp_path, label, labelled, other, matches):
    path = tmp_path / 'part.pdf'
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x, y, text in ((60, 100, labelled), (60, 112, label), (300, 300, other)):
            page.insert_text((x, y), text, fontsize=10)
        pdf.save(path)
    record = {'part': extract_pdf_dimensions(path, 'P', ocr_mode='never'),
              'report_row': {'part_number': 'P', 'detail': 'A'}}
    comparison = compare_record(
        {'details': {'A': {'measurements': ROUND}}}, record,
        comparison_mode='displayed_values', comparison_scope='all')
    assert clean_match(comparison['results']['A']) is matches
    assert comparison['results']['A']['requirements_satisfied'] is matches


@pytest.mark.parametrize('extra', [
    [(118, 95, '+.005', 6), (118, 102, '-.000', 6)],  # allows .872 to .877
    [(118, 100, '+.005/-.000', 10)],
])
def test_one_line_label_keeps_its_separate_tolerance(tmp_path, extra):
    path = tmp_path / 'part.pdf'
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x, y, text, size in [(40, 100, 'CUTOUT Ø.872"', 10), *extra]:
            page.insert_text((x, y), text, fontsize=size)
        pdf.save(path)
    record = {'part': extract_pdf_dimensions(path, 'P', ocr_mode='never'),
              'report_row': {'part_number': 'P', 'detail': 'A'}}
    comparison = compare_record(
        {'details': {'A': {'measurements': ROUND}}}, record,
        comparison_mode='displayed_values', comparison_scope='all')
    assert not comparison['results']['A']['requirements_satisfied']


def place(path, texts):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x, y, text, size in texts:
            page.insert_text((x, y), text, fontsize=size)
        pdf.save(path)
    return extract_pdf_dimensions(path, 'P', ocr_mode='never')


def labelled(part):
    return sorted(m['value'] for m in part['unresolved_dimensions']
                  if m.get('feature') == 'cutout')


@pytest.mark.parametrize('texts, expected', [
    # Above, beside and before its size; a printed pair under or over it.
    ([(60, 88, 'CUTOUT', 10), (60, 100, 'Ø1.20"', 10)], [1.2]),
    ([(60, 100, 'Ø1.20"', 10), (97, 100, 'CUT-OUT', 10)], [1.2]),
    ([(60, 100, 'CUTOUT', 10), (108, 100, 'Ø1.20"', 10)], [1.2]),
    ([(60, 100, '1.31" x 1.46"', 10), (60, 112, 'CUTOUT', 10)], [1.31, 1.46]),
    ([(60, 88, 'CUTOUT', 10), (60, 100, '1.31" x 1.46"', 10)], [1.31, 1.46]),
    # The nearest size wins over one clearly further away.
    ([(60, 84, '0.58"', 10), (60, 100, '2.17"', 10), (60, 111, 'CUTOUT', 10)], [2.17]),
    # An evenly spaced column may be labelled as a whole: name neither.
    ([(60, 88, '1.01"', 10), (60, 100, '1.46"', 10), (60, 112, 'CUTOUT', 10)], []),
    ([(60, 88, 'CUTOUT', 10), (60, 100, '1.01"', 10), (60, 112, '1.46"', 10)], []),
    # Headings: bigger, or further away.
    ([(60, 80, 'PANEL CUTOUT', 18), (60, 100, 'Ø1.20"', 10)], []),
    ([(60, 60, 'PANEL CUTOUT', 10), (60, 100, 'Ø1.20"', 10)], []),
])
def test_label_beside_or_above_its_size(tmp_path, texts, expected):
    assert labelled(place(tmp_path / 'part.pdf', texts)) == expected


@pytest.mark.parametrize('decision, conflict, met', [
    ({}, [], False), ({'action': 'reject'}, [], True), ({}, ['1.70"'], True)])
def test_scanned_cutout_label_stops_a_chance_match(tmp_path, decision, conflict, met):
    part = read(tmp_path / 'part.pdf', ['CUTOUT Ø1.20"', 'Ø.88"'])
    for item in part['unresolved_dimensions']:
        if item.get('feature') == 'cutout':
            item['source']['extraction'] = 'ocr_0'
            item['conflicting_text'] = conflict
            part['review_decisions'] = {item['id']: decision}
    record = {'part': part, 'report_row': {'part_number': 'P', 'detail': 'A'}}
    result = compare_record(
        {'details': {'A': {'measurements': ROUND}}}, record,
        comparison_mode='displayed_values', comparison_scope='all',
    )['results']['A']
    assert result['requirements_satisfied'] is met
    assert not clean_match(result)


@pytest.mark.parametrize('spelling', ['CUT OUT', 'CUT-OUT', 'PANEL CUTOUT'])
def test_panel_dxf_reads_every_spelling(tmp_path, spelling):
    from pathlib import Path

    from grouping.details import extract_detail_measurements
    from input.dxf import extract_dxf

    fixture = Path(__file__).parent / 'fixtures/real_drawings/swing-panel.dxf'
    other = tmp_path / 'panel.dxf'
    other.write_bytes(fixture.read_bytes().replace(b'CUTOUT', spelling.encode()))

    def cutouts(path):
        details = extract_detail_measurements(extract_dxf(str(path)))['details']
        return {name: sorted(m['value'] for m in detail['measurements']
                             if m.get('feature') == 'cutout')
                for name, detail in details.items()}

    assert cutouts(other) == cutouts(fixture)
    assert sum(map(len, cutouts(other).values())) == 10


@pytest.mark.parametrize('texts', [
    # The label belongs to a number that cannot be used, so it must not move
    # on to the next one.
    [(60, 88, '120', 10), (60, 100, 'CUTOUT', 10), (60, 112, 'Ø.88"', 10)],
    [(60, 88, '1.21/1.19', 10), (60, 100, 'CUTOUT', 10), (60, 112, 'Ø.88"', 10)],
    [(60, 88, '1 3/', 10), (60, 100, 'CUTOUT', 10), (60, 112, 'Ø.88"', 10)],
    [(60, 76, 'Ø.88"', 10), (60, 88, '120', 10), (60, 100, 'CUTOUT', 10)],
])
def test_label_never_skips_an_unusable_number(tmp_path, texts):
    part = place(tmp_path / 'part.pdf', texts)
    assert .88 not in labelled(part)
    result = compare_record(
        {'details': {'A': {'measurements': ROUND}}},
        {'part': part, 'report_row': {'part_number': 'P', 'detail': 'A'}},
        comparison_mode='displayed_values', comparison_scope='all',
    )['results']['A']
    assert not clean_match(result)


@pytest.mark.parametrize('scope', ['all', 'cutout_diameter'])
@pytest.mark.parametrize('category', ['linear', 'aligned'])
@pytest.mark.parametrize('other, approved, clean', [
    (1.8, True, False), (1.46, False, False), (1.46, True, True)])
def test_one_labelled_side_leaves_the_other_to_check(
    scope, category, other, approved, clean
):
    def size(value, category='linear', **extra):
        return dict({'category': category, 'value': value, 'unit': 'inch', 'quantity': 1,
                     'display_value': f'{value}"', 'verified': True}, **extra)

    panel = {'details': {'A': {'measurements': [
        size(1.01, feature='cutout'), size(1.46, category)]}}}
    part = {'purpose': 'part_measurements', 'part_number': 'P', 'source': {'format': 'PDF'},
            'measurements': [size(1.01, feature='cutout', id='a'),
                             size(other, id='b', verified=approved)]}
    if not approved:
        part['measurements'][1]['source'] = {
            'type': 'PDF', 'extraction': 'displayed_annotation'}
    result = compare_record(
        panel, {'part': part},
        comparison_mode='displayed_values', comparison_scope=scope,
    )['results']['A']
    assert clean_match(result) is clean
    if other == 1.8:
        assert any('1.46"' in reason for reason in result['review_reasons'])


def test_review_tab_names_the_unlabelled_numbers_used(tmp_path):
    from desktop_app import UNMATCHED_SIZES

    part = read(tmp_path / 'part.pdf', ['Ø.88"', '3.21"'])
    result = compare_record(
        {'details': {'A': {'measurements': ROUND}}},
        {'part': part, 'report_row': {'part_number': 'P', 'detail': 'A'}},
        comparison_mode='displayed_values', comparison_scope='all',
    )['results']['A']
    shown = [r for r in result['review_reasons'] if r.startswith(UNMATCHED_SIZES)]
    assert result['requirements_satisfied'] and not clean_match(result)
    assert len(shown) == 1 and '.88' in shown[0] and '3.21' not in shown[0]


@pytest.mark.parametrize('text, expected', [
    ('CUTOUT Ø1.01"', [1.01]), ('Ø1.01" PANEL CUT-OUT', [1.01]),
    ('CUTOUT 1.01" x 1.46"', [1.01, 1.46]),
    # A plain length may be a neighbour that the PDF stores on the same line.
    ('CUTOUT 1.01"', []), ('1.01" CUTOUT', []),
    ('CUTOUT DEPTH 1.01"', []), ('CUTOUT TO EDGE Ø1.01"', []),
    ('Ø1.01" FROM CUTOUT', []), ('Ø1.01" CUTOUT DEPTH', []),
    ('THICKNESS AT CUTOUT Ø1.01"', []), ('HOLES BESIDE CUTOUT 1.01"', []),
])
def test_one_line_label(tmp_path, text, expected):
    assert labelled(place(tmp_path / 'part.pdf', [(60, 100, text, 10)])) == expected


@pytest.mark.parametrize('x', [108, 112])  # stored as one line, or as two
@pytest.mark.parametrize('above, expected', [('120', []), ('4.00"', [4.0]), ('Ø1.20 MAX MIN', [1.2]), ('4X', [.88])])
def test_label_under_a_number_is_not_for_the_size_beside_it(
    tmp_path, x, above, expected
):
    part = place(tmp_path / 'part.pdf', [
        (60, 88, above, 10), (60, 100, 'CUTOUT', 10), (x, 100, 'Ø.88"', 10)])
    assert set(labelled(part)) <= set(expected)
    assert expected != [.88] or labelled(part) == [.88]


def test_scanned_label_at_the_same_size_keeps_the_number(tmp_path):
    part = read(tmp_path / 'part.pdf', ['CUTOUT Ø1.20"', 'CUTOUT Ø.88"'])
    scanned = [m for m in part['unresolved_dimensions'] if m.get('feature') == 'cutout']
    assert len(scanned) == 2
    small = next(m for m in scanned if m['value'] == .88)
    part['unresolved_dimensions'].append(dict(
        small, id='typed', feature=None, source=dict(small['source'])))
    for item in scanned:
        item['source']['extraction'] = 'ocr_0'
    result = compare_record(
        {'details': {'A': {'measurements': ROUND}}},
        {'part': part, 'report_row': {'part_number': 'P', 'detail': 'A'}},
        comparison_mode='displayed_values', comparison_scope='all',
    )['results']['A']
    assert result['requirements_satisfied'] and not clean_match(result)


@pytest.mark.parametrize('texts, expected', [
    # The closest number wins, whichever side it is on.
    ([(60, 100, 'CUTOUT', 10), (60, 112, 'Ø.88"', 10), (60, 74, 'Ø1.20"', 10)], [.88]),
    # Two about as close: nothing says which, so a person looks.
    ([(60, 100, 'CUTOUT', 10), (60, 112, 'Ø.88"', 10), (60, 88, 'Ø1.20"', 10)], []),
    ([(60, 100, 'Ø.88" CUTOUT', 10), (90, 112, 'Ø1.20"', 10)], []),
    ([(60, 100, 'Ø.88CUTOUT', 10)], [.88]), ([(60, 100, 'CUT-OUTØ.88', 10)], [.88]),
])
def test_label_goes_to_the_clearly_closest_number(tmp_path, texts, expected):
    assert labelled(place(tmp_path / 'part.pdf', texts)) == expected


@pytest.mark.parametrize('texts, named', [
    ([(60, 100, 'Ø.88 CUT OUT', 10), (132, 94, '5.530"', 14)], True),
    ([(60, 100, 'Ø.99 CUT OUT', 10), (132, 94, '5.530"', 14)], False),
    ([(60, 100, 'Ø.88 CUT OUT', 10), (132, 94, '2/0 5.530"', 14)], True),
])
def test_a_missing_size_in_unclear_text_is_named(tmp_path, texts, named):
    result = compare_record(
        {'details': {'A': {'measurements': ROUND}}},
        {'part': place(tmp_path / 'part.pdf', texts),
         'report_row': {'part_number': 'P', 'detail': 'A'}},
        comparison_mode='displayed_values', comparison_scope='all',
    )['results']['A']
    assert not result['requirements_satisfied']
    reasons = [r for r in result['review_reasons'] if r.startswith('unclear text')]
    assert bool(reasons) == named
    assert not named or 'Ø.88 CUT OUT' in reasons[0]


@pytest.mark.parametrize('texts, labelled', [
    ([(60, 100, 'CUTOUT 3.50 x 5.25', 10)], True),
    ([(60, 100, '1. CUTOUT 3.50 in x 5.25 in', 10)], True),
    ([(60, 100, 'RECOMMENDED CUTOUT SIZE: 3.50 in x 5.25 in', 10)], True),
    ([(60, 100, 'Dimensions of the installation cutout for this panel: '
       '3.50 in x 5.25 in', 10)], True),
    # Words that say it is some other size.
    ([(60, 100, 'CUTOUT DEPTH 3.50 in x 5.25 in', 10)], False),
    ([(60, 100, '3.50 in x 5.25 in FROM CUTOUT', 10)], False),
    ([(60, 100, 'Dimensions of the cutout cover: 3.50 in x 5.25 in', 10)], False),
    ([(60, 100, 'Size of cutout gasket: 3.50 in x 5.25 in', 10)], False),
    # Another number is as close, on the same line or above it.
    ([(60, 100, '7.10 in CUTOUT 3.50 in x 5.25 in', 10)], False),
    ([(60, 88, '7.10 x 5.25', 10), (60, 100, 'CUTOUT 3.50 x 5.25', 10)], False),
    ([(60, 100, '7.10 in CUTOUT', 10), (142, 96, '3.50 x 5.25', 14)], False),
])
def test_a_pair_on_the_label_line_must_be_what_it_names(tmp_path, texts, labelled):
    part = place(tmp_path / 'part.pdf', texts)
    found = {
        m['value'] for m in part['unresolved_dimensions'] + part['measurements']
        if m.get('feature') == 'cutout'
    }
    assert found == ({3.5, 5.25} if labelled else set())
