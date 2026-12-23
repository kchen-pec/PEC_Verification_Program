"""Saved PDF readings are reused until a module in rules_fingerprint changes.

The module list was once written by hand and missed input.pdf_mounting,
input.bom_sources and ocr.cache. Imports are now followed automatically, also
in the packaged app, which has no .py files.
"""

import importlib
import py_compile
import sys
from pathlib import Path

import pytest

from comparison.bom_check_cache import CANNOT_CHANGE_A_READING, with_imports

ROOT = Path(__file__).resolve().parents[1]


def test_every_module_behind_a_pdf_reading_is_found_from_its_entry_point():
    found = with_imports(['input.part'])
    assert {
        'input.pdf_dimensions', 'parsing.pdf_dimensions', 'parsing.dimensions',
        'ocr.engine', 'ocr.cache', 'input.pdf_mounting', 'input.bom_sources',
        'config',
    } <= set(found)
    for name in found:
        path = ROOT.joinpath(*name.split('.'))
        assert path.with_suffix('.py').is_file() or path.is_dir(), (
            f'{name} is not project code: add it to LIBRARIES in '
            'comparison/bom_check_cache.py'
        )


@pytest.mark.parametrize('line, added', [
    ('from utils.worker_queue import WorkerQueue', ['utils.worker_queue']),
    ('from pdf import check_pdf_diagnostics', ['pdf']),
    ('from pdf import rendering', ['pdf', 'pdf.rendering']),
    ('from output.serialization import atomic_write', []),
    # An excused module with a name nobody excused counts like any other.
    ('from output.serialization import atomic_write, create_temp_file',
     ['output.serialization']),
    ('import output.serialization', ['output.serialization']),
    ('import json, numpy', []),
])
def test_a_new_import_counts_without_anyone_listing_it(
    tmp_path, monkeypatch, line, added
):
    names = '\n'.join(f'    name_{i} = attribute.name_{i}' for i in range(300))
    source = tmp_path / 'new_reader.py'
    source.write_text(f'def read(attribute):\n{names}\n    {line}\n', 'utf-8')
    py_compile.compile(str(source), cfile=str(tmp_path / 'new_reader.pyc'))
    source.unlink()  # as in the packaged app
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        assert with_imports(['new_reader'])[1:len(added) + 1] == added
        assert bool(added) == (len(with_imports(['new_reader'])) > 1)
    finally:
        sys.modules.pop('new_reader', None)


def test_the_excused_names_still_exist():
    for module, names in CANNOT_CHANGE_A_READING.items():
        for name in names:
            assert hasattr(importlib.import_module(module), name), (module, name)
