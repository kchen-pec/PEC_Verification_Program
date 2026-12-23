"""Reviewed ownership of requirements when one DETAIL contains several parts."""

from copy import deepcopy

from comparison.detail_part import (
    clean_match,
    compare_detail_to_part,
    measurement_key,
    summarize_detail_matches,
    thread_key,
    _quantity,
)

SECTIONS = (
    'measurements',
    'thread_callouts',
    'hole_callouts',
    'unresolved_dimensions',
    'invalid_measurements',
)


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


def suggest_assignments(panel, results, *, comparison_scope='all'):
    """Suggest ownership from exact matches, leaving unsupported items unassigned.

    A source occurrence can satisfy only one requirement occurrence. If more
    than one part can supply a requirement, leave it unassigned for a person
    to review; never infer ownership from project or file order.
    """
    valid = [result for result in results if not result.get('error')]
    parts = {result['path']: result['part'] for result in valid}
    suggestions = {}
    for detail_name, detail in panel.get('details', {}).items():
        items = requirements(detail)
        mapping = {key: None for key in items}
        if comparison_scope == 'cutout_diameter':
            from comparison.compatibility_scope import hole_requirement, panel_layout

            layout = panel_layout(detail, parts)
            for item in layout.get('requirements', []):
                # Only a person may move a hole to Panel Layout.
                if item['requirement_id'] in mapping and not hole_requirement(item):
                    mapping[item['requirement_id']] = 'assembly'

        capacities = {}
        for result in valid:
            report = (
                result.get('comparison', {})
                .get('results', {})
                .get(detail_name, {})
            )
            path = result['path']
            for section in ('measurements', 'threads'):
                for row in report.get('matched', {}).get(section, []):
                    capacities[(path, section, tuple(row['key']))] = row.get(
                        'count', 0
                    )

        pending = []
        for requirement_id, (section, item) in items.items():
            if mapping[requirement_id] is not None:
                continue
            try:
                if section == 'measurements':
                    report_section, key = 'measurements', measurement_key(item)
                    amount = _quantity(item.get('quantity', 1))
                    if comparison_scope == 'cutout_diameter':
                        from comparison.compatibility_scope import spacing_feature

                        # Scoped reports key spacing rows by feature, e.g. 'linear:hole spacing'.
                        feature = spacing_feature(item)
                        scoped = feature and measurement_key(
                            dict(item, _comparison_feature=feature)
                        )
                        if scoped and any(
                            k[1:] == (report_section, scoped) for k in capacities
                        ):
                            key = scoped
                elif section == 'thread_callouts':
                    report_section, key, amount = 'threads', thread_key(item), 1
                else:
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            candidates = [
                path
                for path in parts
                if capacities.get((path, report_section, key), 0) >= amount
            ]
            if candidates:
                pending.append(
                    (
                        len(candidates),
                        requirement_id,
                        report_section,
                        key,
                        amount,
                        candidates,
                    )
                )

        # Requirements with fewer candidates are considered first so one
        # source occurrence cannot satisfy multiple panel occurrences.
        pending.sort(key=lambda row: (row[0], row[1]))
        for (
            _,
            requirement_id,
            section,
            key,
            amount,
            original_candidates,
        ) in pending:
            candidates = [
                path
                for path in original_candidates
                if capacities.get((path, section, key), 0) >= amount
            ]
            if len(candidates) != 1:
                continue
            chosen = candidates[0]
            mapping[requirement_id] = chosen
            capacities[(chosen, section, key)] -= amount
        suggestions[detail_name] = mapping
    return suggestions


