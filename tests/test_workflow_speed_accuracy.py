"""One library search retains source rows, scan coverage and exact identity."""

import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from comparison.bom_pdf_inventory import build_bom_inventory, validate_inventory
from input.pdf_dimensions import file_digest
from input.pdf_search import inspect_part_drawings, search_pdf_text
from test_bom_pdf_inventory import make_bom, make_pdf
from test_bom_live_results import live_project
from test_bom_pdf_inventory import project_files
from test_complete_pdf_search import scan_pages


def test_deferred_inventory_does_not_search_or_claim_completed_coverage(
    tmp_path, monkeypatch
):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    library.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    scan = Mock(
        side_effect=AssertionError('The report performs the library search')
    )
    monkeypatch.setattr('input.pdf_folder_index.index_pdfs', scan)
    monkeypatch.setattr('comparison.bom_pdf_inventory.search_pdf_text', scan)
    result = build_bom_inventory(
        bom,
        [library],
        defer_pdf_search=True,
        pdf_discovery_only=True,
        cache_path=tmp_path / 'text.sqlite',
        folder_index_directory=tmp_path / 'index',
    )
    validate_inventory(result)
    assert len(result['items']) == 1
    assert not result['lookup_coverage']['native_text_complete']
    assert result['search_coverage'][0]['status'] == 'deferred'
    scan.assert_not_called()


def test_unresolved_native_pdf_does_not_reopen_for_scan_fallback(
    tmp_path, monkeypatch
):
    path = tmp_path / '918.pdf'
    make_pdf(path, ['ABB MODEL CL-200G\nTechnical drawing'])
    row = dict(
        bom=dict(part_number='W-100', manufacturer_info='ABB - CL-100R'),
        candidates=[],
    )
    ocr = Mock(side_effect=AssertionError('No scanned or unreadable content'))
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', ocr)
    assert not search_pdf_text(
        [row], [path], tmp_path / 'text.sqlite', search_scanned=True
    )
    assert not row['candidates']
    ocr.assert_not_called()


def test_mixed_pdf_still_reads_later_scanned_pages(tmp_path, monkeypatch):
    path = tmp_path / '918.pdf'
    scan_pages(path, ['cover', 'ABB CL-100R'])
    row = dict(
        bom=dict(part_number='W-100', manufacturer_info='ABB - CL-100R'),
        candidates=[],
    )
    ocr = Mock(
        return_value=[dict(page=2, region=[0, 0, 300, 200], text='ABB CL-100R')]
    )
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', ocr)
    assert not search_pdf_text(
        [row], [path], tmp_path / 'text.sqlite', search_scanned=True
    )
    assert row['candidates'][0]['pages_hint'] == [2]
    assert not row['candidates'][0]['comparison_eligible']
    ocr.assert_called_once()


@pytest.mark.parametrize(
    'printed,expected',
    [('CL-200G', False), ('CL-100R2', False), ('CL-100R', True)],
)
def test_primary_model_must_match_even_when_requested_model_is_mentioned(
    tmp_path, printed, expected
):
    path = tmp_path / 'ABB CL-100R mounting.pdf'
    make_pdf(
        path, [f'ABB\nMODEL: {printed}\nReplaces CL-100R\nPANEL CUTOUT 22 mm']
    )
    candidate = dict(path=str(path), score=100)
    row = dict(
        bom=dict(part_number='W-100', manufacturer_info='ABB - CL-100R'),
        candidates=[candidate],
    )
    assert not inspect_part_drawings([row], tmp_path / 'text.sqlite')
    assert candidate['identity_in_content'] is expected
    assert candidate['dimensional_pdf'] is expected
    if not expected:
        assert 'primary model differs' in candidate['identity_rejection']
        assert not candidate['comparison_eligible']


@pytest.mark.parametrize('label', ['MANUFACTURER', 'MFR', 'MFR.'])
def test_printed_manufacturer_beats_a_misleading_filename(tmp_path, label):
    path = tmp_path / 'ABB CL-100R.pdf'
    make_pdf(path, [f'{label}: OTHER\nMODEL: CL-100R\nPANEL CUTOUT 22 mm'])
    candidate = dict(path=str(path), score=100)
    row = dict(
        bom=dict(part_number='W-100', manufacturer_info='ABB - CL-100R'),
        candidates=[candidate],
    )
    assert not inspect_part_drawings([row], tmp_path / 'text.sqlite')
    assert (
        not candidate['identity_in_content']
        and not candidate['dimensional_pdf']
    )
    assert 'manufacturer differs' in candidate['identity_rejection']


def test_bom_ocr_shares_model_and_verification_page_cache(
    live_project, tmp_path, monkeypatch
):
    import numpy as np
    from comparison.bom_auto_compare import compare_available_bom_pdfs
    from input.pdf_dimensions import extract_pdf_dimensions

    project, panel = live_project
    project['automatic_ocr'] = True
    first_scan = Path(project['items'][1]['candidates'][0]['path'])
    second_scan = tmp_path / 'other-scan.pdf'
    scan_pages(second_scan, ['Another scanned drawing'])
    project['items'][0]['candidates'] = [
        dict(path=str(second_scan), score=100, reason='Manual lead')
    ]

    def tiles(page, recognize, dpi, **kwargs):
        for value in recognize(
            np.full((30, 40, 3), len(page.get_text()) % 255, dtype=np.uint8)
        ):
            yield dict(value, bbox=[1, 1, 25, 15], method='ocr_0')

    monkeypatch.setattr('input.pdf_dimensions._ocr_tiles', tiles)
    recognize = Mock(
        return_value=[
            dict(
                rec_texts=['.875 DIA.'],
                rec_scores=[0.99],
                rec_polys=[[[1, 1], [25, 1], [25, 15], [1, 15]]],
            )
        ]
    )
    engine = Mock(return_value=Mock(predict=recognize))
    monkeypatch.setattr('ocr.engine.create_ocr', engine)
    compare_available_bom_pdfs(project, panel)
    engine.assert_called_once()
    calls = recognize.call_count
    assert calls >= 1
    saved = extract_pdf_dimensions(
        first_scan,
        'different part number',
        ocr_mode='cached',
        cache_dir=Path(os.environ['LOCALAPPDATA'])
        / 'PanelPartVerification/pdf-cache',
    )
    assert saved['source']['sha256'] == file_digest(first_scan)
    assert saved['pages'][0]['cache_hit'] and not saved['measurements']
    assert saved['unresolved_dimensions'] and not any(
        v['verified'] for v in saved['unresolved_dimensions']
    )
    assert recognize.call_count == calls
