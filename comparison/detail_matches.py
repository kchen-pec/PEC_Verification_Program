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
