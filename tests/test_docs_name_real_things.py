"""README and CLAUDE.md may only name files and buttons that exist.

Bold in these files is kept for names shown in the app, so every bold name can
be checked; write emphasis and examples another way.
"""

import ast
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {'venv', '.venv', 'build', 'dist', 'tests', 'artifacts'}
DOCS = ('README.md', 'CLAUDE.md')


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
        labels.update(re.findall(r'>([^<>{]+)</(?:button|label)>', source))
    return labels


def file_names():
    names = set()
    for folder, folders, files in os.walk(ROOT):
        folders[:] = [f for f in folders if f not in {'venv', '.venv', '.git', '.claude'}]
        names.update(files)
    return names


def test_files_named_in_the_docs_exist():
    names, labels = file_names(), ui_labels()

    def exists(path):
        if '/' in path:
            return (ROOT / path).exists()
        # A bare .json may be one the app writes, so its code names it.
        return path in names or (
            path.endswith('.json') and any(path in label for label in labels)
        )

    # Code files count anywhere, such as in a command; others in `backticks`.
    named = re.compile(
        r'(?<![\w./\\<>*-])(?:\.[/\\])?((?:[\w.-]+[/\\])*[\w.-]+\.(?:py|bat|ps1|spec))\b'
        r'|`([\w.-]+(?:[/\\][\w.-]+)*\.(?:md|toml|txt|json|yml))`'
    )
    missing = [
        f'{doc}: {path}'
        for doc in DOCS
        for path in (
            (code or other).replace('\\', '/')
            for code, other in named.findall(read(doc))
        )
        if not exists(path)
    ]
    assert not missing, f'docs name files that do not exist: {missing}'


def test_bold_names_in_the_docs_are_shown_in_the_app():
    # The docs name a control without its step number, value or explanation:
    # "2. Parts & PDFs", "Last refresh: unknown", "Approve (needs a reason)".
    shown = ui_labels()
    shown |= {
        re.split(r' \u2014 |[:;(]', re.sub(r'^\d+\. ', '', label))[0].strip()
        for label in shown
    }
    missing = [
        f'{doc}: {name}'
        for doc in DOCS
        for bold in re.findall(r'\*\*([^*]+)\*\*', read(doc))
        for name in re.split(r' > | \u2192 ', ' '.join(bold.split()))
        if name not in shown and name.split(':')[0] not in shown
    ]
    assert not missing, (
        f'bold names the app does not show (bold is for app names only): {missing}'
    )


def test_buttons_the_readme_says_to_click_exist():
    asked = {
        ' '.join(label.split())
        for label in re.findall(r'[Cc]lick\s+\*\*([^*]+)\*\*', read('README.md'))
    }
    missing = sorted(asked - ui_labels())
    assert not missing, f'README says to click buttons the app lacks: {missing}'
