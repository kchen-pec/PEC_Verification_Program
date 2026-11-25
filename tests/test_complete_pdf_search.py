"""Normal discovery covers generic files while keeping page/model evidence safe."""

from copy import deepcopy
import threading
from unittest.mock import Mock

import pymupdf
import pytest

from comparison.all_parts import find_all_parts, reference_choices, report_reference, review_status
from comparison.bom_measurement_checks import comparison_sources
from comparison.bom_pdf_inventory import build_bom_inventory
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from input.pdf_model_ocr import model_field_text
from input.pdf_search import inspect_part_drawings
from test_bom_pdf_inventory import make_bom, make_pdf

ROW = dict(part_number='W-100', manufacturer_info='ABB - CL-100R')


def scan_pages(path, texts):
    with pymupdf.open() as scan:
        for text in texts:
            with pymupdf.open() as source:
                page = source.new_page(width=300, height=200)
                page.insert_text((20, 30), text)
                pixels = page.get_pixmap()
                scan.new_page(width=300, height=200).insert_image(pixels.irect, pixmap=pixels)
        scan.save(path)


@pytest.mark.parametrize('workflow', ['all_parts', 'bom'])
def test_normal_search_finds_generic_pdf_in_unexpected_folder_and_reuses_it(tmp_path, workflow):
    bom, root = tmp_path / 'bom.pdf', tmp_path / 'library'
    folder = root / 'misc' / 'archive'
    folder.mkdir(parents=True)
    pdf = folder / '918.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    make_pdf(pdf, ['ABB CL-100R\nPANEL CUTOUT 22 mm'])
    options = dict(cache_path=tmp_path / 'text.sqlite')
    if workflow == 'all_parts':
        search = find_all_parts
        options['directory'] = tmp_path / 'index'
    else:
        search = build_bom_inventory
        options['folder_index_directory'] = tmp_path / 'index'
    for _ in range(2):
        result = search(bom, [root], **options)
        row = result.get('records', result.get('items'))[0]
        assert row['candidates'][0]['path'] == str(pdf)
        assert row['candidates'][0]['identity_in_content'] is True
        assert not row.get('confirmed_pdf')


@pytest.mark.parametrize('workflow', ['all_parts', 'bom'])
def test_legacy_full_document_lookup_keeps_later_page_references_cached(tmp_path, monkeypatch, workflow):
    bom, root = tmp_path / 'bom.pdf', tmp_path / 'library'
    root.mkdir()
    pdf = root / '918.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    scan_pages(pdf, ['cover', 'index', 'ABB CL-100R\nPANEL CUTOUT 22 mm'])
    read = Mock(side_effect=lambda _, pixels, **kw: [dict(
        text='ABB CL-100R\nPANEL CUTOUT 22 mm' if read.call_count > 6 else 'cover',
        confidence=0.99,
    )])
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr('ocr.engine.run_ocr', read)
    options = dict(cache_path=tmp_path / 'text.sqlite', deep_scan=True)
    search = find_all_parts if workflow == 'all_parts' else build_bom_inventory
    options['directory' if workflow == 'all_parts' else 'folder_index_directory'] = tmp_path / 'index'
    for _ in range(2):
        result = search(bom, [root], **options)
        row = result.get('records', result.get('items'))[0]
        candidate = reference_choices(row)[0]
        assert candidate['path'] == str(pdf)
        assert candidate['pages_hint'] == [3]
        assert candidate['reference_only'] and not candidate['comparison_eligible']
        assert not candidate['dimensional_pdf']
        assert review_status(row) == 'Needs review'
        assert comparison_sources(dict(row, required=True))[0] == []
    assert read.call_count == 9


