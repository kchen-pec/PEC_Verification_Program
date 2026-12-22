"""Property: a detail shown as PASS has a fitting part measurement for every requirement.

Checks the real compare_detail_to_part on cases generated around a known PASS
(swing-panel DETAIL C + the Trumeter counter with its 0.138 2X holes), using
the desktop app's settings: displayed_values, scope 'all' (detail_assignment_ui
compare_selected -> compare_all_details). Bounded random testing, not a proof.
See .claude/skills/verify-pass-soundness/SKILL.md.
"""

from copy import deepcopy
from pathlib import Path
import re

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from comparison.detail_part import compare_detail_to_part
from grouping.details import extract_detail_measurements
from input.dxf import extract_dxf
from input.part import load_part_json

FIXTURES = Path(__file__).parent / 'fixtures' / 'real_drawings'
INCH = 25.4
BAND = 0.254  # +/-0.01 in when the part prints no tolerance
_PANEL = extract_detail_measurements(extract_dxf(FIXTURES / 'swing-panel.dxf'))
_PART = load_part_json(
    FIXTURES / 'trumeter' / 'decisions.json',
    extraction_path=FIXTURES / 'trumeter' / 'extraction.json',
)


# ---- independent oracle, written from the fit rule, not from detail_part ----

def _mm(value, unit):
    return float(value) * {'inch': INCH, 'mm': 1.0}[unit]


def _is_cutout(item):
    return bool(re.search(r'\bcutout\b', str(item.get('feature') or ''), re.I)
                or re.search(r'\bCUTOUT\b', str(item.get('display_value') or ''), re.I))


def _allowed(part_item):
    nominal = _mm(part_item['value'], part_item['unit'])
    tolerance = part_item.get('tolerance') or {}
    if tolerance.get('unresolved'):
        return None
    if 'plus' in tolerance:
        unit = tolerance.get('unit') or part_item['unit']
        return nominal - _mm(abs(tolerance['minus']), unit), nominal + _mm(abs(tolerance['plus']), unit)
    if ' MIN' in str(part_item.get('display_value')):
        return nominal, nominal + BAND
    return nominal - BAND, nominal + BAND


def _fits(part_item, panel_item):
    allowed = _allowed(part_item)
    size = _mm(panel_item['value'], panel_item['unit'])
    return (part_item['category'] == panel_item['category'] and allowed is not None
            and allowed[0] - 1e-6 <= size <= allowed[1] + 1e-6)


def _every_unit_matched(required, offered):
    """Each required unit (quantity expanded) needs its own fitting part unit."""
    needs = [item for item in required for _ in range(item.get('quantity', 1))]
    supply = [item for item in offered for _ in range(item.get('quantity', 1))]
    owner = [None] * len(supply)

    def place(n, seen):
        for s, part_item in enumerate(supply):
            if s not in seen and _fits(part_item, needs[n]):
                seen.add(s)
                if owner[s] is None or place(owner[s], seen):
                    owner[s] = n
                    return True
        return False

    return all(place(n, set()) for n in range(len(needs)))


def _counts_agree(holes, drills, total):
    """Each cluster of holes and drills that fit each other has equal totals."""
    left = list(range(len(holes)))
    while left:
        cluster, used = [left.pop()], set()
        for h in cluster:  # grows while iterating
            used |= {d for d, drill in enumerate(drills) if _fits(drill, holes[h])}
            linked = [o for o in left if any(_fits(drills[d], holes[o]) for d in used)]
            cluster += linked
            left = [o for o in left if o not in linked]
        if used and total(drills[d].get('quantity', 1) for d in used) != sum(
                holes[h].get('quantity', 1) for h in cluster):
            return False
    return True


def _lengths_confirmed(required, offered):
    """Equal lengths need one PDF reading that carries the whole count."""
    lengths = [item for item in required if item['category'] == 'linear']
    for length in lengths:
        size = _mm(length['value'], length['unit'])
        count = sum(item.get('quantity', 1) for item in lengths
                    if abs(_mm(item['value'], item['unit']) - size) < 1e-9)
        if count > 1 and not any(_fits(p, length) and p.get('quantity', 1) >= count
                                 for p in offered):
            return False
    return True


UNREAD = ('invalid_measurements', 'unresolved_dimensions', 'unverified_measurements')


