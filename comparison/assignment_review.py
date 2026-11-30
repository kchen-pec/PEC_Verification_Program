"""Restore reviewed component/layout assignments for the exact panel drawings."""

from pathlib import Path

from comparison.component_assignment import requirements
from input.panels import panel_digest
from input.pdf_dimensions import file_digest


def restore_assignments(report, panel_path, panel, part_paths):
    mappings = report.get('component_assignments', {})
    if not isinstance(mappings, dict):
        raise ValueError('Invalid component assignments')
    if not mappings:
        return {}
    if report.get('panel_sha256') != panel_digest(panel_path):
        raise ValueError(
            'Assignments must come from a saved report for this exact panel drawing'
        )
    paths = {str(Path(path).resolve()): path for path in part_paths}
    saved_hashes = report.get('assignment_part_sha256', {})
    if not isinstance(saved_hashes, dict) or any(
        not isinstance(path, str) or not isinstance(digest, str)
        for path, digest in saved_hashes.items()
    ):
        raise ValueError('Invalid assignment part fingerprints')
    hashes = {str(Path(path).resolve()): digest for path, digest in saved_hashes.items()}
    checked = set()
    restored = {}
    for name, mapping in mappings.items():
        if name not in panel['details'] or not isinstance(mapping, dict):
            raise ValueError(f'Unknown detail in assignments: {name}')
        if set(mapping) - set(requirements(panel['details'][name])):
            raise ValueError(f'Assignment requirements changed in {name}')
        restored[name] = {}
        for key, owner in mapping.items():
            if owner in (None, 'assembly'):
                restored[name][key] = owner
            elif isinstance(owner, str) and str(Path(owner).resolve()) in paths:
                path = str(Path(owner).resolve())
                if path not in checked:
                    try:
                        if not hashes.get(path) or file_digest(path) != hashes[path]:
                            raise ValueError(f'Assigned part changed or has no saved fingerprint; review component assignments again: {owner}')
                    except OSError as error:
                        raise ValueError(f'Assigned part unavailable; review component assignments again: {owner}') from error
                    checked.add(path)
                restored[name][key] = paths[path]
            else:
                raise ValueError(
                    f'Load the assigned part file before importing: {owner}'
                )
    return restored
