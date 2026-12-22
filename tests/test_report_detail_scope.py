"""Pompano failure cases: component identity and feature scope precede numbers."""

from copy import deepcopy

import pytest

from comparison.detail_matches import related_to_detail
from comparison.detail_part import compare_all_details
from comparison.report_verification import compare_report_part
from comparison.report_verification import report_result_status


def dimension(value, handle, *, quantity=1, category='diameter'):
    return dict(
        category=category,
        value=value,
        quantity=quantity,
        unit='inch',
        verified=True,
        source={'handle': handle},
    )


@pytest.fixture
def panel():
    return dict(
        source={'sha256': 'a' * 64},
        details={
            'DETAIL D': {
                'measurements': [
                    dimension(0.44, 'shaft'),
                    dimension(0.22, 'mounts', quantity=3),
                    dimension(0.88, 'lights', quantity=2),
                    dimension(0.09, 'labels', quantity=2),
                ]
            },
            'DETAIL F': {
                'measurements': [
                    dict(
                        dimension(4, 'height', category='linear'),
                        feature='cutout',
                    ),
                    dict(
                        dimension(2.13, 'width', category='linear'),
                        feature='cutout',
                    ),
                ]
            },
        },
    )


def linked_row(name, requirements):
    return dict(
        detail_links={
            'panel_sha256': 'a' * 64,
            'details': {
                name: {'requirements': requirements},
            },
        }
    )


def part(values):
    return dict(
        purpose='part_measurements',
        part_number='source-device',
        measurements=values,
    )


def test_switch_scope_keeps_three_mounts_and_does_not_require_pilot_lights(
    panel,
):
    device = part([dimension(0.44, 'p1'), dimension(0.22, 'p2', quantity=3)])
    row = linked_row(
        'DETAIL D', {'measurements:shaft': 1, 'measurements:mounts': 3}
    )
    original = deepcopy(panel)
    report = compare_report_part(
        panel, device, row, comparison_mode='displayed_values'
    )
    check = report['results']['DETAIL D']
    assert check['requirements_satisfied']
    assert check['association_status'] == 'SOURCE_LINKED'
    assert not check['geometry_verified']
    assert panel == original
    assert list(report['results']) == ['DETAIL D']
    assert not compare_all_details(
        panel, device, comparison_mode='displayed_values'
    )['results']['DETAIL D']['requirements_satisfied']


def test_unlabelled_opening_is_not_a_clean_match_or_a_conflict_match():
    panel = {'details': {'DETAIL X': {'measurements': [
        dimension(5.15, 'w', category='linear'),
        dimension(3.42, 'h', category='linear'),
        dimension(0.14, 'holes', quantity=4),
    ]}}}
    device = part([dimension(0.14, 'p', quantity=4), dimension(9, 'b', category='linear')])
    for row, expected in (
        ({}, 'VALUES MATCH / REVIEW'),
        ({'reference_model_unconfirmed': True}, 'MODEL REVIEW / PARTIAL MATCH'),
    ):
        report = compare_report_part(panel, device, row, comparison_mode='displayed_values')
        result = dict(path='p.pdf', part=device, comparison=report, report_row=row)
        assert report_result_status(result, 'DETAIL X') == expected
        assert not report['matching_details']


def test_one_pilot_light_is_checked_against_one_slot_in_a_composite_detail(
    panel,
):
    report = compare_report_part(
        panel,
        part([dimension(0.88, 'p1')]),
        linked_row('DETAIL D', {'measurements:lights': 1}),
        comparison_mode='displayed_values',
    )
    assert report['results']['DETAIL D']['requirements_satisfied']
    assert (
        sum(
            r['count']
            for r in report['results']['DETAIL D']['matched']['measurements']
        )
        == 1
    )


def test_wrong_shaft_and_incomplete_mount_count_cannot_pass(panel):
    row = linked_row(
        'DETAIL D', {'measurements:shaft': 1, 'measurements:mounts': 3}
    )
    for values in (
        [dimension(0.88, 'p1'), dimension(0.22, 'p2', quantity=3)],
        [dimension(0.44, 'p1'), dimension(0.22, 'p2', quantity=2)],
    ):
        check = compare_report_part(
            panel, part(values), row, comparison_mode='displayed_values'
        )['results']['DETAIL D']
        assert not check['requirements_satisfied']
        assert check['missing_from_part']['measurements']


