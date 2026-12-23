"""An unreviewed PDF size that is not marked as the cutout needs review."""

import pytest

from comparison.bom_auto_compare import _result_status
from comparison.detail_part import compare_all_details
from comparison.manual_review import correct_measurement
from comparison.report_verification import report_result_status


def size(value, category='diameter', **extra):
    return dict(
        dict(category=category, value=value, unit='mm', quantity=1,
             display_value=str(value), verified=False, feature=None,
             source={'type': 'PDF'}),
        **extra,
    )


def status(wanted, found):
    panel = {'details': {'A': {'measurements': [
        dict(size(wanted), verified=True, source={'type': 'DXF', 'handle': 'h'})
    ]}}}
    part = {'purpose': 'part_measurements', 'part_number': 'P',
            'measurements': found}
    report = compare_all_details(
        panel, part, comparison_mode='displayed_values',
        comparison_scope='cutout_diameter',
    )
    return _result_status(part, report), report['matching_details']


BEZEL_AND_DRILL = [size(30), size(22.3)]


@pytest.mark.parametrize('wanted', [30, 22.3])
def test_unmarked_match_goes_to_review(wanted):
    assert status(wanted, BEZEL_AND_DRILL) == ('POSSIBLE MATCH', [])


@pytest.mark.parametrize('marked', [dict(verified=True), dict(feature='cutout')])
def test_identified_size_still_passes(marked):
    assert status(22.3, [size(30), size(22.3, **marked)]) == ('PASS', ['A'])


def test_wrong_size_is_still_not_a_match():
    assert status(31, BEZEL_AND_DRILL) == ('NO MATCH / REVIEW', [])


def panel_of(details):
    return {'details': {name: {'measurements': [
        dict(size(value, category), verified=True, feature=None,
             source={'type': 'DXF', 'handle': f'{name}{index}'})
        for index, (value, category) in enumerate(items)
    ]} for name, items in details.items()}}


def part_of(found):
    return {'purpose': 'part_measurements', 'part_number': 'P',
            'measurements': found}


def test_unmarked_body_size_cannot_clear_an_unlabelled_opening():
    panel = panel_of({'A': [(22.3, 'diameter'), (96, 'linear'), (48, 'linear')]})
    part = part_of([
        size(22.3, verified=True), size(96, 'linear'), size(48, 'linear')])
    report = compare_all_details(
        panel, part, comparison_mode='displayed_values',
        comparison_scope='cutout_diameter',
    )
    assert _result_status(part, report) == 'POSSIBLE MATCH'
    result = {'part': part, 'comparison': report, 'report_row': {}}
    assert report_result_status(result, 'A') == 'VALUES MATCH / REVIEW'


def unitless_hole(twin):
    hole = size(22.3, unit=None, id='hole',
                source={'type': 'PDF', 'page': 1, 'bbox': [0, 0, 20, 10]})
    inch = size(0.88, 'linear', unit='inch', id='inch',
                source={'type': 'PDF', 'page': 1, 'bbox': [30, 0, 50, 10]})
    return {'purpose': 'part_measurements', 'part_number': 'P',
            'source': {'format': 'PDF'},
            'unresolved_dimensions': [hole, inch] if twin else [hole]}


@pytest.mark.parametrize('twin,expected', [(True, 'REVIEW'), (False, 'MISSING')])
def test_unit_from_a_printed_twin_is_pending_never_a_match(twin, expected):
    part = unitless_hole(twin)
    report = compare_all_details(
        panel_of({'A': [(22.3, 'diameter')]}), part,
        comparison_mode='displayed_values',
    )['results']['A']
    assert report['status'] == expected
    assert not report['requirements_satisfied']
    assert part['unresolved_dimensions'][0]['unit'] is None  # not rewritten


def test_blank_unit_is_reported_in_plain_words():
    with pytest.raises(ValueError, match='Choose a valid measurement type and unit'):
        correct_measurement(
            unitless_hole(False), 'unresolved_dimensions', 0, {'unit': ''},
            reason='checked', confirmed=True,
        )
