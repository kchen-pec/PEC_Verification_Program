"""README and CLAUDE.md may only name files and buttons that exist."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {'venv', '.venv', 'build', 'dist', 'tests', 'artifacts'}


def read(name):
    return (ROOT / name).read_text('utf-8')


def ui_labels():
    """Whole strings in the source, so a status message that only mentions a
    removed button does not count as that button."""
    labels = set()
    for path in ROOT.rglob('*.py'):
        parts = path.relative_to(ROOT).parts
        if parts[0] in SKIP or parts[0].startswith('.'):
            continue
        source = path.read_text('utf-8')
        labels.update(
            ' '.join(node.value.split())
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )
        labels.update(re.findall(r'<button[^>]*>([^<{]+)</button>', source))
    return labels


def test_files_named_in_the_docs_exist():
    named = re.compile(
        r'`([\w.-]+(?:[/\\][\w.-]+)*\.(?:py|md|toml|txt|json|bat|ps1|yml|spec))`'
    )
    missing = [
        f'{doc}: {path}'
        for doc in ('README.md', 'CLAUDE.md')
        for path in named.findall(read(doc))
        # A bare name such as `decisions.json` is a file the user creates.
        if ('/' in path or '\\' in path)
        and not (ROOT / path.replace('\\', '/')).exists()
    ]
    assert not missing, f'docs name files that do not exist: {missing}'


def test_buttons_the_readme_says_to_click_exist():
    asked = {
        ' '.join(label.split())
        for label in re.findall(r'[Cc]lick\s+\*\*([^*]+)\*\*', read('README.md'))
    }
    missing = sorted(asked - ui_labels())
    assert not missing, f'README says to click buttons the app lacks: {missing}'
