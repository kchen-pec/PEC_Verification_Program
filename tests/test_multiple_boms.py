"""Two BOMs retain independent source rows through discovery and project reload."""

import json
from pathlib import Path
import tkinter as tk
from unittest.mock import patch

import pymupdf
import pytest

from bom_files_ui import BomFilesEditor
from comparison.bom_pdf_inventory import build_bom_inventory, validate_inventory
from input.bom_lookup import read_bom_rows
from input.bom_sources import prepare_bom, bom_paths, refresh_bom
from input.pdf_dimensions import file_digest
from project_samples import write_bom, native_items
from test_bom_workflow import workflow, connected_project, wait_ui


@pytest.fixture
def boms(tmp_path, monkeypatch):
    monkeypatch.setattr('input.bom_sources.BUNDLE_DIR', tmp_path / 'bom-cache')
    electrical, mechanical = tmp_path / 'Electrical BOM.pdf', tmp_path / 'Mechanical BOM.pdf'
    row = {'item': '1', 'quantity': '2', 'description': 'PILOT LIGHT', 'part_number': 'W-100-200',
           'location': 'PL1', 'manufacturer_info': 'ABB - CL-100R'}
    write_bom(electrical, [row])
    write_bom(mechanical, [dict(row, description='MOUNTING BRACKET', part_number='73-100-200-001',
                               location='BR1', manufacturer_info='MAKER - BR100')])
    return electrical, mechanical


def test_both_boms_keep_original_pages_duplicate_item_numbers_and_bytes(boms):
    before = [path.read_bytes() for path in boms]
    path = prepare_bom([*boms, boms[0]])
    rows = read_bom_rows(path)
    assert len(rows) == 2 and [row['item'] for row in rows] == ['1', '1']
    assert [row['page'] for row in rows] == [1, 2]
    assert [row['bom_source']['page'] for row in rows] == [1, 1]
    assert {row['bom_source']['path'] for row in rows} == set(map(str, boms))
    assert bom_paths(path) == list(map(str, boms))
    assert [path.read_bytes() for path in boms] == before
    assert prepare_bom([boms[0]]) == str(boms[0])
    assert 'bom_source' not in read_bom_rows(boms[0])[0]


def test_rows_are_not_collapsed_when_both_boms_have_identical_items(boms):
    boms[1].write_bytes(boms[0].read_bytes())
    rows = read_bom_rows(prepare_bom(boms))
    assert len(rows) == 2 and rows[0]['bom_source'] != rows[1]['bom_source']


def test_multipage_bom_preserves_original_page_numbers(boms):
    row = read_bom_rows(boms[0])[0]
    write_bom(boms[0], [row], pages=2)
    rows = read_bom_rows(prepare_bom(boms))
    assert [row['page'] for row in rows] == [1, 2, 3]
    assert [row['bom_source']['page'] for row in rows] == [1, 2, 1]


def test_either_source_change_invalidates_checks_and_refreshes_selection(boms):
    path = prepare_bom(boms)
    boms[1].write_bytes(boms[1].read_bytes() + b'\n')
    with pytest.raises(ValueError, match='BOM changed'):
        file_digest(path)
    root = tk.Tk()
    root.withdraw()
    try:
        variable = tk.StringVar(master=root, value=path)
        refresh_bom(variable)
        assert variable.get() != path
        assert len(read_bom_rows(variable.get())) == 2
    finally:
        root.destroy()


def test_saved_project_restores_missing_cache_and_rejects_wrong_row_origin(boms, tmp_path):
    path = prepare_bom(boms)
    project = build_bom_inventory(path, [], automatic_text=False)
    saved = json.loads(json.dumps(project))
    Path(path).unlink()
    Path(path).with_suffix('.json').unlink()
    validate_inventory(saved)
    assert file_digest(path) == saved['bom']['sha256']
    assert len(saved['bom']['sources']) == 2
    saved['items'][1]['bom']['bom_source']['page'] = 99
    with pytest.raises(ValueError, match='provenance'):
        validate_inventory(saved)


