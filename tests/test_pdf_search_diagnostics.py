"""Damaged supplier PDFs cannot silently publish partial native-text matches."""

import json
import sqlite3
from unittest.mock import Mock

import pymupdf
import pytest

from comparison.pdf_choices import discovery_review, discovery_status
from input.bom_lookup import candidate_matches
from input.pdf_search import inspect_part_drawings, search_pdf_text
from input.pdf_dimensions import file_digest
from input.pdf_model_ocr import model_field_text
from test_bom_pdf_inventory import make_pdf
from test_pdf_search_audit import item


def damaged_pdf(path):
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((50, 70), 'ABB CL-100R')
        broken = document.get_new_xref()
        document.update_object(broken, '<<>>')
        document.update_stream(
            broken, b'broken_operator_for_regression\n1..2 m\n'
        )
        contents = ' '.join(
            f'{xref} 0 R' for xref in [*page.get_contents(), broken]
        )
        document.xref_set_key(page.xref, 'Contents', '[' + contents + ']')
        document.save(path)


def test_damaged_pdf_is_named_and_flagged_and_search_continues(
    tmp_path, capsys
):
    broken = tmp_path / 'W-100 damaged.pdf'
    good = tmp_path / 'ABB catalogue.pdf'
    damaged_pdf(broken)
    make_pdf(good, ['ABB CL-100R\nPANEL CUTOUT .875 DIA.'])
    original = broken.read_bytes()
    row = item('W-100', 'ABB - CL-100R')
    row['candidates'] = candidate_matches(row['bom'], [broken, good])
    cache = tmp_path / 'text.sqlite'
    errors = search_pdf_text([row], [broken, good], cache)
    assert len(errors) == 1 and str(broken) in errors[0]
    assert 'page 1' in errors[0] and 'needs review' in errors[0].lower()
    valid = next(pdf for pdf in row['candidates'] if pdf['path'] == str(good))
    assert valid['evidence'] == 'native PDF text'
    assert 'CL-100R' in valid['matched_terms']
    assert inspect_part_drawings([row], cache)
    invalid = next(
        pdf for pdf in row['candidates'] if pdf['path'] == str(broken)
    )
    assert not invalid['dimensional_pdf'] and not invalid['part_document']
    assert discovery_status(row, candidate=invalid) == 'PDF available'
    assert discovery_review(row, candidate=invalid) == 'Needs review'
    assert discovery_review(row, candidate=valid) == ''
    with sqlite3.connect(cache) as connection:
        assert not connection.execute(
            'SELECT 1 FROM pdf_text WHERE path=?', (str(broken),)
        ).fetchone()
    assert broken.read_bytes() == original
    captured = capsys.readouterr()
    assert 'MuPDF error:' not in captured.out + captured.err


def test_legacy_cached_partial_text_is_rechecked(tmp_path):
    broken = tmp_path / 'damaged.pdf'
    damaged_pdf(broken)
    cache = tmp_path / 'text.sqlite'
    stat = broken.stat()
    with sqlite3.connect(cache) as connection:
        connection.execute(
            'CREATE TABLE pdf_text (path TEXT PRIMARY KEY, size INTEGER, modified INTEGER, pages TEXT)'
        )
        connection.execute(
            'INSERT INTO pdf_text VALUES (?,?,?,?)',
            (
                str(broken),
                stat.st_size,
                stat.st_mtime_ns,
                json.dumps(['ABB CL-100R']),
            ),
        )
    row = item('W-100', 'ABB - CL-100R')
    assert search_pdf_text([row], [broken], cache)
    assert not row['candidates']


def test_unsupported_3d_appearance_does_not_hide_readable_native_text(
    tmp_path, monkeypatch
):
    path = tmp_path / 'ABB catalogue.pdf'
    make_pdf(path, ['ABB CL-100R'])
    monkeypatch.setattr(
        pymupdf.TOOLS,
        'mupdf_warnings',
        lambda: 'unsupported error: cannot create appearance stream for 3D annotations',
    )
    row = item('W-100', 'ABB - CL-100R')
    cache = tmp_path / 'text.sqlite'
    assert not search_pdf_text([row], [path], cache)
    assert row['candidates'][0]['matched_terms'] == ['CL-100R']
    report = {}
    assert not search_pdf_text(
        [item('W-100', 'ABB - CL-100R')], [path], cache, report=report
    )
    assert report['cache_hits'] == 1


def test_model_rendering_diagnostics_stop_before_loading_ocr_or_caching(
    tmp_path, monkeypatch
):
    path = tmp_path / 'ABB scanned.pdf'
    damaged = tmp_path / 'broken stream.pdf'
    damaged_pdf(damaged)
    with pymupdf.open() as image:
        page = image.new_page()
        page.insert_text((100, 100), 'ABB CL-100R')
        pixels = page.get_pixmap()
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_image(page.rect, pixmap=pixels)
        document.save(path)
    original_render = pymupdf.Page.get_pixmap

    def render_with_damage(page, *args, **kwargs):
        pixels = original_render(page, *args, **kwargs)
        with pymupdf.open(damaged) as broken:
            broken[0].get_text()
        return pixels

    engine = Mock(side_effect=AssertionError('Bad pixels must not start OCR'))
    monkeypatch.setattr(pymupdf.Page, 'get_pixmap', render_with_damage)
    monkeypatch.setattr('ocr.engine.create_ocr', engine)
    cache = tmp_path / 'model-ocr'
    with pytest.raises(ValueError, match='page 1 needs review'):
        model_field_text(path, [''], file_digest(path), cache, [])
    engine.assert_not_called()
    assert not list(cache.glob('*.json'))


def test_unreadable_model_field_keeps_availability_and_adds_review(
    tmp_path, monkeypatch
):
    path = tmp_path / 'ABB CL-100R mounting.pdf'
    make_pdf(path, ['ABB product guide\nPanel cutout 22 mm'])
    row = item('W-100', 'ABB - CL-100R')
    row['candidates'] = candidate_matches(row['bom'], [path])
    monkeypatch.setattr(
        'input.pdf_model_ocr.model_field_text',
        Mock(
            side_effect=ValueError(
                'PDF page 1 needs review: invalid compressed image'
            )
        ),
    )
    cache = tmp_path / 'text.sqlite'
    errors = search_pdf_text([row], [path], cache)
    assert len(errors) == 1 and str(path) in errors[0]
    assert not inspect_part_drawings([row], cache)
    assert discovery_status(row) == 'PDF available'
    assert discovery_review(row) == 'Needs review'
    assert not row.get('confirmed_pdf')
