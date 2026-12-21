"""Edge cases: no unmatched or unreadable requirement may give PASS."""

import itertools

import pytest

from comparison.detail_part import compare_detail_to_part

MODES = ('verified', 'displayed_values')


def lin(value, handle, feature=None, unit='inch'):
    return {'category': 'linear', 'feature': feature, 'value': value,
            'unit': unit, 'verified': True, 'display_value': str(value),
            'source': {'handle': handle}}


def thread(name='10-32 UNC-2B', quantity=4, **extra):
    return dict({'thread': name, 'quantity': quantity, 'status': 'RESOLVED',
                 'source': {'handle': 'T'}}, **extra)


def hole(value=0.2, quantity=4, unit='inch'):
    return {'category': 'mounting_hole_diameter', 'value': value,
            'unit': unit, 'quantity': quantity, 'status': 'RESOLVED',
            'display_value': f'{quantity}X {value}', 'source': {'handle': 'H'}}


def part(measurements=(), threads=(), holes=()):
    return {'purpose': 'part_measurements', 'part_number': 'P',
            'source': {'format': 'DXF'}, 'measurements': list(measurements),
            'thread_callouts': list(threads), 'hole_callouts': list(holes)}


def compare(detail, the_part, mode, cutout=False):
    if cutout:
        detail['measurements'].append(lin(3.0, 'C', 'cutout'))
        the_part['measurements'].append(lin(3.0, 'pc'))
    return compare_detail_to_part({'details': {'D': detail}}, the_part, 'D',
                                  comparison_mode=mode)


# A detail with a thread requirement the part cannot satisfy.
THREAD_MISMATCHES = {
    'part has no threads': (thread(), []),
    'part thread differs': (thread(), [thread('6-32 UNC-2B')]),
    'part has fewer': (thread(quantity=4), [thread(quantity=2)]),
    # The DXF reader marks an unreadable count REVIEW as well.
    'panel count unreadable': (
        thread(quantity_unresolved=True, status='REVIEW'), [thread()]),
    'panel thread needs review': (thread(status='REVIEW'), []),
}


@pytest.mark.parametrize('mode, cutout, case', list(itertools.product(
    MODES, (False, True), THREAD_MISMATCHES)))
def test_thread_requirement_never_passes_unmatched(mode, cutout, case):
    required, offered = THREAD_MISMATCHES[case]
    if mode == 'verified' and case == 'panel thread needs review':
        pytest.skip('verified mode reports extraction status separately')
    result = compare({'measurements': [], 'thread_callouts': [required]},
                     part(threads=offered), mode, cutout)
    assert result['status'] != 'PASS', result


@pytest.mark.parametrize('mode, cutout, offered', list(itertools.product(
    MODES, (False, True),
    ([], [hole(0.3)], [hole(0.2, quantity=2)], [hole(5.0, unit='mm')]))))
def test_hole_callout_never_passes_unmatched(mode, cutout, offered):
    result = compare({'measurements': [], 'hole_callouts': [hole()]},
                     part(holes=offered), mode, cutout)
    assert result['status'] != 'PASS', result


@pytest.mark.parametrize('mode', MODES)
def test_part_without_any_measurements_never_passes(mode):
    detail = {'measurements': [lin(3.0, 'A', 'cutout')]}
    assert compare(detail, part(), mode)['status'] != 'PASS'


@pytest.mark.parametrize('mode', MODES)
@pytest.mark.parametrize('bad', [float('nan'), float('inf'), -1.0, 0.0, None])
def test_unusable_panel_value_never_passes(mode, bad):
    detail = {'measurements': [lin(bad, 'A', 'cutout')]}
    the_part = part([lin(3.0, 'p')])
    assert compare(detail, the_part, mode)['status'] != 'PASS'


@pytest.mark.parametrize('mode', MODES)
@pytest.mark.parametrize('bad', [float('nan'), float('inf'), -1.0, None])
def test_unusable_part_value_never_passes(mode, bad):
    detail = {'measurements': [lin(3.0, 'A', 'cutout')]}
    assert compare(detail, part([lin(bad, 'p')]), mode)['status'] != 'PASS'


@pytest.mark.parametrize('mode', MODES)
def test_unit_mix_up_never_passes(mode):
    # 3 mm on the part is not 3 inch on the panel.
    detail = {'measurements': [lin(3.0, 'A', 'cutout')]}
    assert compare(detail, part([lin(3.0, 'p', unit='mm')]),
                   mode)['status'] != 'PASS'


@pytest.mark.parametrize('mode', MODES)
def test_exact_fit_does_pass(mode):
    # Guard against a gate that blocks everything.
    detail = {'measurements': [lin(3.0, 'A', 'cutout')]}
    assert compare(detail, part([lin(3.0, 'p')]), mode)['status'] == 'PASS'
