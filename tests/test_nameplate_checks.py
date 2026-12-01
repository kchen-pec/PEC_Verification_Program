import pytest
import ezdxf

from comparison.nameplate_checks import check_nameplate, find_nameplates
from input.dxf import extract_dxf


@pytest.mark.parametrize('unit,scale', [('inch', 1), ('mm', 25.4)])
def test_reference_uses_rim_and_half_height(unit, scale):
    holes = [
        {'x': x * scale, 'y': scale / 2, 'radius': 0.11 * scale}
        for x in (0.235, 1.765)
    ]
    result = check_nameplate([0, 0, 2 * scale, scale], holes, unit)
    assert result['status'] == 'PASS'
    assert result['holes'][0]['diameter'] == pytest.approx(0.22 * scale)
    assert result['holes'][0]['expected_diameter'] == pytest.approx(0.22 * scale)
    holes[0]['x'] = scale / 8  # Center-to-edge 1/8 is incorrect.
    assert (
        check_nameplate([0, 0, 2 * scale, scale], holes, unit)['status']
        == 'FAIL'
    )


@pytest.mark.parametrize('unit,scale', [('inch', 1), ('mm', 25.4)])
@pytest.mark.parametrize('diameter', [0.20, 0.24])
def test_wrong_diameter_fails_even_with_correct_position(unit, scale, diameter):
    radius = diameter / 2
    holes = [{'x': (0.125 + radius) * scale, 'y': 0.5 * scale,
              'radius': radius * scale}]
    result = check_nameplate([0, 0, 2 * scale, scale], holes, unit)
    assert result['holes'][0]['horizontal_rim_clearance'] == pytest.approx(0.125 * scale)
    assert result['status'] == 'FAIL'


def test_vertical_missing_units_and_bad_geometry():
    hole = {'x': 0.235, 'y': 0.4, 'radius': 0.11}
    assert check_nameplate([0, 0, 2, 1], [hole], 'inch')['status'] == 'FAIL'
    assert (
        check_nameplate([0, 0, 2, 1], [hole], 'unitless')['status'] == 'REVIEW'
    )
    assert check_nameplate([0, 0, 2, 1], [], 'inch')['status'] == 'REVIEW'
    hole['radius'] = float('nan')
    assert check_nameplate([0, 0, 2, 1], [hole], 'inch')['status'] == 'REVIEW'


@pytest.mark.parametrize('polyline', [False, True])
def test_native_drawing_discovers_and_checks_nameplate(tmp_path, polyline):
    doc = ezdxf.new()
    doc.units = 1
    model = doc.modelspace()
    points = [(0, 0), (2, 0), (2, 1), (0, 1)]
    if polyline:
        model.add_lwpolyline(points, close=True)
    else:
        for a, b in zip(points, points[1:] + points[:1]):
            model.add_line(a, b)
    model.add_text('NP1', dxfattribs={'insert': (0.5, 0.5), 'height': 0.1})
    for x in (0.235, 1.765):
        model.add_circle((x, 0.5), 0.11)
    path = tmp_path / 'plate.dxf'
    doc.saveas(path)
    candidates = find_nameplates(extract_dxf(path))
    assert len(candidates) == 1
    assert candidates[0]['identified']
    assert candidates[0]['check']['status'] == 'PASS'
    assert len(candidates[0]['check']['holes']) == 2
    drawing = extract_dxf(path)
    drawing['layouts'][0]['block_references'] = [{'name': 'unresolved'}]
    assert find_nameplates(drawing)[0]['check']['status'] == 'REVIEW'


def test_nested_boundaries_and_unlabeled_candidates(tmp_path):
    doc = ezdxf.new()
    doc.units = 1
    model = doc.modelspace()
    for left, bottom, width, height in [(0, 0, 2, 1), (-1, -1, 3, 2)]:
        model.add_lwpolyline(
            [(left, bottom), (width, bottom), (width, height), (left, height)],
            close=True,
        )
    model.add_circle((0.235, 0.5), 0.11)
    path = tmp_path / 'nested.dxf'
    doc.saveas(path)
    candidates = find_nameplates(extract_dxf(path))
    assert candidates
    assert all(not c['identified'] for c in candidates)
    assert all(c['check']['status'] == 'REVIEW' for c in candidates)


def test_mm_drawing_with_rounded_hole_size_passes():
    # 0.22 in = 5.588 mm, drafted as Ø5.59 on a 50.8 x 25.4 mm plate.
    radius = 5.59 / 2
    holes = [{'x': x, 'y': 12.7, 'radius': radius}
             for x in (3.175 + radius, 50.8 - 3.175 - radius)]
    assert check_nameplate([0, 0, 50.8, 25.4], holes, 'mm')['status'] == 'PASS'


@pytest.mark.parametrize('xs', [(0.235,), (0.235, 0.235)])
def test_plate_needs_one_hole_at_each_end(xs):
    holes = [{'x': x, 'y': 0.5, 'radius': 0.11} for x in xs]
    assert check_nameplate([0, 0, 2, 1], holes, 'inch')['status'] == 'FAIL'
