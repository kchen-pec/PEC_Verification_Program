"""Export the completed workflow PDF without another search or PDF rewrite."""

from copy import deepcopy
from pathlib import Path
import tkinter as tk
from unittest.mock import Mock

import pymupdf
import pytest

from comparison.all_parts import collect_parts, export_parts_bundle
from test_bom_workflow import connected_project, workflow, wait_ui


@pytest.fixture
def completed_report(workflow, tmp_path, monkeypatch):
    root, frame = workflow
    result = collect_parts(frame.pdfs.bom_path.get())
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = deepcopy(
        frame.pdfs.project['items'][0]['candidates']
    )
    report = tmp_path / 'completed-report.pdf'
    export_parts_bundle(result, report)
    window = frame.pdfs._all_parts()
    window.result, window.report_path = result, str(report)
    window.operation_ok = True
    monkeypatch.setattr('bom_workflow_ui.open_pdf', Mock())
    frame._stage = 'report'
    frame.pipeline()
    assert frame.export_report_button.instate(['!disabled'])
    yield root, frame, window, report
    if window.winfo_exists():
        window.destroy()


def test_export_button_is_on_the_workflow_page_and_enables_for_loaded_results(
    workflow,
):
    _, frame = workflow
    assert isinstance(frame.export_report_button, tk.Widget)
    assert frame.export_report_button.master == frame.open_report_button.master
    assert frame.export_report_button.cget('text') == 'Export All Parts PDF'
    assert frame.export_report_button.instate(['!disabled'])


def test_export_preserves_layout_links_and_inventory_after_result_window_is_closed(
    completed_report, tmp_path, monkeypatch
):
    _, frame, window, original = completed_report
    window.destroy()
    target = tmp_path / 'Westport - All Parts.pdf'
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: str(target)
    )
    monkeypatch.setattr(
        'all_parts_ui.find_all_parts',
        Mock(side_effect=AssertionError('Export must not search again')),
    )
    frame.export_report_button.invoke()
    assert target.read_bytes() == original.read_bytes()
    assert str(target) in frame.status.get()
    with pymupdf.open(target) as document:
        assert document.embfile_names() == ['PEC All Parts.json']
        assert all(page.rect.width > page.rect.height for page in document)
        assert any(
            document.xref_get_key(xref, 'A/URI')[1].startswith('file://')
            for page in document
            for xref, kind, *_ in page.annot_xrefs()
            if kind == pymupdf.PDF_ANNOT_LINK
        )


def test_canceling_export_does_not_change_the_completed_report(
    completed_report, monkeypatch
):
    _, frame, _, original = completed_report
    before, status = original.read_bytes(), frame.status.get()
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: ''
    )
    frame.export_report_button.invoke()
    assert original.read_bytes() == before
    assert frame.status.get() == status


@pytest.mark.parametrize('input_kind', ['source', 'part', 'outline'])
def test_export_cannot_overwrite_an_input_or_part_pdf(
    completed_report, monkeypatch, input_kind
):
    _, frame, window, _ = completed_report
    target = (
        window.result['sources'][0]['path']
        if input_kind == 'source'
        else window.result['records'][0]['candidates'][0]['path']
        if input_kind == 'part'
        else frame.parts.outline_path.get()
    )
    original = Path(target).read_bytes()
    error = Mock()
    monkeypatch.setattr('bom_workflow_ui.messagebox.showerror', error)
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: target
    )
    frame.export_report_button.invoke()
    assert Path(target).read_bytes() == original
    error.assert_called_once()
    assert 'separate from the source and part PDFs' in error.call_args.args[1]


@pytest.mark.parametrize('fault', ['locked', 'missing'])
def test_failed_export_preserves_an_existing_destination(
    completed_report, tmp_path, monkeypatch, fault
):
    _, frame, _, original = completed_report
    target = tmp_path / 'existing.pdf'
    target.write_bytes(b'previous report')
    if fault == 'missing':
        original.unlink()
    else:
        monkeypatch.setattr(
            'input.bom_sources.os.replace',
            Mock(side_effect=PermissionError('File is locked')),
        )
    before = set(tmp_path.iterdir())
    error = Mock()
    monkeypatch.setattr('bom_workflow_ui.messagebox.showerror', error)
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: str(target)
    )
    frame.export_report_button.invoke()
    assert target.read_bytes() == b'previous report'
    assert set(tmp_path.iterdir()) == before
    error.assert_called_once()


