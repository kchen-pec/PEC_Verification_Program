"""Release validation follows PDF discovery and leaves manual Verification alone."""

import json
import time
import tkinter as tk
from pathlib import Path

import pytest

from desktop_app import PanelPartApp
from project_samples import native_items
from test_bom_workflow import connected_project
from test_bom_pdf_inventory import make_pdf
from comparison.material_bom import compare_documents
from comparison.part_discovery import read_nameplates
from release_smoke import start_workflow_smoke


@pytest.mark.parametrize('missing_expected', [False, True])
@pytest.mark.parametrize('non_dimensional_reference', [False, True])
def test_workflow_release_smoke_uses_real_discovery_workers(connected_project, tmp_path, monkeypatch, missing_expected, non_dimensional_reference):
    monkeypatch.setattr('all_parts_ui.download_missing_pdfs', lambda result, *a, **kw: result)
    project, panel, pdfs, _ = connected_project
    if non_dimensional_reference:
        make_pdf(pdfs[0], ['NOVA NX45700\nElectrical component reference'])
    material = project['material_report']['material_list']['path']
    outline = project['outline_organization']['tree']['outline']['path']
    hidden = Path(project['search_folders'][0]) / '91-842-316-005 Project BOM.pdf'
    make_pdf(hidden, ['ENGINEERING BILL OF MATERIALS\nCUTOUT 8.13 inches'])
    monkeypatch.setattr('material_bom_ui.compare_documents', lambda a, b, **kw: compare_documents(
        a, b, recognize=lambda *_: native_items(a), cache_dir=tmp_path / 'material-cache', **kw))
    monkeypatch.setattr('part_discovery_ui.read_nameplates', lambda path, **kw: read_nameplates(
        path, recognize=lambda _: native_items(path, 3), cache_dir=tmp_path / 'outline-cache', **kw))
    inventory = tmp_path / 'inventory.json'
    inventory.write_text(json.dumps(project), encoding='utf-8')
    result_path = tmp_path / 'smoke-result.json'
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({
        'result_path': str(result_path), 'inventory_path': str(inventory),
        'material_path': material, 'outline_path': outline, 'outline_page': 3,
        'panel_path': str(panel), 'timeout_seconds': 20,
        'expected_pdfs': ['missing.pdf'] if missing_expected else [p.name for p in pdfs],
        'expected_hidden_pdfs': [hidden.name],
    }), encoding='utf-8')
    app = PanelPartApp()
    app.withdraw()
    app.panel_path = Path('independent-verification.dxf')
    app.part_paths = [Path('independent-part.pdf')]
    try:
        start_workflow_smoke(app, manifest)
        deadline = time.monotonic() + 25
        while not result_path.exists() and time.monotonic() < deadline:
            app.update()
            time.sleep(0.01)
        assert result_path.exists(), 'Smoke test did not finish'
        result = json.loads(result_path.read_text(encoding='utf-8'))
        assert result['ok'] == (not missing_expected), result
        if not missing_expected:
            assert result['verifier_unchanged'] and not result['dialogs']
            assert len(result['opened_reports']) == 1
            assert Path(result['opened_reports'][0]).is_file()
            assert result['navigation'] == {'material': True, 'tree': True, 'pdfs': True}
            assert {r['pdf'] for r in result['expected_results']} == {p.name for p in pdfs}
            if non_dimensional_reference:
                assert next(r for r in result['expected_results'] if r['pdf'] == pdfs[0].name)['dimension_pages'] == []
        else:
            assert 'AssertionError' in result['error']
    finally:
        try:
            if app.winfo_exists():
                app.bom_workflow.cancel()
                app.destroy()
        except tk.TclError:
            pass


def test_windows_package_keeps_shapely_metadata_for_ocr():
    # PaddleOCR checks shapely's metadata at OCR start; PyInstaller drops it.
    workflow = Path(__file__).parents[1] / '.github/workflows/package-windows.yml'
    assert '--copy-metadata shapely' in workflow.read_text(encoding='utf-8')