def compare_assigned_detail(
    panel,
    detail_name,
    parts,
    assignments,
    *,
    comparison_mode='displayed_values',
    comparison_scope='all',
    assignments_reviewed=True,
):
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
        from comparison.compatibility_scope import hole_requirement
        from comparison.compatibility_scope import panel_layout as collect_layout

        automatic_layout = collect_layout(detail, parts, assignments)
        layout_ids = {
            item['requirement_id']
            for item in automatic_layout['requirements']
            if not hole_requirement(item)
        }
        unassigned = [key for key in unassigned if key not in layout_ids]
    panel_layout = {
        'status': 'REVIEW' if assembly else 'NOT_APPLICABLE',
        'requirements': [
            dict(
                deepcopy(items[key][1]),
                requirement_id=key,
                section=items[key][0],
            )
            for key in assembly
        ],
        'notes': [
            'Check spacing and offsets against the panel design; part drawings do not verify these requirements.'
        ]
        if assembly
        else [],
    }
    results = {}
    for part_id, part in parts.items():
        scoped = deepcopy(detail)
        for section in SECTIONS + ('unverified_measurements',):
            if section == 'unverified_measurements':
                scoped[section] = [
                    item
                    for item in detail.get(section, [])
                    if assignments.get(
                        f"measurements:{item.get('source', {}).get('handle')}"
                    )
                    in {part_id, None}
                ]
            else:
                scoped[section] = [
                    dict(
                        deepcopy(item),
                        _part_requirement=assignments.get(key) == part_id,
                    )
                    for key, (kind, item) in items.items()
                    if kind == section
                    and assignments.get(key) in {part_id, None}
                ]
        # Hole callouts are not compared numerically by detail_part yet.
        # Keep their ownership visible without allowing them to imply a pass.
        report = compare_detail_to_part(
            {'details': {detail_name: scoped}},
            part,
            detail_name,
            comparison_mode=comparison_mode,
            comparison_scope=comparison_scope,
        )
        if items and not any(scoped[section] for section in SECTIONS):
            report['status'] = 'NOT_APPLICABLE'
            report['review_reasons'] = []
            report['quality_status'] = 'CLEAR'
            report['notes'].append(
                'No part-compatibility requirements are assigned to this part.'
            )
        report['ownership_pending'] = unassigned
        report['association_status'] = (
            'CONFIRMED'
            if assignments_reviewed
            and any(owner == part_id for owner in assignments.values())
            else 'UNCONFIRMED'
        )
        if not assignments_reviewed:
            report['quality_status'] = 'REVIEW'
            report['geometry_verified'] = False
            report['review_reasons'].append(
                'Automatic ownership suggestions require review in Assign Detail Components; matching values do not establish component ownership'
            )
            # A suggestion never passes; MISSING and the like still show.
            if comparison_mode != 'displayed_values' or report['status'] == 'PASS':
                report['status'] = 'REVIEW'
            report['requirements_satisfied'] = False
        if unassigned:
            if comparison_mode != 'displayed_values':
                report['status'] = 'REVIEW'
            report['quality_status'] = 'REVIEW'
            report['geometry_verified'] = False
            report['review_reasons'].append(
                'Unassigned requirements remain in the part comparison until classified as part dimensions or panel layout'
            )
        hole_count = len(scoped['hole_callouts'])
        if report and hole_count:
            if comparison_mode != 'displayed_values':
                report['status'] = 'REVIEW'
            report['quality_status'] = 'REVIEW'
            report['geometry_verified'] = False
            report['review_reasons'].append(
                f'{hole_count} assigned hole callout(s) need feature comparison'
            )
        results[part_id] = report
    active_parts = {owner for owner in assignments.values() if owner in parts}
    statuses = [
        result['status']
        for part_id, result in results.items()
        if result and part_id in active_parts
    ]
    status = (
        'REVIEW'
        if unassigned or not statuses or 'REVIEW' in statuses
        else 'FAIL'
        if 'FAIL' in statuses
        else 'PASS'
    )
    # With reviewed ownership, every participating part must satisfy its scope.
    # Without ownership, a single part must satisfy the entire detail: never
    # combine partial matches from unrelated candidate parts to imply a pass.
    requirements_satisfied = assignments_reviewed and (
        all(clean_match(results[part_id]) for part_id in active_parts)
        if active_parts
        else any(clean_match(report) for report in results.values())
    )
    if comparison_mode == 'displayed_values':
        status = summarize_detail_matches(
            results.values(), requirements_satisfied=requirements_satisfied
        )
    if items and len(assembly) == len(items):
        status = 'NOT_APPLICABLE' if assignments_reviewed else 'REVIEW'
    if comparison_scope == 'cutout_diameter':
        panel_layout = automatic_layout
    return {
        'detail': detail_name,
        'status': status,
        'parts': results,
        'part_compatibility': status,
        'panel_layout': panel_layout,
        'overall_status': 'REVIEW' if panel_layout['requirements'] else status,
        'requirements_satisfied': requirements_satisfied,
        'quality_status': 'REVIEW'
        if unassigned
        or not assignments_reviewed
        or any(
            report['quality_status'] == 'REVIEW' for report in results.values()
        )
        else 'CLEAR',
        'unassigned': unassigned,
        'assembly_interface': assembly,
        'assignments': dict(assignments),
        'assignments_reviewed': assignments_reviewed,
    }
