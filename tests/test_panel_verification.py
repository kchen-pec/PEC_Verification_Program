"""Physical checks must not inherit approval from matching printed numbers."""

from copy import deepcopy
import json
from pathlib import Path
import threading

import ezdxf
import pymupdf
import pytest

from comparison.panel_verification import (
    _inventory,
    _pattern_matches,
    add_device,
    add_requirement,
    attach_reference,
    check_requirement,
    evaluate_assessment,
    load_assessment,
    load_review_file,
    refresh_sources,
    review_coverage,
    review_device,
    review_scope,
    review_source,
    save_assessment,
    source_limits,
)
from input.dxf import _first_number, _quantity_from_callout, extract_dxf
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from test_report_verification import report


@pytest.fixture
def state(tmp_path):
    panel = tmp_path / 'panel.dxf'
    document = ezdxf.new()
    document.units = 1
    document.modelspace().add_circle((2, 3), 0.4375)
    document.saveas(panel)
    sources = {}
    for kind in ('outline', 'reference', 'report'):
        path = tmp_path / (kind + '.pdf')
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((30, 50), kind + ' MODEL-X')
            pdf.save(path)
        key = file_digest(path)
        sources[key] = dict(
            id=key,
            sha256=key,
            path=str(path),
            kind=kind,
            current=True,
            review={},
            page_count=1,
            error='',
        )
    digest = file_digest(panel)
    sources[digest] = dict(
        id=digest,
        sha256=digest,
        path=str(panel),
        kind='panel',
        current=True,
        review={},
        units=dict(name='inch'),
        error='',
    )
    features = {i['id']: i for i in _inventory(extract_dxf(panel), digest)}
    reference = next(k for k, s in sources.items() if s['kind'] == 'reference')
    result = dict(
        kind='whole_panel_verification',
        schema_version=1,
        sources=sources,
        features=features,
        devices={
            'device': dict(
                id='device',
                kind='panel_assembly',
                bom=dict(description='Test panel', quantity='1'),
                references=[reference],
                scope='unresolved',
                review={},
                outline_tags=[],
            )
        },
        requirements={},
        history=[],
        coverage_review={},
        complete=True,
    )
    return result


def approve_sources(state):
    for key in state['sources']:
        review_source(
            state,
            key,
            project='Project X',
            revision='Drawing R1',
            sheets='All supplied sheets/pages; correct scope',
            reviewer='Engineer',
            note='Compared source title blocks and revisions.',
        )


def prepare(state):
    approve_sources(state)
    for key in state['features']:
        review_scope(
            state,
            [key],
            'physical',
            reviewer='Engineer',
            note='Actual front-view panel feature.',
        )
    reference = next(
        k for k, s in state['sources'].items() if s['kind'] == 'reference'
    )
    review_device(
        state,
        'device',
        scope='required',
        model='Manufacturer MODEL-X',
        outline_tag='NP1',
        occurrences=['NP1'],
        reference_id=reference,
        identity_page=1,
        identity_bbox=None,
        reviewer='Engineer',
        note='Exact variant, outline tag and all source conflicts checked.',
    )


def requirement(state, **overrides):
    result = dict(
        device_id='device',
        occurrence='NP1',
        feature_ids=list(state['features']),
        metric='diameter',
        gate='geometry',
        source_id=state['devices']['device']['references'][0],
        page=1,
        bbox=None,
        unit='inch',
        lower=0.87,
        upper=0.89,
        fabrication_minus=0,
        fabrication_plus=0,
        limits_confirmed=True,
    )
    result.update(overrides)
    key = add_requirement(
        state,
        result,
        reviewer='Engineer',
        note='Reviewed exact source feature and native ownership.',
    )
    return state['requirements'][key]


def test_rounded_pilot_hole_does_not_pass_manufacturer_minimum(state):
    prepare(state)
    r = requirement(state, unit='mm', lower=22.3, upper=22.7)
    result = check_requirement(state, r)
    assert result['actual'] == pytest.approx([22.225])
    assert result['status'] == 'FAIL'
    assert evaluate_assessment(state)['gates']['geometry']['status'] == 'FAIL'


