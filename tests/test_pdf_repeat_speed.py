"""Repeat searches retain cache reuse through slow OCR and temporary locks."""

import sqlite3
import re
import json
from unittest.mock import Mock, patch
import pytest

from input import pdf_search
from input.bom_lookup import candidate_matches
from input.pdf_model_ocr import model_field_text
from input.pdf_dimensions import file_digest
from test_pdf_accuracy_memory import scanned_pdf
from test_bom_pdf_inventory import make_pdf
from test_pdf_search_audit import item


def test_one_cache_lock_does_not_disable_all_later_hits(tmp_path, monkeypatch):
    paths = [tmp_path / f'ABB catalog {i}.pdf' for i in range(2)]
    for path in paths:
        make_pdf(path, ['ABB CL-100R'])
    cache = tmp_path / 'text.sqlite'
    pdf_search.search_pdf_text([item('W-100', 'ABB - CL-100R')], paths, cache)
    original_open = pdf_search._open_text_cache

    class LockedOnce:

        def __init__(self, connection):
            self.connection, self.locked = connection, False

        def execute(self, statement, *args):
            if statement.startswith('SELECT pages') and not self.locked:
                self.locked = True
                raise sqlite3.OperationalError('database is locked')
            return self.connection.execute(statement, *args)

        def __getattr__(self, name):
            return getattr(self.connection, name)

    def open_cache(path):
        connection, errors = original_open(path)
        return LockedOnce(connection), errors

    monkeypatch.setattr(pdf_search, '_open_text_cache', open_cache)
    report = {}
    row = item('W-100', 'ABB - CL-100R')
    errors = pdf_search.search_pdf_text([row], paths, cache, report=report)
    assert errors and 'cache unavailable' in errors[0]
    assert report['cache_hits'] == 1
    assert len(row['candidates']) == 2


def test_native_cache_is_committed_before_slow_model_ocr(tmp_path, monkeypatch):
    path = tmp_path / 'ABB CL-100R.pdf'
    make_pdf(path, ['ABB supplier guide'])
    row = item('W-100', 'ABB - CL-100R')
    row['candidates'] = candidate_matches(row['bom'], [path])
    cache = tmp_path / 'text.sqlite'

    def slow_model(*args, **kwargs):
        with sqlite3.connect(cache, timeout=0.1) as reader:
            assert (
                reader.execute('SELECT COUNT(*) FROM pdf_text').fetchone()[0]
                == 1
            )
        return []

    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', slow_model)
    assert not pdf_search.search_pdf_text([row], [path], cache)


def test_busy_cache_open_can_reuse_stored_text_after_writer_finishes(
    tmp_path, monkeypatch
):
    path = tmp_path / 'ABB guide.pdf'
    make_pdf(path, ['ABB CL-100R'])
    cache = tmp_path / 'text.sqlite'
    writer = sqlite3.connect(cache)
    writer.execute(
        'CREATE TABLE pdf_text (path TEXT PRIMARY KEY,size INTEGER,modified INTEGER,pages TEXT,sha256 TEXT)'
    )
    stat = path.stat()
    writer.execute(
        'INSERT INTO pdf_text VALUES (?,?,?,?,?)',
        (
            str(path),
            stat.st_size,
            stat.st_mtime_ns,
            json.dumps(dict(version=2, pages=['ABB CL-100R'])),
            None,
        ),
    )
    writer.commit()
    writer.execute('PRAGMA cache_size=-64')
    writer.execute(
        'INSERT INTO pdf_text(path,pages) VALUES (?,?)',
        ('writing.pdf', 'x' * 4_000_000),
    )
    reader = None
    try:
        reader, errors = pdf_search._open_text_cache(cache)
        assert errors
        writer.rollback()
        with patch(
            'pymupdf.open',
            side_effect=AssertionError('Cached text should remain readable'),
        ):
            pages, hit = pdf_search._read_pages(path, reader, None, errors)
        assert hit and pages == ['ABB CL-100R']
    finally:
        if reader is not None:
            reader.close()
        writer.close()


