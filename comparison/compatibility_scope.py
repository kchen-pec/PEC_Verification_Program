"""Separate mounting requirements from panel-designed layout dimensions."""

from copy import deepcopy
import re

from parsing.pdf_dimensions import CUTOUT

_SIZES = frozenset({
    'linear', 'aligned', 'ordinate', 'diameter', 'radius',
    'angle', 'angular', 'angular_3_point',
})
# Every kind of panel item the comparison has a rule for. Anything else on a
# detail blocks a clean match, so a new kind is never passed over in silence.
PANEL_ITEM_KINDS = {
    'measurements': _SIZES,
    'thread_callouts': frozenset({'thread'}),
    'hole_callouts': frozenset({
        'diameter_callout', 'mounting_hole_diameter', 'radius_callout',
    }),
    'unresolved_dimensions': _SIZES | {'annotation', 'detail_selection'},
    'invalid_measurements': _SIZES,
    'unverified_measurements': _SIZES,
}
SECTIONS = tuple(PANEL_ITEM_KINDS)
# Lists on a detail that describe the drawing or its review, not the panel.
_NOT_PANEL_ITEMS = {
    'candidate_labels',
    'label_sources',
    'screenshot_text_handles',
    'screenshot_entity_handles',
    'manual_corrections',
}


def unknown_kind(section, item):
    kind = 'thread' if 'thread' in item else item.get('category')
    return kind not in PANEL_ITEM_KINDS[section]


def unknown_items(detail):
    """Name the panel items that no comparison rule covers."""
    names = []
    for section, items in detail.items():
        if section in PANEL_ITEM_KINDS:
            names += [
                f"{section}: {item.get('category')}"
                for item in items
                if unknown_kind(section, item)
            ]
        elif isinstance(items, list) and items and section not in _NOT_PANEL_ITEMS:
            names.append(section)
    return list(dict.fromkeys(names))


def cutout_requirement(item):
    return bool(
        CUTOUT.search(
            str(item.get('feature', ''))
            + ' '
            + str(item.get('display_value', ''))
        )
    )


def hole_requirement(item):
    """A round hole, which is never panel spacing."""
    return item.get('category') == 'diameter' or bool(
        re.search(r'[\u00d8\u2205\u2300]|%%c', str(item.get('display_value')), re.I)
    )


def core_requirement(item, *, cutout_only=False):
    # Thread and hole notes are holes the part must have, cutout or not.
    if 'thread' in item or item.get('category') in {
        'diameter_callout',
        'mounting_hole_diameter',
    }:
        return True
    return cutout_requirement(item) or (
        item.get('category') == 'diameter'
        and (not cutout_only or item.get('_part_requirement'))
    )


def spacing_feature(item):
    label = re.sub(
        r'[^a-z0-9]+', ' ', str(item.get('feature') or '').lower()
    ).strip()
    return (
        label
        if re.search(r'\b(?:spacing|pitch|centers|centres)\b', label)
        else None
    )


def scope_compatibility(detail, part):
    """Require cutouts/diameters and only spacing with corresponding feature labels."""
    detail, part = deepcopy(detail), deepcopy(part)
    cutout_only = any(
        cutout_requirement(item) for item in detail.get('measurements', [])
    )
    available = {
        spacing_feature(item)
        for item in part.get('measurements', [])
        + part.get('unresolved_dimensions', [])
    } - {None}
    # Exploded sheets list one hole note as both a measurement and a callout.
    measured = {
        item.get('source', {}).get('handle')
        for item in detail.get('measurements', [])
    } - {None}
    layout = []
    for section in SECTIONS:
        kept = []
        for index, item in enumerate(detail.get(section, [])):
            feature = spacing_feature(item)
            repeated = (
                section == 'hole_callouts'
                and item.get('source', {}).get('handle') in measured
            )
            if not repeated and (
                unknown_kind(section, item)
                or core_requirement(item, cutout_only=cutout_only)
                or (feature and feature in available)
            ):
                if feature and not core_requirement(
                    item, cutout_only=cutout_only
                ):
                    item['_comparison_feature'] = feature
                kept.append(item)
            elif section != 'unverified_measurements':
                layout.append(
                    dict(
                        item,
                        context_reason=(
                            'Additional diameter outside the labeled cutout; assign it to a part to compare it'
                            if cutout_only
                            and item.get('category') == 'diameter'
                            else 'Panel layout dimension'
                        ),
                        section=section,
                        requirement_id=f"{section}:{item.get('source', {}).get('handle') or 'unlocated:' + str(index)}",
                    )
                )
        detail[section] = kept
    for section in ('measurements', 'unresolved_dimensions'):
        for item in part.get(section, []):
            feature = spacing_feature(item)
            if feature and not core_requirement(item):
                item['_comparison_feature'] = feature
    return detail, part, layout


def panel_layout(detail, parts, assignments=None):
    """Collect layout once per detail, considering labels in every reference."""
    assignments = assignments or {}
    by_id = parts if isinstance(parts, dict) else {}
    sources = list(parts.values()) if by_id else parts
    references = {
        'measurements': [
            item for part in sources for item in part.get('measurements', [])
        ],
        'unresolved_dimensions': [
            item
            for part in sources
            for item in part.get('unresolved_dimensions', [])
        ],
    }
    _, _, automatic = scope_compatibility(detail, references)
    items = {item['requirement_id']: item for item in automatic}
    for section in SECTIONS:
        if section == 'unverified_measurements':
            continue
        for index, item in enumerate(detail.get(section, [])):
            key = f"{section}:{item.get('source', {}).get('handle') or 'unlocated:' + str(index)}"
            if assignments.get(key) == 'assembly':
                items[key] = dict(
                    deepcopy(item), section=section, requirement_id=key
                )
            elif assignments.get(key) in by_id:
                owner = by_id[assignments[key]]
                _, _, scoped_layout = scope_compatibility(
                    {section: [item]}, owner
                )
                if scoped_layout:
                    items[key] = dict(
                        deepcopy(item), section=section, requirement_id=key
                    )
                else:
                    items.pop(key, None)
    return {
        'status': 'REVIEW' if items else 'NOT_APPLICABLE',
        'requirements': list(items.values()),
        'notes': [
            'Panel spacing is separate unless the reference supplies the same spacing feature label.'
        ]
        if items
        else [],
    }