def test_common_door_switch_diameter_does_not_create_a_report_association(
    panel,
):
    device = part([dimension(0.44, 'p1')])
    comparison = compare_all_details(
        panel, device, comparison_mode='displayed_values'
    )
    result = dict(
        path='door-switch.pdf',
        part=device,
        comparison=comparison,
        report_row={},
    )
    assert comparison['results']['DETAIL D']['matched']['measurements']
    assert not related_to_detail(result, 'DETAIL D')


@pytest.mark.parametrize('complete', [False, True])
def test_legacy_report_shows_complete_unreviewed_cutout_values(panel, complete):
    readings = [dict(dimension(4, 'height', category='linear'), verified=False)]
    if complete:
        readings.append(
            dict(dimension(2.13, 'width', category='linear'), verified=False)
        )
    device = dict(
        part([]), source={'format': 'PDF'}, unresolved_dimensions=readings
    )
    comparison = compare_all_details(
        panel, device, comparison_mode='displayed_values'
    )
    result = dict(
        path='outlet.pdf', part=device, comparison=comparison, report_row={}
    )
    check = comparison['results']['DETAIL F']
    assert check['pending_review']['measurements']
    assert (
        not check['requirements_satisfied'] and not check['geometry_verified']
    )
    assert related_to_detail(result, 'DETAIL F') is complete
    if complete:
        assert report_result_status(result, 'DETAIL F') == 'POSSIBLE MATCH'


@pytest.mark.parametrize('mount_count', [2, 3])
def test_unreviewed_pattern_must_cover_the_requested_quantities(
    panel, mount_count
):
    readings = [
        dict(dimension(value, handle, quantity=amount), verified=False)
        for value, handle, amount in (
            (0.44, 'shaft', 1),
            (0.22, 'mounts', mount_count),
            (0.88, 'lights', 2),
            (0.09, 'labels', 2),
        )
    ]
    device = dict(
        part([]), source={'format': 'PDF'}, unresolved_dimensions=readings
    )
    comparison = compare_all_details(
        panel, device, comparison_mode='displayed_values'
    )
    result = dict(
        path='drawing.pdf', part=device, comparison=comparison, report_row={}
    )
    assert related_to_detail(result, 'DETAIL D') is (mount_count == 3)


@pytest.mark.parametrize(
    'shaft, mounts, description, expected',
    [
        (0.44, 3, 'CONTROL SWITCH', True),
        (0.88, 3, 'CONTROL SWITCH', False),
        (0.44, 2, 'CONTROL SWITCH', False),
        (0.44, 3, 'DOOR SWITCH', False),
    ],
)
def test_composite_control_candidate_requires_its_own_footprint(
    panel, shaft, mounts, description, expected
):
    readings = [
        dict(dimension(shaft, 'shaft', category='linear'), verified=False),
        dict(
            dimension(0.221, 'mount', category='linear', quantity=mounts),
            verified=False,
        ),
    ]
    device = dict(
        part([]),
        source={'format': 'PDF'},
        unresolved_dimensions=readings,
        pages=[{'text': [{'text': 'PANEL DRILLING'}]}],
    )
    report = compare_report_part(
        panel,
        device,
        {'bom': {'description': description}},
        comparison_mode='displayed_values',
    )
    result = dict(
        path='switch.pdf', part=device, comparison=report, report_row={}
    )
    assert related_to_detail(result, 'DETAIL D') is expected
    assert not related_to_detail(result, 'DETAIL F')
    if expected:
        check = report['results']['DETAIL D']
        assert check['association_status'] == 'PATTERN_CANDIDATE'
        assert (
            not check['geometry_verified']
            and not check['requirements_satisfied']
        )
        assert report_result_status(result, 'DETAIL D') == 'POSSIBLE MATCH'


def test_pilot_light_candidate_is_one_component_not_the_entire_detail(panel):
    device = dict(
        part([]),
        source={'format': 'PDF'},
        unresolved_dimensions=[
            dict(
                dimension(22.3, 'hole', category='linear'),
                unit='mm',
                verified=False,
            )
        ],
        pages=[{'text': [{'text': 'Drilling plan'}]}],
    )
    report = compare_report_part(
        panel, device, {'bom': {'description': 'PILOT LIGHT'}}
    )
    result = dict(
        path='pilot.pdf', part=device, comparison=report, report_row={}
    )
    assert related_to_detail(result, 'DETAIL D')
    assert not related_to_detail(result, 'DETAIL F')
    assert not report['results']['DETAIL D']['requirements_satisfied']
    assert not report['results']['DETAIL D']['geometry_verified']


