"""Loaded parts are compared through compare_record only.

The import, assigned-detail and manual-correction paths each had their own copy
of the report rules, and the correction path once skipped them by calling
compare_all_details. compare_record picks the rules from the record itself.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {'venv', '.venv', 'build', 'dist', 'tests', 'artifacts'}
BENEATH = {
    'compare_report_part', 'compare_all_details', 'compare_detail_to_part',
    'compare_assigned_detail',
}
# File: (what it may use, why it can never hold an imported report part).
MAY_USE = {
    'comparison/detail_part.py': (BENEATH, 'defines the plain comparison'),
    'comparison/report_verification.py': (BENEATH, 'defines compare_record'),
    'comparison/component_assignment.py': (
        {'compare_detail_to_part', 'compare_assigned_detail'},
        'compares assigned parts; report rows are kept out by desktop_app'),
    'desktop_app.py': (
        {'compare_assigned_detail'},
        'Assign Detail Components, which is off for imported reports'),
    'comparison/component_cross_reference.py': (
        {'compare_all_details'}, 'part DXFs picked by hand'),
    'comparison/bom_auto_compare.py': (
        {'compare_all_details'}, 'PDFs found from a BOM'),
    'pipeline/cli.py': (
        {'compare_all_details', 'compare_detail_to_part'}, 'part JSON files'),
}


def names_used(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            yield node.id
        elif isinstance(node, ast.Attribute):
            yield node.attr
        elif isinstance(node, (ast.alias, ast.FunctionDef)):
            yield node.name.rpartition('.')[2]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value  # getattr(module, 'compare_all_details')


def test_only_compare_record_decides_how_a_loaded_part_is_compared():
    checked = set()
    for path in ROOT.rglob('*.py'):
        name = path.relative_to(ROOT).as_posix()
        top = name.split('/')[0]
        if top in SKIP or top.startswith('.'):
            continue
        checked.add(name)
        used = BENEATH & set(names_used(ast.parse(path.read_text('utf-8'))))
        extra = used - MAY_USE.get(name, (set(),))[0]
        assert not extra, (
            f'{name} uses {sorted(extra)}: call compare_record from '
            'comparison/report_verification.py, which applies the report rules'
        )
    assert {'detail_assignment_ui.py', *MAY_USE} <= checked
