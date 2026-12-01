"""Portable inch-based rules for native circular cutouts and mounting patterns."""

import math

from comparison.nameplate_checks import NAMEPLATE_REFERENCE, UNIT_INCH


DEFAULT_RULE = {
    'name': 'Mounting holes', 'diameter_inch': 0.22,
    'minimum_clearance_inch': 0.125, 'spacing_inch': None,
    'hole_count': 2,
    'tolerance_inch': NAMEPLATE_REFERENCE['rounding_allowance_inch'],
}


def validate_rule(rule):
    if not isinstance(rule, dict) or set(rule) != set(DEFAULT_RULE):
        raise ValueError('Rule must contain the supported geometry fields.')
    if not isinstance(rule['name'], str) or not rule['name'].strip():
        raise ValueError('Give the rule a name.')
    count = rule['hole_count']
    if type(count) is not int or count < 1:
        raise ValueError('Hole count must be a positive integer.')
    for key in ('diameter_inch', 'minimum_clearance_inch', 'spacing_inch', 'tolerance_inch'):
        value = rule[key]
        if value is None and key == 'spacing_inch':
            continue
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f'{key} must be a finite nonnegative number.')
    if rule['diameter_inch'] == 0:
        raise ValueError('Hole diameter must be positive.')
    if rule['spacing_inch'] is not None and (count != 2 or rule['spacing_inch'] == 0):
        raise ValueError('Center spacing requires exactly two holes and a positive distance.')
    return rule


def check_geometry(candidate, rule):
    validate_rule(rule)
    check = candidate['check']
    result = {'rule': dict(rule), 'status': 'REVIEW', 'checks': [],
              'next_action': 'Confirm units, outline identity and complete hole ownership.'}
    scale = UNIT_INCH.get(check['unit'])
    holes = check['holes']
    if not scale or check['status'] == 'REVIEW' or not holes:
        return result
    x0, y0, x1, y1 = check['bounds']
    tolerance = rule['tolerance_inch'] + 1e-6

    def record(feature, actual, expected, passed):
        result['checks'].append({'feature': feature, 'actual': actual,
                                 'expected': expected, 'status': 'PASS' if passed else 'FAIL'})

    record('Hole count', len(holes), rule['hole_count'], len(holes) == rule['hole_count'])
    for index, hole in enumerate(holes, 1):
        x, y, r = hole['x'], hole['y'], hole['radius']
        diameter = 2 * r * scale
        clearance = min(x - x0, x1 - x, y - y0, y1 - y) * scale - r * scale
        record(f'Hole {index} diameter (inch)', diameter, rule['diameter_inch'],
               abs(diameter - rule['diameter_inch']) <= tolerance)
        record(f'Hole {index} minimum rim clearance (inch)', clearance,
               rule['minimum_clearance_inch'], clearance >= 0 and clearance + tolerance >= rule['minimum_clearance_inch'])
    if rule['spacing_inch'] is not None:
        spacing = math.hypot(holes[0]['x'] - holes[1]['x'], holes[0]['y'] - holes[1]['y']) * scale if len(holes) == 2 else None
        record('Center spacing (inch)', spacing, rule['spacing_inch'],
               spacing is not None and abs(spacing - rule['spacing_inch']) <= tolerance)
    result['status'] = 'FAIL' if any(row['status'] == 'FAIL' for row in result['checks']) else 'PASS'
    result['next_action'] = ('Inspect failed dimensions and correct geometry or the applicable rule.'
                             if result['status'] == 'FAIL' else
                             'Values match; confirm outline identity and ownership separately.')
    return result