@pytest.mark.parametrize('text', [
    'ENGINEERING BILL OF MATERIAL\nABB CL-100R\nCUTOUT 22 mm',
    'ASSEMBLY\nMODEL: CAB-900\nPARTS LIST\nABB CL-100R\nCUTOUT 22 mm',
])
@pytest.mark.parametrize('filename', ['918.pdf', 'ABB CL-100R mounting.pdf'])
@pytest.mark.parametrize('cover_pages', [0, 3])
def test_contents_mentioning_a_component_cannot_become_comparison_sources(tmp_path, text, filename, cover_pages):
    bom, root = tmp_path / 'bom.pdf', tmp_path / 'library'
    root.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    make_pdf(root / filename, ['Cover'] * cover_pages + [text])
    result = build_bom_inventory(bom, [root], cache_path=tmp_path / 'text.sqlite')
    row = result['items'][0]
    assert comparison_sources(row)[0] == []
    assert not reference_choices(row)


@pytest.mark.parametrize('text', [
    'ABB CL-100RX',
    'OTHER CL-100R',
    'ENGINEERING BILL OF MATERIAL\nABB CL-100R',
    'ASSEMBLY\nMODEL: CAB-900\nPARTS LIST\nABB CL-100R',
])
def test_generic_scan_rejects_near_matches_wrong_brands_and_component_mentions(tmp_path, monkeypatch, text):
    bom, root = tmp_path / 'bom.pdf', tmp_path / 'library'
    root.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    scan_pages(root / '918.pdf', [text])
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr('ocr.engine.run_ocr', lambda *a, **kw: [dict(text=text, confidence=0.99)])
    result = find_all_parts(bom, [root], cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index')
    assert not reference_choices(result['records'][0])


def test_dimensions_for_another_catalogue_model_remain_reference_only(tmp_path):
    pdf = tmp_path / 'catalogue.pdf'
    make_pdf(pdf, ['ABB CL-100R\nProduct listing', 'ABB CL-200G\nPANEL CUTOUT 40 mm'])
    row = dict(bom=deepcopy(ROW), candidates=[dict(path=str(pdf), score=80)])
    assert not inspect_part_drawings([row], tmp_path / 'text.sqlite')
    candidate = reference_choices(row)[0]
    assert candidate['identity_pages'] == [1] and candidate['dimension_pages'] == [2]
    assert not candidate['dimensional_pdf'] and not candidate['comparison_eligible']
    assert review_status(row) == 'Needs review'
    reference = report_reference(row, [tmp_path])
    assert reference['dimension_review_required'] and not reference['dimensional_pdf']


@pytest.mark.parametrize('native,scanned,expected', [
    ('Supplier technical information', 'ABB CL-100R', True),
    ('ABB CL-100R', 'ENGINEERING BILL OF MATERIAL', False),
])
def test_mixed_native_and_image_text_is_screened_together(tmp_path, monkeypatch, native, scanned, expected):
    bom, root = tmp_path / 'bom.pdf', tmp_path / 'library'
    root.mkdir()
    pdf = root / '918.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    scan_pages(pdf, [scanned])
    with pymupdf.open(pdf) as document:
        document[0].insert_text((20, 170), native)
        document.saveIncr()
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr('ocr.engine.run_ocr', lambda *a, **kw: [dict(text=scanned, confidence=0.99)])
    result = find_all_parts(bom, [root], cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index', deep_scan=True)
    assert bool(reference_choices(result['records'][0])) is expected


def test_full_scan_cache_invalidates_changed_bytes_and_honors_cancellation(tmp_path, monkeypatch):
    pdf = tmp_path / '918.pdf'
    scan_pages(pdf, ['model'])
    read = Mock(return_value=[dict(text='ABB CL-100R', confidence=0.99)])
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr('ocr.engine.run_ocr', read)
    options = dict(full_document=True)
    first = model_field_text(pdf, [''], file_digest(pdf), tmp_path / 'ocr', [], **options)
    assert first
    with pdf.open('ab') as stream:
        stream.write(b'changed revision')
    read.return_value = [dict(text='ABB CL-999X', confidence=0.99)]
    fields = model_field_text(pdf, [''], file_digest(pdf), tmp_path / 'ocr', [], **options)
    assert all('CL-999X' in f['text'] for f in fields)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        model_field_text(pdf, [''], file_digest(pdf), tmp_path / 'ocr', [], cancel=cancel, **options)