def test_unrounded_counter_hole_and_inclusive_limits(state):
    prepare(state)
    feature = next(iter(state['features'].values()))
    feature['entity']['radius'] = 0.069
    r = requirement(state, lower=0.138, upper=0.138)
    assert check_requirement(state, r)['status'] == 'PASS'
    r['lower'] = 0.13800001
    assert check_requirement(state, r)['status'] == 'FAIL'


def test_hmi_uses_actual_rectangular_contour_and_unit_conversion(state):
    prepare(state)
    base = next(iter(state['features'].values()))
    points = [
        (0, 0),
        (130.8 / 25.4, 0),
        (130.8 / 25.4, 86.8 / 25.4),
        (0, 86.8 / 25.4),
    ]
    state['features'] = {}
    for index, (a, b) in enumerate(zip(points, points[1:] + points[:1])):
        item = deepcopy(base)
        item.update(
            id=f'edge-{index}',
            kind='LINE',
            handle=str(index),
            entity=dict(
                start=dict(zip(('x', 'y'), a)), end=dict(zip(('x', 'y'), b))
            ),
        )
        state['features'][item['id']] = item
    r = requirement(state, metric='width', unit='mm', lower=129.8, upper=131.8)
    assert check_requirement(state, r)['actual'] == pytest.approx([130.8])
    r['metric'] = 'height'
    r['lower'] = 85.8
    r['upper'] = 87.8
    assert check_requirement(state, r)['actual'] == pytest.approx([86.8])
    r['metric'] = 'x'
    r['gate'] = 'placement'
    r['lower'] = r['upper'] = 65.4
    assert check_requirement(state, r)['actual'] == pytest.approx([65.4])
    # The same numbers on unrelated lines do not establish a closed cutout.
    state['features']['edge-0']['entity']['start']['x'] = -1
    assert check_requirement(state, r)['status'] == 'REVIEW'


def test_nominal_match_without_fabrication_limits_is_not_fit_approval(state):
    prepare(state)
    r = requirement(state, fabrication_minus=None, fabrication_plus=None)
    result = check_requirement(state, r)
    assert result['status'] == 'PASS' and result['fit_status'] == 'REVIEW'
    assert (
        evaluate_assessment(state)['gates']['installation']['status']
        == 'REVIEW'
    )
    r.update(fabrication_minus=0.1, fabrication_plus=0.1)
    assert check_requirement(state, r)['fit_status'] == 'FAIL'


@pytest.mark.parametrize(
    'lower,upper,status',
    [(0.87, None, 'PASS'), (None, 0.89, 'PASS'), (None, 0.874, 'FAIL')],
)
def test_one_sided_source_limits_do_not_require_invented_bounds(
    state, lower, upper, status
):
    prepare(state)
    r = requirement(state, lower=lower, upper=upper)
    assert check_requirement(state, r)['status'] == status


def test_source_tolerance_units_are_converted_before_drafting_limits():
    assert source_limits(
        dict(
            value=1, unit='inch', tolerance=dict(minus=0.1, plus=0.2, unit='mm')
        )
    ) == pytest.approx((1 - 0.1 / 25.4, 1 + 0.2 / 25.4))
    assert source_limits(
        dict(
            value=25.4,
            unit='mm',
            tolerance=dict(minus=0.01, plus=0.01, unit='inch'),
        )
    ) == pytest.approx((25.146, 25.654))
    assert (
        source_limits(
            dict(
                value=1,
                unit=None,
                tolerance=dict(minus=0.1, plus=0.1, unit='mm'),
            )
        )
        is None
    )
    assert (
        source_limits(
            dict(
                value=1,
                unit='inch',
                tolerance=dict(unresolved='missing operator'),
            )
        )
        is None
    )