def pass_is_justified(detail, part):
    """Scope rules mirror detail_part: a labelled cutout narrows the requirement
    to the cutout; holes beside it must still be fitted by some part value."""
    panel_items = detail['measurements']
    cutouts = [item for item in panel_items if _is_cutout(item)]
    required = cutouts or panel_items
    offered = [item for item in part['measurements']
               if not re.search(r'\b(?:OVERALL|BODY|DEPTH|BEZEL|HOUSING|THICKNESS)\b',
                                str(item.get('feature') or ''), re.I)]
    if cutouts and any(_is_cutout(item) for item in offered):
        offered = [item for item in offered if _is_cutout(item) or item['category'] == 'diameter']
    side_holes = [item for item in panel_items if not _is_cutout(item)
                  and item['category'] == 'diameter'] if cutouts else []
    holes = [item for item in required if item['category'] == 'diameter'] + side_holes
    drills = [item for item in offered if item['category'] == 'diameter']
    # A size the app could not read was never compared: no PASS.
    unread = [item for section in UNREAD for item in detail.get(section, [])
              if not cutouts or _is_cutout(item) or item['category'] == 'diameter']
    return (not unread
            and _every_unit_matched(required, offered)
            and (part['source']['format'] != 'PDF' or _lengths_confirmed(required, offered))
            and all(any(_fits(p, hole) for p in offered) for hole in side_holes)
            and _counts_agree(holes, drills, max if part['source']['format'] == 'PDF' else sum))


# ---- generated cases around the known PASS ----

def _base_part():
    part = deepcopy(_PART)
    # Out of scope (see the skill): reviewed glyph-less cutout lines and
    # stacked-tolerance zeros found in unresolved readings.
    part['review_decisions'] = {}
    part['unresolved_dimensions'] = []
    part['measurements'].append(dict(
        id='holes-0.138', category='diameter', value=0.138, unit='inch', quantity=2,
        feature='mounting hole', verified=True, tolerance=None, display_value='∅0.138',
        source=dict(part['measurements'][0]['source'], handle=None)))
    return part


nudge = st.sampled_from([0] * 12 + [-0.012, -0.011, -0.01, -0.009, 0.009, 0.01, 0.011, 0.012, 0.03])
quantity = st.sampled_from([1, 1, 2, 3])


@st.composite
def cases(draw):
    detail = deepcopy(_PANEL['details']['DETAIL C'])
    for item in detail['measurements']:
        item['value'] = round(item['value'] + draw(nudge), 4)
        if item['category'] == 'diameter':
            item['quantity'] = draw(quantity)
        if draw(st.booleans()) and draw(st.booleans()):
            item['value'], item['unit'] = round(item['value'] * INCH, 3), 'mm'
    if draw(st.sampled_from([False] * 9 + [True])):
        index = draw(st.integers(0, len(detail['measurements']) - 1))
        detail[draw(st.sampled_from(UNREAD))] = [detail['measurements'].pop(index)]
    part = _base_part()
    for item in part['measurements']:
        item['value'] = round(item['value'] + draw(nudge), 4)
        item['quantity'] = draw(quantity) if item['category'] == 'diameter' else draw(st.sampled_from([1, 1, 2]))
        style = draw(st.sampled_from(['band'] * 5 + ['tolerance', 'min', 'unresolved']))
        if style == 'tolerance':
            item['tolerance'] = dict(plus=draw(st.sampled_from([0.0, 0.1, 0.4])),
                                     minus=draw(st.sampled_from([0.0, 0.1])), unit='mm')
        elif style == 'min':
            item['display_value'] = f"{item['display_value']} MIN"
        elif style == 'unresolved':
            item['tolerance'] = dict(unresolved=True)
        if draw(st.booleans()) and draw(st.booleans()):
            item['value'], item['unit'] = round(item['value'] * INCH, 3), 'mm'
    keep = draw(st.lists(st.booleans(), min_size=len(part['measurements']),
                         max_size=len(part['measurements'])))
    if not all(keep) and draw(st.booleans()) and draw(st.booleans()):
        part['measurements'] = [m for m, k in zip(part['measurements'], keep) if k]
    return Case((dict(_PANEL, details={'DETAIL C': detail}), part))


def _describe(detail, part):
    def row(item):
        extra = ' '.join(str(item[k]) for k in ('feature', 'tolerance') if item.get(k))
        text = ' MIN' if ' MIN' in str(item.get('display_value')) else ''
        return f"  {item['category']} {item['value']} {item.get('unit')} x{item.get('quantity', 1)}{text} {extra}"
    return '\n'.join(['panel DETAIL C:', *map(row, detail['measurements']),
                      'part:', *map(row, part['measurements'])])


class Case(tuple):
    """(panel, part); prints only the measurements, not the whole 100 kB panel."""

    def __repr__(self):
        return '\n' + _describe(self[0]['details']['DETAIL C'], self[1])