def test_large_cache_write_does_not_block_another_reader(tmp_path):
    cache = tmp_path / 'text.sqlite'
    writer, errors = pdf_search._open_text_cache(cache)
    assert not errors
    try:
        writer.execute('PRAGMA cache_size=-64')
        writer.execute(
            'INSERT INTO pdf_text(path,size,modified,pages) VALUES (?,?,?,?)',
            ('drawing.pdf', 1, 1, 'x' * 4_000_000),
        )
        with sqlite3.connect(cache, timeout=0.05) as reader:
            assert (
                reader.execute('SELECT COUNT(*) FROM pdf_text').fetchone()[0]
                == 0
            )
    finally:
        writer.rollback()
        writer.close()


def test_absent_identifiers_skip_full_regex_checks(tmp_path, monkeypatch):
    path = tmp_path / 'ABB guide.pdf'
    make_pdf(path, ['ABB cabinet mounting guide without any requested model'])
    row = item('W-100', 'ABB - CL-100R')
    searched = []

    class Pattern:

        def __init__(self, value):
            self.regex = re.compile(value)
            self.pattern, self.flags = self.regex.pattern, self.regex.flags

        def search(self, text):
            searched.append(self.pattern)
            return self.regex.search(text)

    keys = [
        (f'XYZ{n:04}', Pattern(f'XYZ{n:04}'), 'supplier') for n in range(200)
    ]
    monkeypatch.setattr(pdf_search, '_queries', lambda *args: [(row, [], keys)])
    assert not pdf_search.search_pdf_text(
        [row], [path], tmp_path / 'text.sqlite'
    )
    assert not row['candidates']
    assert not searched


def test_completed_model_lookup_skips_pdf_opening_on_repeat(
    tmp_path, monkeypatch
):
    path = tmp_path / 'ABB scan.pdf'
    scanned_pdf(path)
    digest = file_digest(path)
    engine = Mock(return_value=object())
    recognize = Mock(return_value=[{'text': 'ABB CL-100R', 'confidence': 0.98}])
    monkeypatch.setattr('ocr.engine.create_ocr', engine)
    monkeypatch.setattr('ocr.engine.run_ocr', recognize)
    cache = tmp_path / 'ocr'
    first = model_field_text(path, [''], digest, cache, [])
    assert first
    calls = recognize.call_count
    report = {}
    with patch(
        'pymupdf.open',
        side_effect=AssertionError('Repeat lookup must not reopen the PDF'),
    ):
        assert (
            model_field_text(path, [''], digest, cache, [], report=report)
            == first
        )
    assert report['ocr_document_cache_hits'] == 1
    assert recognize.call_count == calls and engine.call_count == 1
    saved = next((cache / 'documents').glob('*.json'))
    data = json.loads(saved.read_text())
    data['fields'][0]['page'] = 0
    saved.write_text(json.dumps(data))
    assert model_field_text(path, [''], digest, cache, []) == first
    saved.write_text('[]')
    assert model_field_text(path, [''], digest, cache, []) == first
    with path.open('ab') as stream:
        stream.write(b'changed bytes')
    with patch(
        'input.pdf_model_ocr._read_model_fields',
        side_effect=AssertionError('Stale inputs must fail before OCR'),
    ):
        with pytest.raises(ValueError, match='PDF changed'):
            model_field_text(path, [''], digest, cache, [])


def test_documents_without_model_crops_are_also_cached(tmp_path):
    path = tmp_path / 'ABB native.pdf'
    text = 'ABB readable native installation instructions and model information'
    make_pdf(path, [text])
    digest = file_digest(path)
    cache = tmp_path / 'ocr'
    assert model_field_text(path, [text], digest, cache, []) == []
    with patch(
        'pymupdf.open',
        side_effect=AssertionError('Empty completed results must be reusable'),
    ):
        assert model_field_text(path, [text], digest, cache, []) == []
