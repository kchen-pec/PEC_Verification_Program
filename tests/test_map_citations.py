"""Every `path.py:name` cited in map/ still exists in that file."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CITED = re.compile(r'`([\w./-]+\.py)(?::(\w+))?`')


def defined_names(path):
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
    return names


def problems(root):
    found, names = [], {}
    for card in sorted((root / 'map').rglob('*.md')):
        if '_templates' in card.parts:
            continue
        for file, name in CITED.findall(card.read_text(encoding='utf-8')):
            path = root / file
            # Tool scripts are named from map/.
            if not path.is_file() and not (root / 'map' / file).is_file():
                found.append(f'{card.name}: no file {file}')
            elif name and name not in names.setdefault(
                file, defined_names(path)
            ):
                found.append(f'{card.name}: no {name} in {file}')
    return found


def test_map_cites_code_that_exists():
    assert len(list((ROOT / 'map').rglob('*.md'))) > 25
    assert problems(ROOT) == []


def test_a_renamed_function_is_noticed(tmp_path):
    (tmp_path / 'map').mkdir()
    (tmp_path / 'a.py').write_text('def new(): pass\n', encoding='utf-8')
    (tmp_path / 'map' / 'card.md').write_text(
        '`a.py:new` `a.py:old` `gone.py`', encoding='utf-8'
    )
    assert problems(tmp_path) == [
        'card.md: no old in a.py', 'card.md: no file gone.py'
    ]
