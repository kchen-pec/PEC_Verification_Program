"""One unchecked thing anywhere in a panel detail must block a clean match.

This mistake came back many times, each time through a different list (hole
notes, threads, unread sizes, unlabelled openings). A new kind of panel item
belongs in LEFTOVERS.
"""

from copy import deepcopy

import pytest

from comparison.detail_part import compare_detail_to_part


def dim(value, category='diameter', **extra):
    return dict(
        dict(category=category, value=value, unit='inch', quantity=1,
             display_value=str(value), verified=True,
             source={'type': 'DXF', 'handle': str(value)}),
        **extra,
    )


LEFTOVERS = {
    'extra hole size': ('measurements', dim(0.77)),
    'extra unlabelled size': ('measurements', dim(7.7, 'linear')),
    'hole note': ('hole_callouts', dim(
        0.44, 'diameter_callout', display_value='0.44 THRU')),
    'mounting hole note': ('hole_callouts', dim(
        0.44, 'mounting_hole_diameter', display_value='0.44 MOUNTING HOLES')),
    'thread note': ('thread_callouts', {
        'thread': '10-32 UNF', 'quantity': 1, 'status': 'RESOLVED',
        'source': {'handle': 't'}}),
    'unread size': ('unresolved_dimensions', dim(None, display_value='?')),
    'suspicious size': ('invalid_measurements', dim(3.3)),
    'unverified hole': ('unverified_measurements', dim(0.55, verified=False)),
}
BASES = {
    'hole': [dim(0.88)],
    'cutout': [dim(5.0, 'linear', feature='cutout'), dim(0.88)],
}


def clean(items, scope, base):
    panel = {'details': {'A': items}}
    part = {'purpose': 'part_measurements', 'part_number': 'P',
            'measurements': deepcopy(BASES[base])}
    result = compare_detail_to_part(
        panel, part, 'A', comparison_mode='displayed_values',
        comparison_scope=scope,
    )
    return result['requirements_satisfied'] and not result.get('uncompared_sizes')


@pytest.mark.parametrize('scope', ['all', 'cutout_diameter'])
@pytest.mark.parametrize('base', BASES)
def test_the_starting_detail_is_a_clean_match(scope, base):
    assert clean({'measurements': deepcopy(BASES[base])}, scope, base)


@pytest.mark.parametrize('scope', ['all', 'cutout_diameter'])
@pytest.mark.parametrize('base', BASES)
@pytest.mark.parametrize('leftover', LEFTOVERS)
def test_one_unchecked_item_blocks_a_clean_match(leftover, base, scope):
    if leftover == 'extra unlabelled size' and base == 'cutout':
        pytest.skip('spacing beside a labelled CUTOUT is set aside on purpose')
    section, item = LEFTOVERS[leftover]
    items = {'measurements': deepcopy(BASES[base])}
    items.setdefault(section, []).append(deepcopy(item))
    assert not clean(items, scope, base)