def test_unknown_units_identify_a_drawing_for_review_without_claiming_a_fit(
    panel,
):
    device = dict(
        part([]),
        source={'format': 'PDF'},
        unresolved_dimensions=[
            dict(dimension(v, str(v)), unit=None, verified=False)
            for v in (0.44, 0.22)
        ],
        pages=[{'text': [{'text': 'PANEL DRILLING'}]}],
    )
    report = compare_report_part(
        panel, device, {'bom': {'description': 'CONTROL SWITCH'}}
    )
    result = dict(
        path='unknown.pdf', part=device, comparison=report, report_row={}
    )
    assert related_to_detail(result, 'DETAIL D')
    assert report_result_status(result, 'DETAIL D') == 'CHECK UNITS'
    assert not report['results']['DETAIL D']['requirements_satisfied']
    assert not report['results']['DETAIL D']['geometry_verified']


def test_issued_source_conflict_does_not_reintroduce_the_bom_variant(panel):
    report = compare_report_part(
        panel,
        part([dimension(0.44, 'shaft')]),
        {
            'verification_excluded_reason': 'Issued material list has a different model.'
        },
    )
    # Values are still compared for review, but a conflict never satisfies a detail.
    assert report['status'] != 'PASS' and not report['matching_details']
    assert not any(
        c['requirements_satisfied'] or c['geometry_verified']
        for c in report['results'].values()
    )


def test_unconfirmed_model_shows_matching_values_but_never_passes(panel):
    device = part([dimension(0.44, 'p1'), dimension(0.22, 'p2', quantity=3)])
    row = dict(
        linked_row(
            'DETAIL D', {'measurements:shaft': 1, 'measurements:mounts': 3}
        ),
        reference_model_unconfirmed=True,
    )
    report = compare_report_part(
        panel, device, row, comparison_mode='displayed_values'
    )
    check = report['results']['DETAIL D']
    assert report['status'] != 'PASS' and not report['matching_details']
    assert check['status'] != 'PASS' and not check['requirements_satisfied']
    assert any('Model not confirmed' in note for note in check['notes'])
    result = dict(
        path='family.pdf', part=device, comparison=report, report_row=row
    )
    assert report_result_status(result, 'DETAIL D') == 'MODEL REVIEW / VALUES MATCH'


def test_outlet_type_reference_is_not_presented_as_a_dimensional_match(panel):
    panel['details']['DETAIL F']['measurements'].extend(
        [
            dict(dimension(0.63, 'slot', category='linear'), feature='cutout'),
            dict(dimension(0.31, 'tab', category='linear'), feature='cutout'),
            dimension(0.16, 'fasteners', quantity=4),
        ]
    )
    device = dict(part([]), source={'format': 'PDF'}, unresolved_dimensions=[])
    report = compare_report_part(
        panel, device, {'bom': {'description': 'GROUND FAULT OUTLET'}}
    )
    result = dict(
        path='product-reference.pdf',
        part=device,
        comparison=report,
        report_row={},
    )
    assert related_to_detail(result, 'DETAIL F')
    assert not report['results']['DETAIL F']['requirements_satisfied']
    assert not report['results']['DETAIL F']['geometry_verified']


def test_ground_pad_layout_reference_keeps_hole_and_unit_review_explicit():
    drawing = dict(
        details={
            'DETAIL E': {
                'measurements': [
                    dimension(1, 'pitch', category='linear'),
                    dimension(0.5, 'offset', category='linear'),
                    dimension(0.38, 'hole'),
                ]
            }
        }
    )
    device = dict(
        part([]),
        source={'format': 'PDF'},
        unresolved_dimensions=[
            dict(
                dimension(1, 'a', category='linear'), unit=None, verified=False
            ),
            dict(
                dimension(0.5, 'b', category='linear'),
                unit=None,
                verified=False,
            ),
        ],
    )
    report = compare_report_part(
        drawing, device, {'bom': {'description': 'Ground Pad (1 Hole)'}}
    )
    result = dict(
        path='ground.pdf', part=device, comparison=report, report_row={}
    )
    assert related_to_detail(result, 'DETAIL E')
    assert report_result_status(result, 'DETAIL E') == 'NEEDS DIMENSIONS'
    assert not report['results']['DETAIL E']['requirements_satisfied']
    assert not report['results']['DETAIL E']['geometry_verified']


