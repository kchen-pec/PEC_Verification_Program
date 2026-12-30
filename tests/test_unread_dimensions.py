"""A panel dimension that was never compared must not end in PASS."""

import ezdxf
import pytest

from comparison.detail_part import compare_detail_to_part
from comparison.manual_review import correct_measurement
from grouping.details import extract_detail_measurements
from input.dxf import extract_dxf


def compare(detail, measurements, **options):
    part = dict(purpose='part_measurements', part_number='X',
                measurements=measurements)
    return compare_detail_to_part({'details': {'A': detail}}, part, 'A',
                                  comparison_mode='displayed_values', **options)


def test_typed_text_that_disagrees_with_geometry_blocks_pass(tmp_path):
    drawing = ezdxf.new('R2010', setup=True)
    drawing.units = 1
    style = drawing.dimstyles.get('EZDXF')
    style.dxf.dimdsep, style.dxf.dimlfac = ord('.'), 1.0
    space = drawing.modelspace()
    space.add_lwpolyline([(0, 0), (4, 0), (4, 3), (0, 3)], close=True)
    space.add_text('DETAIL A', dxfattribs={'height': .2}).set_placement((1.5, -1.2))
    space.add_linear_dim(base=(0, -.5), p1=(0, 0), p2=(4, 0), dimstyle='EZDXF').render()
    space.add_linear_dim(base=(-.7, 0), p1=(0, 0), p2=(0, 3), angle=90,
                         text='2.00', dimstyle='EZDXF').render()
    path = tmp_path / 'panel.dxf'
    drawing.saveas(path)
    detail = extract_detail_measurements(extract_dxf(path))['details']['DETAIL A']
    offered = list(detail['measurements'])

    before = compare(detail, offered)
    assert before['status'] == 'REVIEW' and not before['requirements_satisfied']

    fixed = correct_measurement(
        detail, 'unverified_measurements', 0,
        {'value': 3.0, 'feature': 'height'},
        reason='Checked on the drawing', confirmed=True)
    assert compare(fixed, fixed['measurements'])['status'] == 'PASS'


def item(category, value, **extra):
    return dict(category=category, value=value, unit='inch', quantity=1,
                verified=True, **extra)


@pytest.mark.parametrize('section', [
    'invalid_measurements', 'unresolved_dimensions', 'unverified_measurements'])
@pytest.mark.parametrize('scope', ['all', 'cutout_diameter'])
def test_unread_hole_beside_a_cutout_blocks_pass(section, scope):
    cutout = item('linear', 2.0, feature='CUTOUT width')
    detail = {'measurements': [cutout]}
    assert compare(detail, [cutout], comparison_scope=scope)['status'] == 'PASS'
    detail[section] = [item('diameter', 0.14, display_value='0.14')]
    assert compare(detail, [cutout], comparison_scope=scope)['status'] == 'REVIEW'


def test_unread_spacing_beside_a_cutout_does_not_block_pass():
    sides = [item('linear', 2.0, feature='CUTOUT width'),
             item('linear', 3.0, feature='CUTOUT height')]
    unread = {'invalid_measurements': [item('linear', 5.0)]}
    assert compare({'measurements': sides, **unread}, sides)['status'] == 'PASS'
    # With one side labelled, the unread length may be the other side.
    assert compare({'measurements': sides[:1], **unread}, sides)['status'] == 'REVIEW'


def test_correcting_a_doubly_listed_annotation_does_not_count_it_twice():
    note = item('linear', 1.46, feature='width', source={'handle': 'A1'})
    detail = {'measurements': [note], 'unverified_measurements': [dict(note)]}
    fixed = correct_measurement(
        detail, 'unverified_measurements', 0, {'value': 1.5},
        reason='Checked on the drawing', confirmed=True)
    assert [m['value'] for m in fixed['measurements']] == [1.5]
    assert not fixed['unverified_measurements']