def test_pattern_and_position_manufacturing_ranges_must_fit_source_limits(
    state,
):
    prepare(state)
    r = requirement(
        state,
        gate='pattern',
        metric='pattern',
        points=[[2, 3]],
        position_tolerance=0.04,
        fabrication_minus=0.03,
        fabrication_plus=0.03,
    )
    check = check_requirement(state, r)
    assert check['status'] == 'PASS' and check['fit_status'] == 'FAIL'
    r = requirement(
        state,
        gate='placement',
        metric='x',
        lower=1.99,
        upper=2.01,
        fabrication_minus=0.02,
        fabrication_plus=0.02,
    )
    check = check_requirement(state, r)
    assert check['status'] == 'PASS' and check['fit_status'] == 'FAIL'
    assert (
        evaluate_assessment(state)['gates']['installation']['status'] == 'FAIL'
    )


def test_unknown_source_limits_and_model_conflicts_cannot_be_approved(state):
    prepare(state)
    r = requirement(state, limits_confirmed=False)
    assert check_requirement(state, r)['status'] == 'REVIEW'
    device = state['devices']['device']
    device['source_conflicts'] = ['BOM model differs from issued outline']
    with pytest.raises(ValueError, match='model conflicts'):
        review_device(
            state,
            'device',
            scope='required',
            model='MODEL-X',
            outline_tag='NP1',
            occurrences=['NP1'],
            reference_id=device['references'][0],
            identity_page=1,
            identity_bbox=None,
            reviewer='E',
            note='Checked',
        )


def test_native_rim_clearance_uses_boundary_without_claiming_its_ownership(
    state,
):
    prepare(state)
    circle_id = next(iter(state['features']))
    base = state['features'][circle_id]
    points = [(0, 0), (10, 0), (10, 10), (0, 10)]
    for index, (a, b) in enumerate(zip(points, points[1:] + points[:1])):
        item = deepcopy(base)
        item.update(
            id=f'edge-{index}',
            handle=str(index),
            kind='LINE',
            entity=dict(
                start=dict(zip(('x', 'y'), a)), end=dict(zip(('x', 'y'), b))
            ),
        )
        state['features'][item['id']] = item
    r = requirement(
        state, metric='clearance', gate='installation', lower=1.5, upper=2
    )
    assert r['feature_ids'] == [circle_id]
    assert len(r['context_feature_ids']) == 4
    result = check_requirement(state, r)
    assert result['actual'] == [1.5625]
    assert (
        result['status'] == 'PASS'
        and result['actual_method'] == 'native_geometry'
    )
    state['features'][r['context_feature_ids'][0]]['scope'] = 'reference'
    assert check_requirement(state, r)['status'] == 'REVIEW'


def test_manually_added_outline_device_and_rejected_reference_remain_unapproved(
    state,
):
    ref = next(s for s in state['sources'].values() if s['kind'] == 'reference')
    key = add_device(
        state,
        description='Printed device',
        outline_tag='B1',
        quantity=1,
        reviewer='E',
        note='Printed on outline page 1.',
    )
    assert not state['devices'][key]['review']
    assert not state['devices'][key]['references']
    state['devices'][key]['rejected_references'] = [ref['id']]
    with pytest.raises(ValueError, match='rejected'):
        attach_reference(state, key, ref['path'])


def test_threads_bind_native_callout_to_actual_holes_and_compare_quantity(
    state,
):
    prepare(state)
    hole = next(iter(state['features'].values()))
    annotation = deepcopy(hole)
    annotation.update(
        id='thread-note',
        handle='thread-note',
        kind='THREAD',
        scope='reference',
        entity=dict(
            thread='8-32 UNC - 2B', quantity=1, quantity_unresolved=False
        ),
    )
    state['features']['thread-note'] = annotation
    r = requirement(
        state,
        metric='thread',
        unit='thread',
        expected='8-32 UNC - 2B',
        required_quantity=1,
    )
    assert r['feature_ids'] == [hole['id']]
    assert r['evidence_feature_ids'] == ['thread-note']
    assert check_requirement(state, r)['status'] == 'PASS'
    assert not evaluate_assessment(state)['accepted']
    r['required_quantity'] = 2
    assert check_requirement(state, r)['status'] == 'FAIL'
    r['required_quantity'] = 1
    annotation['entity']['thread'] = '10-24 UNC - 2B'
    assert check_requirement(state, r)['status'] == 'FAIL'
    annotation['entity']['quantity_unresolved'] = True
    assert check_requirement(state, r)['status'] == 'REVIEW'


