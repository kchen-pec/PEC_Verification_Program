"""A detail's matched evidence from every loaded part drawing."""

from copy import deepcopy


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
                identity = (result['path'], section, tuple(row['key']))
                if identity in seen:
                    continue
                seen.add(identity)
                combined[section].append({
                    **deepcopy(row),
                    'part_number': result['part']['part_number'],
                    'part_file': result['path'],
                    'association_status': detail.get('association_status', 'UNCONFIRMED'),
                })
    for rows in combined.values():
        rows.sort(key=lambda row: (str(row['key']), row['part_number'], row['part_file']))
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
        detail = result.get('comparison', {}).get('results', {}).get(detail_name)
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
                matched = sum(row['count'] for row in detail.get('matched', {}).get(section, [])
                              if tuple(row['key']) == key)
                missing = sum(row['count'] for row in detail.get('missing_from_part', {}).get(section, [])
                              if tuple(row['key']) == key)
                totals[section][key] = max(totals[section].get(key, 0), matched + missing)
                best_matches[section][key] = max(best_matches[section].get(key, 0), matched)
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
