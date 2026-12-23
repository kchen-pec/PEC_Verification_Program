"""Saved PDF readings are reused until a module in rules_fingerprint changes.

The module list is written by hand, so a new import could change what a PDF
reads as while old readings are still reused. Every project module imported by
a listed module must be listed too, or be named below with the reason it cannot
change a reading. This checks the list only, not the file-content keys.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANNOT_CHANGE_A_READING = {
    'comparison.bom_check_cache': 'builds the cache keys; it reads no drawing',
    'grouping.details': 'DXF part drawings only, not PDF readings',
    'input.dxf': 'DXF part drawings only, not PDF readings',
    'input.pdf_folder_index': 'where saved files live and how they are written',
    'output.pdf_review': 'applies review decisions after the reading is loaded',
    'output.serialization': 'atomic file writing',
}


def module_file(name):
    path = ROOT.joinpath(*name.split('.')).with_suffix('.py')
    return path if path.is_file() else None


def project_imports(name):
    for node in ast.walk(ast.parse(module_file(name).read_text('utf-8'))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module] + [
                f'{node.module}.{alias.name}' for alias in node.names
            ]
        else:
            continue
        yield from (found for found in names if module_file(found))


def extraction_list():
    source = (ROOT / 'comparison' / 'bom_check_cache.py').read_text('utf-8')
    function = next(
        node for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name == 'rules_fingerprint'
    )
    assigned = next(
        node for node in ast.walk(function)
        if isinstance(node, ast.Assign) and node.targets[0].id == 'modules'
    )
    return [item.value for item in assigned.value.elts]


def test_every_import_of_a_reading_module_is_accounted_for():
    listed = extraction_list()
    missing = {
        found: name
        for name in listed
        for found in project_imports(name)
        if found not in listed and found not in CANNOT_CHANGE_A_READING
    }
    assert not missing, '\n'.join(
        f'{found} (imported by {by}): add it to rules_fingerprint in '
        'comparison/bom_check_cache.py, or to CANNOT_CHANGE_A_READING here '
        'with the reason'
        for found, by in sorted(missing.items())
    )
