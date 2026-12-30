"""One unchecked thing anywhere in a panel detail must block a clean match.

This mistake came back many times, each time through a different list (hole
notes, threads, unread sizes, unlabelled openings). The sweep covers every
section and kind in PANEL_ITEM_KINDS, and a kind missing from there is refused
by the comparison itself, so a new kind of panel item needs no entry here.
"""

from copy import deepcopy

import pytest

from comparison.compatibility_scope import PANEL_ITEM_KINDS
from comparison.component_assignment import (
    compare_assigned_detail,
    suggest_assignments,
)
from comparison.detail_part import clean_match, compare_all_details


def dim(value, category='diameter', **extra):
    return dict(
        dict(category=category, value=value, unit='inch', quantity=1,
             display_value=str(value), verified=True,
             source={'type': 'DXF', 'handle': str(value)}),
        **extra,
    )


def leftover(section, kind):
    if kind == 'thread':
        return {'thread': '10-32 UNF', 'quantity': 1, 'status': 'RESOLVED',
                'source': {'handle': 't'}}
    if section == 'unresolved_dimensions':
        return dim(None, kind, display_value='?')
    unit = 'degree' if kind.startswith('ang') else 'inch'
    return dim(7.7, kind, unit=unit, verified=section != 'unverified_measurements')


BASES = {
    'hole': [dim(0.88)],
    'cutout': [dim(5.0, 'linear', feature='cutout'),
               dim(3.0, 'linear', feature='cutout'), dim(0.88)],
    'one side': [dim(5.0, 'linear', feature='cutout'), dim(0.88)],
}
SCOPES = ['all', 'cutout_diameter']


def on_purpose(section, kind, base, scope):
    """The leftovers that may stay beside a clean match, each by decision."""
    if kind == 'detail_selection':
        return True  # a note about the drawing region, not a panel item
    # Beside a labelled CUTOUT, sizes that are not holes are panel spacing.
    # With only one side labelled, a length may be the other side instead.
    # Hole notes stay in scope 'all', where any unmeasured note blocks.
    if base == 'one side' and not kind.startswith(('ang', 'radius')):
        return False
    return base != 'hole' and 'diameter' not in kind and kind != 'thread' and not (
        section == 'hole_callouts' and scope == 'all'
    )


def inputs(section=None, item=None, base='hole'):
    items = {'measurements': deepcopy(BASES[base])}
    if section:
        items.setdefault(section, []).append(deepcopy(item))
    part = {'purpose': 'part_measurements', 'part_number': 'P',
            'measurements': deepcopy(BASES[base])}
    return {'details': {'A': items}}, part


def compare(panel, part, scope):
    return compare_all_details(
        panel, part, comparison_mode='displayed_values', comparison_scope=scope
    )


def clean(section, item, scope, base):
    result = compare(*inputs(section, item, base), scope)
    assert clean_match(result['results']['A']) == (result['status'] == 'PASS')
    return result['status'] == 'PASS'


@pytest.mark.parametrize('scope', SCOPES)
@pytest.mark.parametrize('base', BASES)
def test_the_starting_detail_is_a_clean_match(scope, base):
    assert clean(None, None, scope, base)


@pytest.mark.parametrize('scope', SCOPES)
@pytest.mark.parametrize('base', BASES)
@pytest.mark.parametrize('section, kind', [
    (section, kind)
    for section, kinds in PANEL_ITEM_KINDS.items() for kind in sorted(kinds)
])
def test_one_unchecked_item_blocks_a_clean_match(section, kind, base, scope):
    assert clean(section, leftover(section, kind), scope, base) == on_purpose(
        section, kind, base, scope
    )


@pytest.mark.parametrize('scope', SCOPES)
@pytest.mark.parametrize('base', BASES)
@pytest.mark.parametrize('section', [*PANEL_ITEM_KINDS, 'slot_callouts'])
def test_a_kind_nobody_wrote_a_rule_for_blocks_a_clean_match(section, base, scope):
    item = dim(7.7, 'slot')
    assert not clean(section, item, scope, base)
    # Nor may the app's own ownership suggestions move it out of the way.
    panel, part = inputs(section, item, base)
    result = {'path': 'p', 'part': part, 'comparison': compare(panel, part, scope)}
    suggested = suggest_assignments(panel, [result], comparison_scope=scope)['A']
    report = compare_assigned_detail(
        panel, 'A', {'p': part}, suggested, comparison_scope=scope,
        assignments_reviewed=True,
    )
    assert report['status'] != 'PASS' and not report['requirements_satisfied']


def test_an_unlabelled_size_in_an_unusable_unit_blocks_a_clean_match():
    assert not clean(
        'measurements', dim(7.7, 'linear', unit='foot'), 'cutout_diameter', 'hole'
    )


@pytest.mark.parametrize('section, kind, part_kind', [
    ('hole_callouts', 'radius_callout', 'radius'),
    ('measurements', 'aligned', 'linear'),
    ('measurements', 'aligned', 'aligned'),
])
def test_an_unlabelled_size_the_part_has_does_not_block(section, kind, part_kind):
    panel, part = inputs(section, dim(0.25, kind))
    part['measurements'].append(dim(3.0, part_kind))
    assert compare(panel, part, 'cutout_diameter')['status'] == 'REVIEW'
    part['measurements'].append(dim(0.25, part_kind))
    assert compare(panel, part, 'cutout_diameter')['status'] == 'PASS'


@pytest.mark.parametrize('scope', SCOPES)
def test_a_size_a_person_leaves_unassigned_blocks(scope):
    panel, part = inputs('measurements', dim(7.7, 'linear'))
    owners = {'measurements:0.88': 'p', 'measurements:7.7': None}
    report = compare_assigned_detail(
        panel, 'A', {'p': part}, owners, comparison_scope=scope
    )
    assert report['status'] == 'REVIEW'
