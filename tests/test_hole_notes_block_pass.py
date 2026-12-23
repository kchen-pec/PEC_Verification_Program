"""Threads and holes on a panel sheet must be matched or assigned before PASS."""

import ezdxf
import pytest

from comparison.component_assignment import compare_assigned_detail, suggest_assignments
from comparison.detail_part import compare_all_details
from grouping.details import extract_detail_measurements
from input.dxf import _thread_note, extract_dxf

SCOPE = 'cutout_diameter'


def panel(tmp_path, note=None, *, side_hole=False):
    drawing = ezdxf.new(setup=True)
    drawing.header['$INSUNITS'] = 1
    space = drawing.modelspace()
    space.add_lwpolyline([(0, 0), (10, 0), (10, 8), (0, 8)], close=True)
    space.add_text('DETAIL A', dxfattribs={'insert': (3, -1), 'height': 0.4})
    space.add_linear_dim(
        base=(0, 9), p1=(0, 8), p2=(10, 8), dimstyle='Standard',
        override={'dimdec': 2}, text='10.00 CUTOUT',
    ).render()
    if side_hole:
        space.add_diameter_dim(
            center=(3, 3), radius=0.5, angle=45, dimstyle='Standard',
            override={'dimdec': 2},
        ).render()
    if note:
        space.add_text(note, dxfattribs={'insert': (2, 4), 'height': 0.3})
    path = tmp_path / 'panel.dxf'
    drawing.saveas(path)
    return extract_detail_measurements(extract_dxf(path))


def statuses(found, threads=(), assembly=False):
    part = {
        'purpose': 'part_measurements',
        'part_number': 'P',
        'measurements': [
            dict(category='linear', value=10, unit='inch', verified=True, id='1')
        ],
        'thread_callouts': [
            dict(thread=spec, quantity=count, status='RESOLVED')
            for spec, count in threads
        ],
    }
    every = compare_all_details(
        found, part, comparison_mode='displayed_values', comparison_scope=SCOPE
    )
    mapping = suggest_assignments(
        found, [dict(path='p', part=part, comparison=every)], comparison_scope=SCOPE
    )['DETAIL A']
    if assembly:
        mapping = {
            key: owner if key.startswith('measurements:') and owner else 'assembly'
            for key, owner in mapping.items()
        }
    assigned = compare_assigned_detail(
        found, 'DETAIL A', {'p': part}, mapping,
        comparison_scope=SCOPE, assignments_reviewed=False,
    )
    return every['results']['DETAIL A']['status'], assigned['status']


@pytest.mark.parametrize('note', [
    '10-32 UNF', 'M4 TAP', '(4) 10-32 UNF', '1/4-20 UNC-2B',
    'DRILL & TAP 10-32 UNC-2B THRU', '4X \u00d8.201 THRU',
])
def test_hole_note_the_part_lacks_never_passes(tmp_path, note):
    assert 'PASS' not in statuses(panel(tmp_path, note))


def test_dimensioned_hole_beside_a_cutout_never_passes(tmp_path):
    assert 'PASS' not in statuses(panel(tmp_path, side_hole=True))


def test_thread_the_part_has_passes(tmp_path):
    found = panel(tmp_path, '10-32 UNF')
    assert statuses(found, threads=[('10-32 UNF', 1)]) == ('PASS', 'PASS')


def test_note_the_user_moved_to_panel_layout_passes(tmp_path):
    assert statuses(panel(tmp_path, '10-32 UNF'), assembly=True)[1] == 'PASS'


@pytest.mark.parametrize('text, expected', [
    ('(4) 10-32 UNF', ('10-32 UNF', 4)),
    ('4X M4', ('M4', 4)),
    ('4X #10-32 UNF', ('#10-32 UNF', 4)),
    ('10-32 UNF TYP', ('10-32 UNF', None)),
    ('TAP 1/4-20 UNC-2B (4)', ('1/4-20 UNC-2B', None)),
    ('1-1/2-12 UNF', ('1-1/2-12 UNF', 1)),
    ('TAP 6 HOLES', ('TAP 6 HOLES', None)),
    ('UNCHANGED 2', None),
    ('TAPE 3', None),
])
def test_thread_note(text, expected):
    assert _thread_note(text) == expected