def test_switch_body_length_alone_does_not_make_it_a_ground_fault_outlet(panel):
    device = part([dimension(4, 'body', category='linear')])
    comparison = compare_all_details(
        panel, device, comparison_mode='displayed_values'
    )
    result = dict(
        path='control-switch.pdf',
        part=device,
        comparison=comparison,
        report_row={},
    )
    assert not related_to_detail(result, 'DETAIL F')


@pytest.mark.parametrize('quantity', [0, -1, True, 4, '3'])
def test_invalid_or_excess_component_quantities_are_rejected(panel, quantity):
    with pytest.raises(ValueError, match='quantity'):
        compare_report_part(
            panel,
            part([]),
            linked_row('DETAIL D', {'measurements:mounts': quantity}),
        )


def test_changed_panel_and_stale_feature_ids_are_rejected(panel):
    row = linked_row('DETAIL D', {'measurements:shaft': 1})
    row['detail_links']['panel_sha256'] = 'b' * 64
    with pytest.raises(ValueError, match='different panel'):
        compare_report_part(panel, part([]), row)
    row['detail_links']['panel_sha256'] = 'a' * 64
    row['detail_links']['details']['DETAIL D']['requirements'] = {
        'measurements:deleted': 1
    }
    with pytest.raises(ValueError, match='features changed'):
        compare_report_part(panel, part([]), row)


def test_report_links_follow_their_source_when_detail_names_repeat(panel):
    from input.panels import combine_panel_details

    first = deepcopy(panel)
    first['source']['cad_file'] = 'first.dxf'
    second = deepcopy(first)
    second['source'].update(cad_file='second.dxf', sha256='b' * 64)
    combined = combine_panel_details([first, second])
    original = deepcopy(combined)
    report = compare_report_part(
        combined,
        part([dimension(0.44, 'p1')]),
        linked_row('DETAIL D', {'measurements:shaft': 1}),
        comparison_mode='displayed_values',
    )
    name = 'DETAIL D [first.dxf]'
    assert report['source_details'] == [name]
    assert set(report['results']) == {name}
    assert report['results'][name]['requirements_satisfied']
    assert not report['results'][name]['geometry_verified']
    assert combined == original


def test_same_detail_and_feature_on_another_sheet_cannot_take_a_report_link(
    panel,
):
    from input.panels import combine_panel_details

    first = deepcopy(panel)
    first['source']['cad_file'] = 'first.dxf'
    del first['details']['DETAIL D']
    second = deepcopy(panel)
    second['source'].update(cad_file='second.dxf', sha256='b' * 64)
    combined = combine_panel_details([first, second])
    with pytest.raises(ValueError, match='Report detail not found'):
        compare_report_part(
            combined,
            part([dimension(0.44, 'p1')]),
            linked_row('DETAIL D', {'measurements:shaft': 1}),
        )


def test_outside_panel_source_is_not_compared_to_a_coincidental_dimension(
    panel,
):
    row = dict(detail_links={'panel_sha256': 'a' * 64, 'details': {}})
    report = compare_report_part(panel, part([dimension(0.44, 'p1')]), row)
    assert report['status'] == 'NOT_APPLICABLE'
    assert report['source_details'] == [] and report['results'] == {}


def test_scanned_length_without_diameter_symbol_is_only_a_pending_hole_lead(panel):
    from comparison.detail_part import compare_detail_to_part

    name = next(
        n for n, d in panel['details'].items()
        if any(m.get('category') == 'diameter' for m in d.get('measurements', []))
    )
    hole = next(
        m for m in panel['details'][name]['measurements']
        if m.get('category') == 'diameter'
    )
    reading = dict(
        hole, id='ocr-1', category='linear', quantity=1, verified=False,
        source={'extraction': 'ocr_0', 'page': 1},
    )
    device = dict(
        part([]), source={'format': 'PDF'}, unresolved_dimensions=[reading]
    )
    result = compare_detail_to_part(
        panel, device, name, comparison_scope='cutout_diameter'
    )
    assert not result['requirements_satisfied']
    assert result['pending_review']['measurements']
    assert not any(row.get('count') for row in result['matched']['measurements'])
    assert any('diameter symbol' in r for r in result['review_reasons'])