def test_declared_cad_units_cannot_be_silently_overridden(state):
    key = next(k for k, s in state['sources'].items() if s['kind'] == 'panel')
    with pytest.raises(ValueError, match='conflict'):
        review_source(
            state,
            key,
            project='X',
            revision='R1',
            sheets='1',
            unit='mm',
            reviewer='E',
            note='Changing units.',
        )


def test_unitless_panel_requires_explicit_source_unit_review(state):
    panel = next(s for s in state['sources'].values() if s['kind'] == 'panel')
    panel['units']['name'] = 'unitless'
    panel['issues'] = [
        'DXF $INSUNITS is unitless; dimensions cannot be compared until units are confirmed'
    ]
    for item in state['features'].values():
        item['unit'] = 'unitless'
    prepare(state)
    assert evaluate_assessment(state)['gates']['sources']['status'] == 'REVIEW'
    review_source(
        state,
        panel['id'],
        project='X',
        revision='R1',
        sheets='1',
        unit='inch',
        reviewer='E',
        note='Confirmed inches from the drawing unit legend.',
    )
    r = requirement(state)
    assert check_requirement(state, r)['status'] == 'PASS'
    assert evaluate_assessment(state)['gates']['sources']['status'] == 'PASS'


def test_no_approval_without_complete_nonempty_scope_and_separate_gates(state):
    assert not evaluate_assessment(state)['accepted']
    prepare(state)
    requirement(state)
    requirement(
        state,
        gate='placement',
        metric='x',
        lower=2,
        upper=2,
        origin=[0, 0],
        rotation=0,
    )
    assert (
        evaluate_assessment(state)['gates']['placement']['status'] == 'REVIEW'
    )
    requirement(
        state,
        gate='placement',
        metric='y',
        lower=3,
        upper=3,
        origin=[0, 0],
        rotation=0,
    )
    requirement(state, gate='installation', metric='inspection')
    review_coverage(
        state,
        reviewer='Engineer',
        note='All panel geometry, locations, sheets and installation reviewed.',
    )
    result = evaluate_assessment(state)
    assert result['accepted'] and result['status'] == 'PASS'
    assert all(g['status'] == 'PASS' for g in result['gates'].values())
    state['sources'][next(iter(state['sources']))]['current'] = False
    assert not evaluate_assessment(state)['accepted']


def test_pattern_uses_one_transform_and_distinct_holes(state):
    prepare(state)
    base = next(iter(state['features'].values()))
    second = deepcopy(base)
    second.update(id='second', handle='second')
    second['entity']['center'] = dict(x=4, y=3)
    state['features']['second'] = second
    r = requirement(
        state,
        metric='pattern',
        gate='pattern',
        points=[[0, 0], [2, 0]],
        position_tolerance=0,
        origin=[2, 3],
        rotation=0,
    )
    assert check_requirement(state, r)['status'] == 'PASS'
    r['points'] = [[0, 0], [0, 2]]
    assert check_requirement(state, r)['status'] == 'FAIL'
    r['rotation'] = -90
    assert check_requirement(state, r)['status'] == 'PASS'
    assert not _pattern_matches([[0, 0], [5, 0]], [[0, 0], [0, 0]], 0.1)


def test_two_occurrences_cannot_consume_the_same_hole(state):
    prepare(state)
    requirement(state)
    state['devices']['device']['occurrences'].append('NP2')
    requirement(state, occurrence='NP2')
    assert evaluate_assessment(state)['gates']['ownership']['status'] == 'FAIL'


def test_scope_and_variant_changes_do_not_reuse_old_approval(state):
    prepare(state)
    r = requirement(state)
    key = next(iter(state['features']))
    review_scope(
        state,
        [key],
        'reference',
        reviewer='E',
        note='This is a duplicate view.',
    )
    assert check_requirement(state, r)['status'] == 'REVIEW'
    review_scope(
        state,
        [key],
        'physical',
        reviewer='E',
        note='Confirmed physical geometry.',
    )
    device = state['devices']['device']
    review_device(
        state,
        'device',
        scope='required',
        model='MODEL-Y',
        outline_tag='NP1',
        occurrences=['NP1'],
        reference_id=device['references'][0],
        identity_page=1,
        identity_bbox=None,
        reviewer='E',
        note='Variant changed.',
    )
    assert 'variant' in r['restore_error'].lower()
    assert check_requirement(state, r)['status'] == 'REVIEW'