def test_corrupt_combined_pdf_is_rebuilt_and_unreadable_bom_is_not_silently_skipped(boms, tmp_path):
    path = Path(prepare_bom(boms))
    digest = file_digest(path)
    path.write_bytes(path.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='cache changed'):
        file_digest(path)
    assert file_digest(prepare_bom(boms)) == digest
    notes = tmp_path / 'Unreadable BOM.pdf'
    with pymupdf.open() as document:
        document.new_page().insert_text((50, 50), 'No BOM headings or rows')
        document.save(notes)
    with pytest.raises(ValueError, match='Unreadable BOM.pdf'):
        read_bom_rows(prepare_bom([boms[0], notes]))


def test_editor_adds_both_removes_one_and_opens_original_file(boms):
    root = tk.Tk()
    root.withdraw()
    try:
        variable = tk.StringVar(master=root)
        editor = BomFilesEditor(root, variable)
        with patch('bom_files_ui.filedialog.askopenfilenames', return_value=tuple(map(str, boms))):
            editor.add()
        assert editor.paths == list(map(str, boms))
        editor.listbox.selection_set(1)
        with patch('pdf_open_ui.open_pdf') as opened:
            editor.open_selected()
        opened.assert_called_once_with(str(boms[1]), editor)
        editor.listbox.selection_clear(0, 'end')
        editor.listbox.selection_set(0)
        editor.remove()
        assert variable.get() == str(boms[1])
        editor.listbox.selection_set(0)
        editor.remove()
        assert variable.get() == ''
    finally:
        root.destroy()


def test_bad_added_file_keeps_existing_selection(boms, tmp_path):
    root = tk.Tk()
    root.withdraw()
    try:
        variable = tk.StringVar(master=root, value=str(boms[0]))
        editor = BomFilesEditor(root, variable)
        with patch('bom_files_ui.messagebox.showerror') as error:
            editor._set([boms[0], tmp_path / 'missing.pdf'])
        error.assert_called_once()
        assert variable.get() == str(boms[0])
    finally:
        root.destroy()


def test_full_workflow_and_save_load_include_both_boms(workflow, boms, tmp_path, monkeypatch):
    from comparison.material_bom import compare_documents
    from comparison.part_discovery import read_nameplates
    root, frame = workflow
    original = frame.material.bom_path.get()
    old_count = len(read_bom_rows(original))
    monkeypatch.setattr('material_bom_ui.compare_documents', lambda a, b, **kw: compare_documents(
        a, b, recognize=lambda *_: native_items(a), cache_dir=tmp_path / 'material-cache', **kw))
    monkeypatch.setattr('part_discovery_ui.read_nameplates', lambda path, **kw: read_nameplates(
        path, recognize=lambda _: native_items(path, 3), cache_dir=tmp_path / 'outline-cache', **kw))
    with patch('bom_files_ui.filedialog.askopenfilenames', return_value=(str(boms[1]),)):
        frame.bom_files.add()
    assert frame.bom_files.paths == [original, str(boms[1])]
    frame.run()
    wait_ui(root, lambda: frame._stage is None and not any(tab.running for tab in (frame.material, frame.parts, frame.pdfs)), timeout=25)
    project = frame.pdfs.project
    assert project and len(project['items']) == old_count + 1, frame.status.get()
    assert {item['bom']['bom_source']['path'] for item in project['items']} == {original, str(boms[1])}
    assert [item['bom'] for item in project['items']] == frame.material.report['actual_bom']['rows']
    saved = tmp_path / 'both-boms-project.json'
    with patch('bom_pdf_ui.filedialog.asksaveasfilename', return_value=str(saved)):
        frame.save()
    assert len(json.loads(saved.read_text())['bom']['sources']) == 2
    frame.material.bom_path.set('')
    with patch('bom_pdf_ui.filedialog.askopenfilename', return_value=str(saved)):
        frame.load()
    wait_ui(root, lambda: not frame.pdfs.running)
    assert frame.bom_files.paths == [original, str(boms[1])]
    assert len(frame.pdfs.project['items']) == old_count + 1
