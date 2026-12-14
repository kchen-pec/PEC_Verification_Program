"""Explicit, auditable corrections to in-memory measurement evidence."""

from copy import deepcopy
from datetime import datetime, timezone

from comparison.detail_part import measurement_key, _quantity


def correct_measurement(
    document, section, index, changes, *, reason, confirmed
):
    if (
        confirmed is not True
        or not isinstance(reason, str)
        or not reason.strip()
    ):
        raise ValueError('Confirm the source and provide a correction reason')
    if section not in {
        'measurements',
        'unresolved_dimensions',
        'invalid_measurements',
        'unverified_measurements',
    }:
        raise ValueError('Choose a numeric measurement to correct')
    if (
        type(index) is not int
        or index < 0
        or index >= len(document.get(section, []))
    ):
        raise ValueError('The selected measurement no longer exists')
    if set(changes) - {'value', 'unit', 'category', 'quantity', 'feature'}:
        raise ValueError('Unsupported correction field')
    corrected = deepcopy(document)
    original = corrected[section][index]
    if original.get('category') in {'thread', 'detail_selection'}:
        raise ValueError('This item requires a different review operation')
    item = dict(deepcopy(original), **changes)
    if (
        item.get('category') not in {'linear', 'diameter', 'radius', 'angle'}
        or item.get('unit') is None
    ):
        raise ValueError('Choose a valid measurement type and unit')
    measurement_key(item)
    if original.get('quantity_unresolved') and 'quantity' not in changes:
        raise ValueError('Confirm the missing hole/place quantity before accepting this correction')
    item['quantity'] = _quantity(item.get('quantity', 1))
    if 'quantity' in changes and 'quantity_unresolved' in original:
        item['quantity_unresolved'] = False
    if not isinstance(item.get('feature'), str) or not item['feature'].strip():
        raise ValueError(
            'Enter the feature, such as cutout width or mounting-hole spacing'
        )
    audit = {
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'section': section,
        'index': index,
        'source': deepcopy(original.get('source', {})),
        'before': {key: original.get(key) for key in changes},
        'after': deepcopy(changes),
        'reason': reason.strip(),
        'confirmed': True,
    }
    item.setdefault('manual_corrections', []).append(audit)
    item.setdefault(
        'original_annotation',
        {
            key: original.get(key)
            for key in (
                'value',
                'unit',
                'category',
                'quantity',
                'display_value',
            )
        },
    )
    item.update(
        verified=True,
        status='RESOLVED',
        source_correction_confirmed=True,
        requires_source_confirmation=False,
        review_reasons=[],
        reason=None,
    )
    item.setdefault('source', {})['review'] = 'explicit_manual_correction'
    if section == 'measurements':
        corrected[section][index] = item
    else:
        corrected[section].pop(index)
        corrected.setdefault('measurements', []).append(item)
    handle = item.get('source', {}).get('handle')
    if handle and section == 'unverified_measurements':
        # Text-only dimensions are listed in both places; keep the corrected one.
        corrected['measurements'] = [
            other
            for other in corrected['measurements']
            if other is item or other.get('source', {}).get('handle') != handle
        ]
    if handle:
        corrected['unverified_measurements'] = [
            other
            for other in corrected.get('unverified_measurements', [])
            if other.get('source', {}).get('handle') != handle
        ]
    corrected.setdefault('manual_corrections', []).append(audit)
    return corrected