def test_installation_inspection_cannot_hide_unchecked_physical_geometry(state):
    prepare(state)
    requirement(state, gate='installation', metric='inspection')
    assert evaluate_assessment(state)['gates']['coverage']['status'] == 'REVIEW'


def test_source_changes_invalidate_saved_acceptance_and_export_is_atomic(
    state, tmp_path
):
    prepare(state)
    requirement(state)
    ref = state['sources'][state['devices']['device']['references'][0]]
    Path(ref['path']).write_bytes(b'new drawing revision')
    target = tmp_path / 'assessment.json'
    save_assessment(state, target)
    saved = load_review_file(target)
    assert not saved['accepted'] and saved['status'] == 'REVIEW'
    assert not ref['current'] and 'changed' in ref['error'].lower()
    with pytest.raises(ValueError, match='separate'):
        save_assessment(state, ref['path'])
    assert Path(ref['path']).read_bytes() == b'new drawing revision'


@pytest.mark.parametrize(
    'field,value',
    [
        ('lower', float('nan')),
        ('upper', float('inf')),
        ('page', 99),
        ('feature_ids', ['unknown']),
    ],
)
def test_review_rejects_invalid_numeric_page_and_feature_evidence(
    state, field, value
):
    prepare(state)
    with pytest.raises(ValueError):
        requirement(state, **{field: value})


def test_source_project_variant_and_instance_review_is_explicit(state):
    with pytest.raises(ValueError, match='project'):
        review_source(
            state,
            next(iter(state['sources'])),
            project='',
            revision='R1',
            sheets='1',
            reviewer='E',
            note='Checked',
        )
    prepare(state)
    state['devices']['device']['bom']['quantity'] = '2'
    with pytest.raises(ValueError, match='2 distinct'):
        review_device(
            state,
            'device',
            scope='required',
            model='MODEL-X',
            outline_tag='NP1',
            occurrences=['NP1'],
            reference_id=state['devices']['device']['references'][0],
            identity_page=1,
            identity_bbox=None,
            reviewer='E',
            note='Checked',
        )


def test_callouts_preserve_missing_quantity_and_do_not_parse_profile_codes():
    assert _first_number('P4000\n53.25') == 53.25
    assert _first_number("diameter 0.14\nPLC'S") == 0.14
    assert _quantity_from_callout("diameter 0.14\nPLC'S") is None
    assert _quantity_from_callout("diameter 0.14\n2 PLC'S") == 2
    assert _quantity_from_callout('0.14 HOLES') is None
    assert _quantity_from_callout('3X Ø0.22') == 3
    assert _quantity_from_callout('2X Ø0.22 3 HOLES') is None
    assert _quantity_from_callout('-2 HOLES') is None
    assert _quantity_from_callout('1 / 2 HOLES') is None


def test_missing_quantity_requires_explicit_manual_correction():
    from comparison.manual_review import correct_measurement

    data = {
        'invalid_measurements': [
            dict(
                category='diameter',
                value=0.14,
                unit='inch',
                quantity=1,
                quantity_unresolved=True,
                feature='hole',
            )
        ]
    }
    with pytest.raises(ValueError, match='missing hole/place quantity'):
        correct_measurement(
            data,
            'invalid_measurements',
            0,
            {'value': 0.138},
            reason='Reviewed source.',
            confirmed=True,
        )
    corrected = correct_measurement(
        data,
        'invalid_measurements',
        0,
        {'quantity': 2},
        reason='Two native holes confirmed.',
        confirmed=True,
    )
    assert corrected['measurements'][0]['quantity'] == 2
    assert corrected['measurements'][0]['quantity_unresolved'] is False