def test_export_of_last_report_does_not_interrupt_a_new_workflow(
    completed_report, tmp_path, monkeypatch
):
    _, frame, _, original = completed_report
    target = tmp_path / 'last-report.pdf'
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: str(target)
    )
    frame._stage = 'pdfs'
    frame.export_report_button.invoke()
    assert frame._stage == 'pdfs'
    assert target.read_bytes() == original.read_bytes()


def test_export_requires_a_pdf_destination(
    completed_report, tmp_path, monkeypatch
):
    _, frame, _, _ = completed_report
    target = tmp_path / 'wrong.txt'
    error = Mock()
    monkeypatch.setattr('bom_workflow_ui.messagebox.showerror', error)
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: str(target)
    )
    frame.export_report_button.invoke()
    assert not target.exists()
    error.assert_called_once()


def test_export_cannot_overwrite_inputs_selected_after_the_completed_run(
    completed_report, tmp_path, monkeypatch
):
    _, frame, window, _ = completed_report
    target = tmp_path / 'another-bom.pdf'
    original = Path(window.result['sources'][0]['path']).read_bytes()
    target.write_bytes(original)
    frame.material.bom_path.set(str(target))
    error = Mock()
    monkeypatch.setattr('bom_workflow_ui.messagebox.showerror', error)
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: str(target)
    )
    frame.export_report_button.invoke()
    assert target.read_bytes() == original
    error.assert_called_once()


@pytest.mark.parametrize('missing', [False, True])
def test_exporting_to_the_current_report_path_checks_it_exists(
    completed_report, monkeypatch, missing
):
    _, frame, _, report = completed_report
    before = report.read_bytes()
    if missing:
        report.unlink()
    error = Mock()
    monkeypatch.setattr('bom_workflow_ui.messagebox.showerror', error)
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: str(report)
    )
    frame.export_report_button.invoke()
    if missing:
        assert not report.exists()
        error.assert_called_once()
    else:
        assert report.read_bytes() == before
        error.assert_not_called()


def test_loaded_results_export_without_running_the_pipeline(
    workflow, tmp_path, monkeypatch
):
    root, frame = workflow
    target = tmp_path / 'All Parts.pdf'
    before = deepcopy(frame.pdfs.project)
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: str(target)
    )
    monkeypatch.setattr(
        'all_parts_ui.find_all_parts',
        Mock(side_effect=AssertionError('Must not search again')),
    )
    frame.export_report_button.invoke()
    window = frame.pdfs._all_parts_window
    try:
        assert window.running
        assert frame.export_report_button.instate(['disabled'])
        wait_ui(root, lambda: not window.running)
        assert window.operation_ok
        assert frame.report_path == str(target)
        assert frame.export_report_button.instate(['!disabled'])
        assert frame.open_report_button.instate(['!disabled'])
        assert frame.pdfs.project == before
        with pymupdf.open(target) as document:
            assert document.embfile_names() == ['PEC All Parts.json']
            assert any(page.get_links() for page in document)
        assert len(window.result['records']) > len(before['items'])
    finally:
        window.destroy()


def test_export_waits_for_results_and_for_background_work(workflow):
    _, frame = workflow
    frame.pdfs.project = None
    frame.sync()
    assert frame.export_report_button.instate(['disabled'])
    frame.pdfs.project = {'items': [{}]}
    frame.pdfs.running = True
    frame._update_export_button()
    assert frame.export_report_button.instate(['disabled'])
    frame.pdfs.running = False
    frame.pdfs.project = None


