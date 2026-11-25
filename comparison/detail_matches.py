"""A detail's matched evidence from every loaded part drawing."""

from copy import deepcopy

from comparison.component_assignment import requirements
from comparison.detail_part import measurement_key, thread_key, _quantity


def related_to_detail(result, detail_name, assignments=None):
    """Keep reviewed links visible even when the selected part fails comparison."""
    comparison = result.get('comparison', {})
    # Excluded/conflicting sources can retain assignments without any checks.
    if detail_name not in comparison.get('results', {}):
        return False
    reviewed = comparison.get('reviewed_detail_assignment')
    if reviewed is not None:
        return detail_name in reviewed
    if 'source_details' in comparison:
        return detail_name in comparison['source_details']
    if result.get('error'):
        return bool((result.get('report_row', {}).get('component_type')
                     or result.get('report_row', {}).get('bom', {}).get('component_type'))
                    and comparison.get('results', {}).get(detail_name, {}).get('association_status') == 'TYPE_CANDIDATE')
    detail = comparison.get('results', {}).get(detail_name)
    if detail and detail.get('association_status') in {'PATTERN_CANDIDATE', 'TYPE_CANDIDATE', 'UNITS_CANDIDATE'}:
        return True
    if (
        'report_row' in result
        and detail
        and not detail.get('requirements_satisfied')
    ):
        evidence = any(detail.get('matched', {}).values()) or any(
            detail.get('pending_review', {}).values()
        )
        return evidence and not any(
            detail.get('missing_from_part', {}).values()
        )
    return bool(detail) and (
        detail.get('status') == 'PASS'
        or detail.get('requirements_satisfied')
        or any(detail.get('matched', {}).values())
        or any(detail.get('pending_review', {}).values())
        or detail.get('association_status') == 'CONFIRMED'
        or result['path'] in (assignments or {}).values()
    )


def combine_detail_matches(results, detail_name):
    """Keep counts per source, including alternative matches for one value."""
    combined = {'measurements': [], 'threads': []}
    seen = set()
    for result in results:
        if result.get('error'):
            continue
        detail = result['comparison']['results'].get(detail_name)
        if detail is None:
            continue
        for section in combined:
            for row in detail.get('matched', {}).get(section, []):
                report_row = result.get('report_row', {}).get('id')
                pdf_pages = result.get('comparison', {}).get('pdf_pages')
                identity = (
                    result['path'],
                    report_row,
                    repr(pdf_pages),
                    section,
                    tuple(row['key']),
                )
                if identity in seen:
                    continue
                seen.add(identity)
                combined[section].append(
                    {
                        **deepcopy(row),
                        'part_number': result['part']['part_number'],
                        'part_file': result['path'],
                        **(
                            {
                                'report_row_id': report_row,
                                'pdf_pages': pdf_pages,
                            }
                            if report_row is not None
                            else {}
                        ),
                        'association_status': detail.get(
                            'association_status', 'UNCONFIRMED'
                        ),
                    }
                )
    for rows in combined.values():
        rows.sort(
            key=lambda row: (
                str(row['key']),
                row['part_number'],
                row['part_file'],
            )
        )
    return combined