def test_inventory_retains_dimensions_outside_details_and_unsupported_entities(
    tmp_path,
):
    path = tmp_path / 'panel.dxf'
    doc = ezdxf.new()
    doc.units = 1
    m = doc.modelspace()
    m.add_circle((0, 0), 1)
    dim = m.add_linear_dim(base=(0, 3), p1=(0, 0), p2=(10, 0))
    dim.render()
    m.add_solid([(0, 0), (1, 0), (1, 1), (0, 1)])
    doc.saveas(path)
    inventory = _inventory(extract_dxf(path), file_digest(path))
    assert {'CIRCLE', 'DIMENSION', 'SOLID'} <= {i['kind'] for i in inventory}
    assert all(i['scope'] == 'unresolved' for i in inventory)


def test_loader_preserves_manual_review_only_for_unchanged_sources(
    report, tmp_path
):
    report_path, outline, reference, _ = report
    panel = tmp_path / 'panel.dxf'
    doc = ezdxf.new()
    doc.units = 1
    doc.modelspace().add_circle((0, 0), 0.4375)
    doc.saveas(panel)
    cache = {}
    first = load_assessment([panel], outline, report_path, cache=cache)
    feature_id = next(iter(first['features']))
    review_scope(
        first, [feature_id], 'reference', reviewer='E', note='Duplicate view.'
    )
    second = load_assessment(
        [panel], outline, report_path, previous=first, cache=cache
    )
    assert (
        second['features'][feature_id]['review']
        == first['features'][feature_id]['review']
    )
    assert len(cache) == 1 and not second['accepted']
    doc.modelspace().add_circle((5, 5), 0.25)
    doc.saveas(panel)
    changed = load_assessment(
        [panel], outline, report_path, previous=first, cache=cache
    )
    assert feature_id not in changed['features']
    assert all(not f['review'] for f in changed['features'].values())
    assert any(
        h['kind'] == 'features' and h['id'] == feature_id
        for h in changed['history']
    )


def test_requirement_replay_preserves_receipts_and_pending_review_flags(
    report, tmp_path
):
    report_path, outline, _, _ = report
    panel = tmp_path / 'panel.dxf'
    doc = ezdxf.new()
    doc.units = 1
    doc.modelspace().add_circle((0, 0), 0.4375)
    doc.saveas(panel)
    data = load_assessment([panel], outline, report_path)
    approve_sources(data)
    key = next(iter(data['features']))
    review_scope(
        data, [key], 'physical', reviewer='E', note='Main panel geometry.'
    )
    device = next(
        k
        for k, d in data['devices'].items()
        if d.get('kind') == 'panel_assembly'
    )
    reference = next(
        k for k, s in data['sources'].items() if s['kind'] == 'outline'
    )
    review_device(
        data,
        device,
        scope='required',
        model='Panel X',
        outline_tag='Panel',
        occurrences=['Panel'],
        reference_id=reference,
        identity_page=1,
        identity_bbox=None,
        reviewer='E',
        note='Confirmed exact source.',
    )
    rid = add_requirement(
        data,
        dict(
            device_id=device,
            occurrence='Panel',
            feature_ids=[key],
            source_id=reference,
            page=1,
            metric='diameter',
            gate='geometry',
            unit='inch',
            lower=0.87,
            upper=0.89,
            limits_confirmed=True,
        ),
        reviewer='E',
        note='Reviewed source limits.',
    )
    receipt = deepcopy(data['requirements'][rid]['review'])
    before = len(data['history'])
    repeat = load_assessment([panel], outline, report_path, previous=data)
    assert repeat['requirements'][rid]['review'] == receipt
    assert len(repeat['history']) == before
    assert repeat['checks'][rid]['status'] == 'PASS'
    repeat['requirements'][rid][
        'restore_error'
    ] = 'Variant changed; re-review required.'
    pending = load_assessment([panel], outline, report_path, previous=repeat)
    assert pending['checks'][rid]['status'] == 'REVIEW'


def test_cancel_never_exports_an_incomplete_batch(state, tmp_path):
    event = threading.Event()
    event.set()
    with pytest.raises(PdfExtractionCancelled):
        refresh_sources(state, cancel_event=event)
    state['complete'] = False
    with pytest.raises(ValueError, match='Finish'):
        save_assessment(state, tmp_path / 'incomplete.json')
    assert not (tmp_path / 'incomplete.json').exists()
