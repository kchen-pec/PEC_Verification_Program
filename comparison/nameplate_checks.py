"""Project-independent nameplate mounting rule, evaluated from native geometry."""

import math
import re

from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union

NAMEPLATE_REFERENCE = {
    'id': 'nameplate_holes_v2',
    'hole_diameter_inch': 0.22,
    'horizontal_rim_clearance_inch': 0.125,
    'vertical_center': 'height / 2',
    # Covers 2-decimal mm drafting (Ø5.59 mm = 0.22008 in), not wrong sizes.
    'rounding_allowance_inch': 0.001,
}
UNIT_INCH = {
    'inch': 1,
    'mm': 1 / 25.4,
    'cm': 1 / 2.54,
    'foot': 12,
    'm': 100 / 2.54,
}


def check_nameplate(bounds, holes, unit):
    """Check every supplied hole; absent/invalid evidence never passes."""
    result = {
        'reference': dict(NAMEPLATE_REFERENCE),
        'unit': unit,
        'bounds': list(bounds),
        'holes': [],
        'status': 'REVIEW',
        'next_action': 'Confirm drawing units, plate boundary and complete hole ownership.',
    }
    if unit not in UNIT_INCH:
        return dict(result, reason='Confirm drawing units before checking.')
    x0, y0, x1, y1 = bounds
    if not all(math.isfinite(v) for v in bounds) or x1 <= x0 or y1 <= y0:
        return dict(result, reason='Invalid plate boundary.')
    scale = UNIT_INCH[unit]
    clearance = NAMEPLATE_REFERENCE['horizontal_rim_clearance_inch']
    allowance = NAMEPLATE_REFERENCE['rounding_allowance_inch']
    for hole in holes:
        x, y, radius = hole['x'], hole['y'], hole['radius']
        if not all(math.isfinite(v) for v in (x, y, radius)) or radius <= 0:
            return dict(result, reason='Invalid hole geometry.')
        horizontal = min(x - x0, x1 - x) - radius
        vertical = y - y0
        fits = (
            x0 <= x - radius
            and x + radius <= x1
            and y0 <= y - radius
            and y + radius <= y1
        )
        passed = (
            fits
            and abs(2 * radius * scale - NAMEPLATE_REFERENCE['hole_diameter_inch']) <= allowance
            and abs(horizontal * scale - clearance) <= allowance
            and abs((vertical - (y1 - y0) / 2) * scale) <= allowance
        )
        result['holes'].append(
            dict(
                hole,
                diameter=2 * radius,
                expected_diameter=NAMEPLATE_REFERENCE['hole_diameter_inch'] / scale,
                horizontal_rim_clearance=horizontal,
                expected_horizontal_rim_clearance=clearance / scale,
                vertical_center=vertical,
                expected_vertical_center=(y1 - y0) / 2,
                status='PASS' if passed else 'FAIL',
            )
        )
    middle = (x0 + x1) / 2
    one_hole_each_end = (
        len(holes) == 2
        and sum(hole['x'] < middle for hole in holes) == 1
        and sum(hole['x'] > middle for hole in holes) == 1
    )
    result['status'] = (
        'FAIL'
        if any(h['status'] == 'FAIL' for h in result['holes'])
        or (holes and not one_hole_each_end)
        else 'PASS'
        if holes
        else 'REVIEW'
    )
    result['reason'] = (
        'Expected two holes, one near each end of the plate.'
        if holes and not one_hole_each_end
        else 'Geometry check only; plate identity and hole ownership require review.'
        if holes
        else 'No circular holes found; check missing or unsupported geometry.'
    )
    result['next_action'] = (
        'Inspect failed hole diameter, rim clearance and vertical position; correct the geometry.'
        if result['status'] == 'FAIL' else
        'Confirm plate identity and hole ownership separately.'
        if result['status'] == 'PASS' else
        'Locate missing circular holes or review unsupported geometry.'
    )
    return result


def find_nameplates(drawing, unit=None):
    """Offer rectangular outlines; only explicit nameplate evidence auto-selects."""
    candidates = []
    for layout in drawing.get('layouts', []):
        segments = []
        named = []
        circles = []
        for entity in layout.get('geometry', []):
            kind = entity['entity_type']
            points = []
            if kind == 'LINE':
                points = [entity['start'], entity['end']]
            elif kind in {'LWPOLYLINE', 'POLYLINE'} and entity.get('closed'):
                if any(p.get('bulge', 0) for p in entity['points']):
                    continue
                points = entity['points'] + entity['points'][:1]
            elif kind == 'CIRCLE':
                circles.append(
                    dict(
                        entity['center'],
                        radius=entity['radius'],
                        source=entity['source'],
                    )
                )
            for a, b in zip(points, points[1:]):
                line = LineString([(a['x'], a['y']), (b['x'], b['y'])])
                if line.length:
                    segments.append(line)
                    if re.search(
                        r'NAME[ _-]*PLATE',
                        entity['source'].get('layer', ''),
                        re.I,
                    ):
                        named.append(line)
        if not segments:
            continue
        for polygon in polygonize(unary_union(segments)):
            # Interiors belong to separate nested outlines, not a plate boundary.
            outline = Polygon(polygon.exterior)
            x0, y0, x1, y1 = outline.bounds
            if (
                outline.area <= 0
                or abs(outline.area - (x1 - x0) * (y1 - y0))
                > outline.area * 1e-9
            ):
                continue
            texts = [
                t['text']
                for t in layout.get('texts', [])
                if t.get('insert')
                and x0 <= t['insert']['x'] <= x1
                and y0 <= t['insert']['y'] <= y1
                and re.search(
                    r'\b(?:NAME\s*PLATE|NP[ -]?\d+)\b', t['text'], re.I
                )
            ]
            identified = bool(
                texts or any(outline.boundary.covers(line) for line in named)
            )
            holes = [
                c for c in circles if x0 <= c['x'] <= x1 and y0 <= c['y'] <= y1
            ]
            candidates.append(
                {
                    'layout': layout['name'],
                    'label': ', '.join(texts),
                    'identified': identified,
                    'check': check_nameplate(
                        outline.bounds, holes, unit or drawing['units']['name']
                    ),
                }
            )
            unsupported_holes = any(
                e['entity_type'] in {'ARC', 'ELLIPSE', 'SPLINE'}
                and e.get('visual_bbox')
                and max(x0, e['visual_bbox']['x0'])
                < min(x1, e['visual_bbox']['x1'])
                and max(y0, e['visual_bbox']['y0'])
                < min(y1, e['visual_bbox']['y1'])
                for e in layout.get('geometry', [])
            )
            if (
                drawing.get('recovered')
                or layout.get('block_references')
                or unsupported_holes
            ):
                candidates[-1]['check'].update(
                    status='REVIEW',
                    reason='Recovered drawing, block or curved geometry requires review; hole coverage is not established.',
                    next_action='Inspect recovered, block or curved geometry and confirm complete hole coverage.',
                )
    # Nested rectangular outlines make hole ownership uncertain.
    for candidate in candidates:
        check = candidate['check']
        for other in candidates:
            if other is candidate or other['layout'] != candidate['layout']:
                continue
            a, b = check['bounds'], other['check']['bounds']
            if max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(
                a[3], b[3]
            ):
                check.update(
                    status='REVIEW',
                    reason='Overlapping or nested outlines; confirm plate boundary and hole ownership.',
                    next_action='Choose the correct plate boundary and confirm hole ownership.',
                )
                break
    return candidates
