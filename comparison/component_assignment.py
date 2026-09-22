"""Reviewed ownership of requirements when one DETAIL contains several parts."""

from copy import deepcopy

from comparison.detail_part import compare_detail_to_part, summarize_detail_matches


SECTIONS = ('measurements', 'thread_callouts', 'hole_callouts',
            'unresolved_dimensions', 'invalid_measurements')


def requirement_id(section, item, index=None):
    handle = item.get('source', {}).get('handle')
    if not handle:
        if index is None:
            raise ValueError(f'{section} has no DXF handle')
        return f'{section}:unlocated:{index}'
    return f'{section}:{handle}'


def requirements(detail):
    """Return distinct, auditable requirements; never merge equal numeric values."""
    found = {}
    for section in SECTIONS:
        for index, item in enumerate(detail.get(section, [])):
            key = requirement_id(section, item, index)
            if key in found:
                raise ValueError(f'Duplicate requirement ID: {key}')
            found[key] = (section, item)
    return found


def compare_assigned_detail(panel, detail_name, parts, assignments, *, comparison_mode='displayed_values', comparison_scope='all'):
    """Compare each part only with requirements explicitly assigned to it.

    `parts` is keyed by stable part path/ID. `assignments` maps requirement IDs
    to those keys, `assembly`, or None. Assembly dimensions are panel-layout
    requirements, reviewed separately from part compatibility.
    """
    detail = panel['details'][detail_name]
    items = requirements(detail)
    unknown = set(assignments) - set(items)
    if unknown:
        raise ValueError(f'Stale/unknown requirement IDs: {sorted(unknown)}')
    invalid = set(assignments.values()) - set(parts) - {None, 'assembly'}
    if invalid:
        raise ValueError(f'Unknown part assignment: {sorted(invalid)}')
    unassigned = [key for key in items if assignments.get(key) is None]
    assembly = [key for key in items if assignments.get(key) == 'assembly']
    if comparison_scope == 'cutout_diameter':
        from comparison.compatibility_scope import panel_layout as collect_layout
        automatic_layout = collect_layout(detail, parts, assignments)
        layout_ids = {item['requirement_id'] for item in automatic_layout['requirements']}
        unassigned = [key for key in unassigned if key not in layout_ids]
    panel_layout = {
        'status': 'REVIEW' if assembly else 'NOT_APPLICABLE',
        'requirements': [dict(deepcopy(items[key][1]), requirement_id=key, section=items[key][0])
                         for key in assembly],
        'notes': ['Check spacing and offsets against the panel design; part drawings do not verify these requirements.']
                 if assembly else [],
    }
    results = {}
    for part_id, part in parts.items():
        scoped = deepcopy(detail)
        for section in SECTIONS + ('unverified_measurements',):
            if section == 'unverified_measurements':
                scoped[section] = [item for item in detail.get(section, [])
                                   if assignments.get(f"measurements:{item.get('source', {}).get('handle')}") in {part_id, None}]
            else:
                scoped[section] = [dict(deepcopy(item), _part_requirement=assignments.get(key) == part_id)
                                   for key, (kind, item) in items.items()
                                   if kind == section and assignments.get(key) in {part_id, None}]
        # Hole callouts are not compared numerically by detail_part yet.
        # Keep their ownership visible without allowing them to imply a pass.
        report = compare_detail_to_part({'details': {detail_name: scoped}}, part, detail_name,
                                        comparison_mode=comparison_mode, comparison_scope=comparison_scope)
        if items and not any(scoped[section] for section in SECTIONS):
            report['status'] = 'NOT_APPLICABLE'
            report['review_reasons'] = []
            report['quality_status'] = 'CLEAR'
            report['notes'].append('No part-compatibility requirements are assigned to this part.')
        report['ownership_pending'] = unassigned
        report['association_status'] = ('CONFIRMED' if any(owner == part_id for owner in assignments.values())
                                        else 'UNCONFIRMED')
        if unassigned:
            if comparison_mode != 'displayed_values':
                report['status'] = 'REVIEW'
            report['quality_status'] = 'REVIEW'
            report['geometry_verified'] = False
            report['review_reasons'].append(
                'Unassigned requirements remain in the part comparison until classified as part dimensions or panel layout')
        hole_count = len(scoped['hole_callouts'])
        if report and hole_count:
            if comparison_mode != 'displayed_values':
                report['status'] = 'REVIEW'
            report['quality_status'] = 'REVIEW'
            report['geometry_verified'] = False
            report['review_reasons'].append(f'{hole_count} assigned hole callout(s) need feature comparison')
        results[part_id] = report
    active_parts = {owner for owner in assignments.values() if owner in parts}
    statuses = [result['status'] for part_id, result in results.items()
                if result and part_id in active_parts]
    status = ('REVIEW' if unassigned or not statuses or 'REVIEW' in statuses
              else 'FAIL' if 'FAIL' in statuses else 'PASS')
    # With reviewed ownership, every participating part must satisfy its scope.
    # Without ownership, a single part must satisfy the entire detail: never
    # combine partial matches from unrelated candidate parts to imply a pass.
    requirements_satisfied = (
        all(results[part_id]['requirements_satisfied'] for part_id in active_parts)
        if active_parts else any(report['requirements_satisfied'] for report in results.values())
    )
    if comparison_mode == 'displayed_values':
        status = summarize_detail_matches(results.values(), requirements_satisfied=requirements_satisfied)
    if items and len(assembly) == len(items):
        status = 'NOT_APPLICABLE'
    if comparison_scope == 'cutout_diameter':
        panel_layout = automatic_layout
    return {'detail': detail_name, 'status': status, 'parts': results,
            'part_compatibility': status,
            'panel_layout': panel_layout,
            'overall_status': 'REVIEW' if panel_layout['requirements'] else status,
            'requirements_satisfied': requirements_satisfied,
            'quality_status': 'REVIEW' if unassigned or any(
                report['quality_status'] == 'REVIEW' for report in results.values()) else 'CLEAR',
            'unassigned': unassigned, 'assembly_interface': assembly,
            'assignments': dict(assignments)}