def combine_detail_missing(results, detail_name):
    """Show requirements not satisfied by any one candidate part.

    Counts are compared per part and the best single-part coverage is used.
    This removes repeated rows across candidate files without pooling partial
    matches from different parts.
    """
    combined = {'measurements': [], 'threads': []}
    totals = {section: {} for section in combined}
    best_matches = {section: {} for section in combined}
    examples = {section: {} for section in combined}
    for result in results:
        if result.get('error'):
            continue
        detail = (
            result.get('comparison', {}).get('results', {}).get(detail_name)
        )
        if detail is None:
            continue
        for section in combined:
            keys = set()
            for bucket in ('matched', 'missing_from_part'):
                rows = detail.get(bucket, {}).get(section, [])
                for row in rows:
                    key = tuple(row['key'])
                    keys.add(key)
                    examples[section].setdefault(key, deepcopy(row))
            for key in keys:
                matched = sum(
                    row['count']
                    for row in detail.get('matched', {}).get(section, [])
                    if tuple(row['key']) == key
                )
                missing = sum(
                    row['count']
                    for row in detail.get('missing_from_part', {}).get(
                        section, []
                    )
                    if tuple(row['key']) == key
                )
                totals[section][key] = max(
                    totals[section].get(key, 0), matched + missing
                )
                best_matches[section][key] = max(
                    best_matches[section].get(key, 0), matched
                )
    for section in combined:
        for key, required in totals[section].items():
            missing = max(0, required - best_matches[section].get(key, 0))
            if not missing:
                continue
            row = deepcopy(examples[section][key])
            row['count'] = missing
            combined[section].append(row)
        combined[section].sort(key=lambda row: str(row['key']))
    return combined


def combine_assigned_detail_missing(
    panel, detail_name, assignments, assignment_report
):
    """Show requirements missing from their assigned part, without pooling parts.

    Requirements with no owner remain visible as unresolved missing values. Items
    assigned to the panel assembly are excluded because they are not part
    requirements. Match counts are consumed per owner so one source occurrence
    cannot satisfy multiple requirements assigned to the same part.
    """
    combined = {'measurements': [], 'threads': []}
    detail = panel.get('details', {}).get(detail_name)
    if detail is None:
        return combined

    owner_reports = assignment_report.get('parts', {})
    used = {
        owner: {'measurements': {}, 'threads': {}} for owner in owner_reports
    }
    for requirement_id, (section, item) in requirements(detail).items():
        if section not in {'measurements', 'thread_callouts'}:
            continue
        owner = assignments.get(requirement_id)
        if owner == 'assembly':
            continue
        bucket = 'measurements' if section == 'measurements' else 'threads'
        try:
            if bucket == 'measurements':
                key = measurement_key(item)
                count = _quantity(item.get('quantity', 1))
                display_key = [
                    item['category'],
                    item['value'],
                    item.get('unit'),
                ]
            else:
                key = thread_key(item)
                count = 1
                display_key = None
        except (KeyError, TypeError, ValueError):
            continue

        # A scoped comparison can add a feature label to a spacing key. Reuse
        # that exact report key whenever the visible panel measurement matches.
        matched_row = None
        if bucket == 'measurements':
            for report in owner_reports.values():
                rows = report.get('matched', {}).get(bucket, []) + report.get(
                    'missing_from_part', {}
                ).get(bucket, [])
                matched_row = next(
                    (
                        row
                        for row in rows
                        if row.get('display_key') == display_key
                    ),
                    None,
                )
                if matched_row:
                    key = tuple(matched_row['key'])
                    break

        available = 0
        if owner in owner_reports:
            available = sum(
                row.get('count', 0)
                for row in owner_reports[owner]
                .get('matched', {})
                .get(bucket, [])
                if tuple(row.get('key', ())) == key
            )
        already_used = used.setdefault(
            owner, {'measurements': {}, 'threads': {}}
        )[bucket].get(key, 0)
        matched = min(count, max(0, available - already_used))
        used[owner][bucket][key] = already_used + matched
        missing = count - matched
        if not missing:
            continue

        row = {'key': list(key), 'count': missing}
        if bucket == 'measurements':
            row['display_key'] = display_key
            if item.get('display_value'):
                row['display_value'] = item['display_value']
            if matched_row and matched_row.get('feature'):
                row['feature'] = matched_row['feature']
            elif item.get('_comparison_feature'):
                row['feature'] = item['_comparison_feature']
        combined[bucket].append(row)

    for rows in combined.values():
        merged = {}
        for row in rows:
            identity = (tuple(row['key']), tuple(row.get('display_key', ())))
            if identity not in merged:
                merged[identity] = deepcopy(row)
            else:
                merged[identity]['count'] += row['count']
        rows[:] = sorted(merged.values(), key=lambda row: str(row['key']))
    return combined
