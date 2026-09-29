"""Conservative displayed-value parsing for exploded detail annotations."""

import re

NUMBER = r'(?:\d+(?:\.\d+)?|\.\d+)'
VALUE = re.compile(
    rf'(?:(?P<prefix>[Ø∅⌀R])\s*)?(?P<number>{NUMBER})(?:\s*(?P<suffix>DIA\.?|DIAMETER|R))?(?:\s*TYP\.?)?',
    re.I,
)
THREAD = re.compile(
    r'(?:#\s*)?(\d+-\d+\s*(?:UNC|UNF)(?:\s*-\s*\d[AB])?|\d+-\d+\s+TAPPED\s+HOLE)',
    re.I,
)
QUANTITY = re.compile(r"(\d+)\s*(?:HOLES?|PLACES|PLCS?\.?['’]?S?)", re.I)


def cutout_annotations(records, assigned_labels=None):
    """Mark explicit CUTOUT text, including a separate adjacent text entity.

    Only a unique nearest numeric annotation is associated with each label.
    Bounds and text heights are drawing units, so this works across scales.
    """
    marked = {
        r['source']['handle']
        for r in records
        if re.search(r'\bCUTOUT\b', r['text'], re.I)
        and VALUE.fullmatch(
            re.sub(r'\bCUTOUT\b', '', r['text'], flags=re.I).strip()
        )
    }
    for label in records:
        if label['text'].strip().upper() != 'CUTOUT' or not label.get(
            'visual_bbox'
        ):
            continue
        a = label['visual_bbox']
        candidates = []
        for record in records:
            if not VALUE.fullmatch(record['text'].strip()) or not record.get(
                'visual_bbox'
            ):
                continue
            b = record['visual_bbox']
            dx = max(a['x0'] - b['x1'], b['x0'] - a['x1'], 0)
            dy = max(a['y0'] - b['y1'], b['y0'] - a['y1'], 0)
            height = max(
                label.get('height', 0),
                record.get('height', 0),
                a['y1'] - a['y0'],
            )
            if height > 0 and (
                (dx == 0 and dy <= height) or (dy == 0 and dx <= height)
            ):
                candidates.append(
                    ((dx + dy) / height, record['source']['handle'])
                )
        candidates.sort()
        if candidates and (
            len(candidates) == 1 or candidates[1][0] - candidates[0][0] > 0.1
        ):
            marked.add(candidates[0][1])
            if assigned_labels is not None:
                assigned_labels.add(label['source']['handle'])
    return marked


def parse_annotations(records, unit):
    measurements, threads, unresolved = [], [], []
    consumed = set()
    cutouts = cutout_annotations(records, consumed)
    for record in records:
        if (
            record['source']['handle'] not in consumed
            and record['text'].strip().upper() == 'CUTOUT'
        ):
            unresolved.append(
                {
                    'category': 'annotation',
                    'feature': 'cutout',
                    'display_value': 'CUTOUT',
                    'value': None,
                    'verified': False,
                    'source': record['source'],
                    'reason': 'CUTOUT label has no unique nearby measurement',
                }
            )
            continue
        text = record['text'].strip()
        value = VALUE.fullmatch(
            re.sub(r'\bCUTOUT\b', '', text, flags=re.I).strip()
        )
        thread = THREAD.fullmatch(text)
        if not value and not thread:
            continue
        quantity = 1
        box = record.get('visual_bbox')
        if box and (thread or (value and (value['prefix'] or value['suffix']))):
            nearby = []
            for other in records:
                match = QUANTITY.fullmatch(other['text'].strip())
                bounds = other.get('visual_bbox')
                if not match or not bounds:
                    continue
                gap = box['y0'] - bounds['y1']
                if (
                    -0.3 <= gap <= 2 * record.get('height', 0.6)
                    and bounds['x0'] < box['x1']
                    and bounds['x1'] > box['x0']
                ):
                    nearby.append((abs(gap), other, int(match[1])))
            if nearby:
                _, other, quantity = min(nearby, key=lambda x: x[0])
                consumed.add(other['source']['handle'])
        source = dict(
            record['source'], type='DXF', extraction='displayed_annotation'
        )
        consumed.add(record['source']['handle'])
        if thread:
            threads.append(
                {
                    'thread': re.sub(r'\s+', '', thread[1]).upper(),
                    'quantity': quantity,
                    'status': 'REVIEW',
                    'source': source,
                }
            )
        else:
            marker = ((value['prefix'] or '') + (value['suffix'] or '')).upper()
            category = (
                'radius'
                if marker == 'R'
                else ('diameter' if marker else 'linear')
            )
            measurements.append(
                {
                    'category': category,
                    'feature': 'cutout'
                    if record['source']['handle'] in cutouts
                    else None,
                    'value': float(value['number']),
                    'display_value': text,
                    'calculated_value': None,
                    'display_matches_calculated': None,
                    'unit': unit,
                    'quantity': quantity,
                    'verified': False,
                    'source': source,
                    'reason': 'Displayed annotation parsed; geometry association and units require review',
                }
            )
    for record in records:
        if record['source']['handle'] not in consumed and re.search(
            r'\d', record['text']
        ):
            unresolved.append(
                {
                    'category': 'annotation',
                    'display_value': record['text'],
                    'value': None,
                    'verified': False,
                    'source': record['source'],
                    'reason': 'Unsupported or ambiguous engineering annotation',
                }
            )
    return measurements, threads, unresolved