@pytest.mark.parametrize('event', [('error', 'File is locked'), ('canceled',)])
def test_failed_or_canceled_export_can_be_retried(
    workflow, tmp_path, monkeypatch, event
):
    _, frame = workflow
    window = frame.pdfs._all_parts()
    try:
        window.result = collect_parts(window.bom_path)
        frame._export_result = window.result
        window.running = True
        window.operation_ok = False
        frame._update_export_button()
        assert frame.export_report_button.instate(['disabled'])
        monkeypatch.setattr('all_parts_ui.messagebox.showerror', Mock())
        window.events.put(event)
        window._poll()
        assert frame.export_report_button.instate(['!disabled'])
        assert frame.report_path is None
    finally:
        window.destroy()


def test_search_results_can_be_exported_after_results_window_closes(
    workflow, tmp_path, monkeypatch
):
    root, frame = workflow
    window = frame.pdfs._all_parts()
    result = collect_parts(window.bom_path)
    result['report_roots'] = [str(tmp_path)]
    window.running = True
    window.events.put(('done', 'search', result))
    window._poll()
    window.destroy()
    assert frame._export_result is result
    target = tmp_path / 'searched.pdf'
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: str(target)
    )
    frame.export_report_button.invoke()
    window = frame.pdfs._all_parts_window
    try:
        wait_ui(root, lambda: not window.running)
        assert window.operation_ok
        assert frame.report_path == str(target)
    finally:
        window.destroy()


def test_loaded_results_export_refuses_a_changed_bom(
    workflow, tmp_path, monkeypatch
):
    _, frame = workflow
    Path(frame.pdfs.bom_path.get()).write_bytes(b'changed source')
    error = Mock()
    monkeypatch.setattr('bom_workflow_ui.messagebox.showerror', error)
    frame.export_report_button.invoke()
    try:
        error.assert_called_once()
        assert 'BOM changed' in error.call_args.args[1]
        assert frame.report_path is None
    finally:
        frame.pdfs._all_parts_window.destroy()


def test_loaded_results_export_protects_the_outline_input(
    workflow, monkeypatch
):
    _, frame = workflow
    path = Path(frame.parts.outline_path.get())
    before = path.read_bytes()
    error = Mock()
    monkeypatch.setattr('bom_workflow_ui.messagebox.showerror', error)
    monkeypatch.setattr(
        'bom_workflow_ui.filedialog.asksaveasfilename', lambda **kw: str(path)
    )
    frame.export_report_button.invoke()
    try:
        error.assert_called_once()
        assert path.read_bytes() == before
        assert not frame.pdfs._all_parts_window.running
    finally:
        frame.pdfs._all_parts_window.destroy()


def test_imported_report_enables_main_export_without_a_loaded_project(
    workflow, tmp_path, monkeypatch
):
    root, frame = workflow
    report = tmp_path / 'imported.pdf'
    result = collect_parts(frame.pdfs.bom_path.get())
    result['report_roots'] = [str(tmp_path)]
    export_parts_bundle(result, report)
    window = frame.pdfs._all_parts()
    frame.pdfs.project = None
    frame._update_export_button()
    assert frame.export_report_button.instate(['disabled'])
    try:
        window._start('import', dict(path=str(report)))
        wait_ui(root, lambda: not window.running)
        assert window.operation_ok
        assert frame.export_report_button.instate(['!disabled'])
        assert frame.pdfs.project is None
        target = tmp_path / 'copy.pdf'
        monkeypatch.setattr(
            'bom_workflow_ui.filedialog.asksaveasfilename',
            lambda **kw: str(target),
        )
        window.destroy()
        frame.export_report_button.invoke()
        assert target.read_bytes() == report.read_bytes()
    finally:
        if window.winfo_exists():
            window.destroy()


def test_new_search_exports_new_results_instead_of_the_previous_report(
    completed_report, tmp_path,
):
    _, frame, window, _ = completed_report
    result = collect_parts(window.bom_path)
    result['report_roots'] = [str(tmp_path)]
    window.events.put(('done', 'search', result))
    window._poll()
    assert frame.report_path is None
    assert frame.open_report_button.instate(['disabled'])
    assert frame.export_report_button.instate(['!disabled'])
    assert frame._export_result is result
