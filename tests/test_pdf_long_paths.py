"""Long Windows folders must not force repeated incomplete NAS indexing."""

import os
from pathlib import Path
import shutil
from unittest.mock import patch

import pymupdf
import pytest

from input.bom_lookup import _extended_windows_path, _plain_windows_path, index_pdfs
from input.pdf_dimensions import file_digest
from input.pdf_folder_index import indexed_pdfs
from test_bom_pdf_inventory import make_pdf


@pytest.mark.skipif(os.name != 'nt', reason='Windows path handling')
def test_long_pdf_paths_are_readable_and_folder_snapshot_is_reused(tmp_path):
    root = tmp_path / 'Parts'
    root.mkdir()
    short = root / 'ABB CL-100R.pdf'
    make_pdf(short, ['ABB CL-100R mounting'])
    folder = root
    while len(str(folder)) < 285:
        folder /= 'long engineering folder name'
    extended = Path(_extended_windows_path(folder))
    extended.mkdir(parents=True)
    long_pdf = extended / 'ABB CL-100R long.pdf'
    shutil.copyfile(short, long_pdf)
    reports = []
    cache = tmp_path / 'index'
    paths, errors = indexed_pdfs([root], cache, root_reports=reports)
    assert not errors and reports[0]['status'] == 'searched'
    assert short in paths and long_pdf in paths
    assert file_digest(long_pdf) == file_digest(short)
    with pymupdf.open(long_pdf) as document:
        assert 'CL-100R' in document[0].get_text()
    with patch(
        'input.bom_lookup.os.walk',
        side_effect=AssertionError('Do not repeat the NAS walk'),
    ):
        assert indexed_pdfs([root], cache)[0] == paths


def test_relative_short_paths_keep_the_same_returned_names(
    tmp_path, monkeypatch
):
    root = tmp_path / 'Parts'
    root.mkdir()
    make_pdf(root / 'part.pdf', ['part'])
    monkeypatch.chdir(tmp_path)
    assert index_pdfs(['Parts']) == ([Path('Parts/part.pdf')], [])


@pytest.mark.parametrize(
    'extended,normal',
    [
        ('\\\\?\\UNC\\server\\share\\part.pdf', '\\\\server\\share\\part.pdf'),
        ('\\\\?\\C:\\Parts\\part.pdf', 'C:\\Parts\\part.pdf'),
        (
            '\\\\?\\GLOBALROOT\\Device\\part.pdf',
            '\\\\?\\GLOBALROOT\\Device\\part.pdf',
        ),
    ],
)
def test_only_recognized_extended_paths_are_normalized(extended, normal):
    assert _plain_windows_path(extended) == normal