@pytest.mark.parametrize('labelled', [True, False])
def test_report_scope_never_passes_an_unmatched_size(labelled):
    """Imported report rows use scope 'cutout_diameter' (compare_report_part)."""
    seen = {'PASS': 0, 'other': 0}

    @settings(max_examples=700, derandomize=True, database=None, deadline=None,
              suppress_health_check=[HealthCheck.too_slow])
    @given(cases())
    def check(case):
        panel, part = case
        detail = panel['details']['DETAIL C']
        if not labelled:
            # Keep only the opening and holes: the part never prints the spacing.
            detail['measurements'] = [
                m for m in detail['measurements']
                if _is_cutout(m) or m['category'] == 'diameter']
            for item in [m for s in ('measurements', *UNREAD) for m in detail.get(s, [])]:
                item['feature'] = None
                item['display_value'] = str(item['value'])
        status = compare_detail_to_part(
            panel, part, 'DETAIL C', comparison_mode='displayed_values',
            comparison_scope='cutout_diameter')['status']
        seen['PASS' if status == 'PASS' else 'other'] += 1
        if status == 'PASS':
            assert pass_is_justified(detail, part), 'PASS with an unmatched panel size'

    check()
    assert min(seen.values()) >= 0.02 * sum(seen.values()), seen


def test_known_pass_is_still_pass():
    panel, part = dict(_PANEL), _base_part()
    assert compare_detail_to_part(panel, part, 'DETAIL C', comparison_mode='displayed_values')['status'] == 'PASS'
    assert pass_is_justified(panel['details']['DETAIL C'], part)


def _holes(panel_count, part_count, *, cutout, source='DXF', repeats=1):
    def item(category, value, quantity=1, **extra):
        return dict(category=category, value=value, unit='mm', quantity=quantity,
                    verified=True, **extra)

    cut = [item('linear', 92, feature='CUTOUT width')] if cutout else []
    panel = {'details': {'A': {'measurements': cut + [item('diameter', 5, panel_count)]}}}
    part = dict(purpose='part_measurements', part_number='X', source={'format': source},
                coverage_confirmed=True,
                measurements=cut + [item('diameter', 5, part_count) for _ in range(repeats)])
    return compare_detail_to_part(panel, part, 'A', comparison_mode='displayed_values')['status']


@pytest.mark.parametrize('cutout', [True, False])
def test_pass_requires_equal_hole_counts(cutout):
    assert _holes(4, 4, cutout=cutout) == 'PASS'
    assert _holes(1, 4, cutout=cutout) == 'REVIEW'
    assert _holes(4, 1, cutout=cutout) != 'PASS'


def test_repeated_pdf_callout_is_one_hole():
    # "0.20" printed over "(5.1)", or the same hole in two views.
    assert _holes(1, 1, cutout=False, source='PDF', repeats=2) == 'PASS'
    assert _holes(1, 4, cutout=False, source='PDF', repeats=2) == 'REVIEW'


@pytest.mark.parametrize('source, readings, expected', [
    ('PDF', [(45, 1), (45, 1), (60, 1)], 'REVIEW'),  # width printed twice
    ('PDF', [(45, 2)], 'PASS'),  # "45 SQ", or quantity set in the PDF review
    ('DXF', [(45, 1), (45, 1)], 'PASS'),  # CAD lists each side once
])
def test_repeated_pdf_length_is_not_a_square_cutout(source, readings, expected):
    def side(value, quantity=1):
        return dict(category='linear', value=value, unit='mm', quantity=quantity,
                    verified=True, feature='cutout')

    panel = {'details': {'A': {'measurements': [side(45), side(45)]}}}
    part = dict(purpose='part_measurements', part_number='X', source={'format': source},
                coverage_confirmed=True, measurements=[side(*r) for r in readings])
    report = compare_detail_to_part(panel, part, 'A', comparison_mode='displayed_values')
    assert report['status'] == expected
    assert pass_is_justified(panel['details']['A'], part) == (expected == 'PASS')


def test_pass_requires_a_fitting_part_measurement_for_every_requirement():
    seen = {'PASS': 0, 'other': 0}

    @settings(max_examples=1500, derandomize=True, database=None, deadline=None,
              suppress_health_check=[HealthCheck.too_slow])
    @given(cases())
    def check(case):
        panel, part = case
        status = compare_detail_to_part(panel, part, 'DETAIL C', comparison_mode='displayed_values')['status']
        seen['PASS' if status == 'PASS' else 'other'] += 1
        if status == 'PASS':
            assert pass_is_justified(panel['details']['DETAIL C'], part), (
                'PASS without a fitting part measurement for every requirement')

    check()
    # A property that never sees PASS checks nothing.
    assert seen['PASS'] >= 0.05 * sum(seen.values()), seen
    assert seen['other'] >= 0.05 * sum(seen.values()), seen
