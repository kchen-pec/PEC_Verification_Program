"""Restore reviewed component/layout assignments for the exact panel drawing."""

from pathlib import Path

from comparison.component_assignment import requirements
from input.pdf_dimensions import file_digest


def restore_assignments(report, panel_path, panel, part_paths):
    mappings = report.get('component_assignments', {})
    if not isinstance(mappings, dict):
        raise ValueError('Invalid component assignments')
    if not mappings:
        return {}
    if report.get('panel_sha256') != file_digest(panel_path):
        raise ValueError(
            'Assignments must come from a saved report for this exact panel drawing'
        )
    paths = {str(Path(path).resolve()): path for path in part_paths}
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
                restored[name][key] = paths[str(Path(owner).resolve())]
            else:
                raise ValueError(
                    f'Load the assigned part file before importing: {owner}'
                )
    return restored
