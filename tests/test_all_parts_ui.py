"""Desktop entry point uses background work and preserves existing approvals."""

from copy import deepcopy
import gc
from pathlib import Path
import queue
import threading
import tkinter as tk
from unittest.mock import Mock, patch

from all_parts_ui import AllPartsWindow
from comparison.all_parts import collect_parts, export_parts_bundle
from test_bom_workflow import connected_project, workflow, wait_ui


def test_closed_window_releases_tk_variables_on_the_ui_thread(workflow):
    _, frame = workflow
    owner = frame.pdfs
    window = owner._all_parts()
    watched = {id(window.status), id(window.extra_label)}
    deleted = []
    original = tk.Variable.__del__

    def record(variable):
        if id(variable) in watched:
            deleted.append(threading.get_ident())
        original(variable)

    with patch.object(tk.Variable, '__del__', record):
        window.destroy()
        owner._all_parts_window = None
        del window
        worker = threading.Thread(target=gc.collect)
        worker.start()
        worker.join(timeout=5)
    assert not worker.is_alive()
    assert deleted == [threading.get_ident()] * 2


def test_search_passes_a_snapshot_of_existing_project_references(workflow):
    _, frame = workflow
    window = frame.pdfs._all_parts()
    try:
        window._start = Mock()
        window._search()
        _, arguments = window._start.call_args.args
        assert arguments['project'] == frame.pdfs.project
        assert arguments['project'] is not frame.pdfs.project
        assert arguments['project']['items'] is not frame.pdfs.project['items']
    finally:
        window.destroy()


def test_all_parts_button_opens_for_current_project_and_worker_publishes(
    workflow, monkeypatch
):
    root, frame = workflow
    owner = frame.pdfs
    monkeypatch.setattr(
        'all_parts_ui.find_all_parts',
        lambda **kw: {
            **collect_parts(kw['bom_path']),
            'search_coverage': [],
            'indexed_pdfs': 0,
        },
    )
    owner._all_parts()
    window = owner._all_parts_window
    try:
        assert window.bom_path == owner.bom_path.get()
        window._search()
        wait_ui(root, lambda: not window.running)
        assert len(window.table.get_children()) == len(owner.project['items'])
        assert 'No PDF found' in window.status.get()
    finally:
        window.destroy()


def test_results_add_suggestions_without_overwriting_reviewed_pdf(workflow):
    _, frame = workflow
    owner = frame.pdfs
    before = deepcopy(owner.project)
    owner._all_parts()
    window = owner._all_parts_window
    try:
        result = collect_parts(owner.bom_path.get())
        candidate = dict(
            path='C:/a new reference.pdf',
            score=80,
            reason='Native exact identity',
            part_document=True,
            manual=True,
        )
        result['records'][0]['candidates'] = [candidate]
        window.result = result
        window._publish()
        assert candidate in owner.project['items'][0]['candidates']
        for old, current in zip(before['items'], owner.project['items']):
            assert old.get('confirmed_pdf') == current.get('confirmed_pdf')
            assert old.get('auto_pdf') == current.get('auto_pdf')
            assert all(c in current['candidates'] for c in old['candidates'])
    finally:
        window.destroy()


def test_report_search_updates_material_suggestions_and_coverage_before_sync(workflow):
    _, frame = workflow
    owner = frame.pdfs
    window = owner._all_parts()
    try:
        result = collect_parts(owner.bom_path.get(), material_report=owner.project['material_report'])
        record = next(r for r in result['records'] if r['origin'] == 'Outline material list')
        candidate = dict(path='C:/supplier drawing.pdf', score=80, reason='Exact model',
                         part_document=True, manual=True)
        record['candidates'] = [candidate]
        result.update(search_coverage=[dict(path='C:/Parts', status='cached')],
                      lookup_coverage=dict(native_text_complete=True), indexed_pdfs=123)
        window.result = result
        window._publish()
        frame.sync()
        assert candidate in frame.material.report['results'][0]['pdf_candidates']
        assert candidate in owner.project['material_report']['results'][0]['pdf_candidates']
        assert owner.project['lookup_coverage']['native_text_complete']
        assert owner.project['indexed_pdfs'] == 123
        assert owner.project['search_coverage'] == result['search_coverage']
    finally:
        window.destroy()


def test_all_parts_groups_alternatives_without_losing_qualified_pdfs(workflow):
    _, frame = workflow
    owner = frame.pdfs
    owner._all_parts()
    window = owner._all_parts_window
    try:
        window.result = collect_parts(owner.bom_path.get())
        candidates = [
            dict(path=f'C:/part-{n}.pdf', part_document=True, manual=True, score=n)
            for n in range(5)
        ]
        window.result['records'][0]['candidates'] = candidates
        window._populate()
        rows = window.table.get_children()
        assert len(rows) == len(window.result['records'])
        children = window.table.get_children(rows[0])
        assert len(children) == 3
        group = children[-1]
        assert '3 more matching PDFs' in window.table.item(group, 'text')
        assert len(window.paths) == 2
        window.table.focus(group)
        window.table.event_generate('<<TreeviewOpen>>')
        assert len(window.table.get_children(group)) == 3
        window.table.item(rows[0], open=True)
        window.table.item(group, open=True)
        selected = window.table.get_children(group)[1]
        window.table.selection_set(selected)
        window._populate()
        assert window.table.item(group, 'open')
        assert window.table.selection() == (selected,)
        assert [c['path'] for c in window.paths.values()] == [
            'C:/part-4.pdf',
            'C:/part-3.pdf',
            'C:/part-2.pdf',
            'C:/part-1.pdf',
            'C:/part-0.pdf',
        ]
        assert window.result['records'][0]['candidates'] == candidates
    finally:
        window.destroy()


def test_worker_failure_keeps_previous_results_and_export_cancel_is_atomic(
    workflow, monkeypatch
):
    root, frame = workflow
    owner = frame.pdfs
    owner._all_parts()
    window = owner._all_parts_window
    try:
        window.result = collect_parts(window.bom_path)
        previous = window.result
        monkeypatch.setattr(
            'all_parts_ui.find_all_parts',
            Mock(side_effect=ValueError('source changed')),
        )
        monkeypatch.setattr('all_parts_ui.messagebox.showerror', Mock())
        window._search()
        wait_ui(root, lambda: not window.running)
        assert window.result is previous
        assert 'source changed' in window.status.get()
    finally:
        window.destroy()


def test_import_pdf_without_project_reopens_all_rows_without_publishing(workflow, tmp_path, monkeypatch):
    root, frame = workflow
    result = collect_parts(frame.material.bom_path.get())
    report = tmp_path / 'All Parts.pdf'
    export_parts_bundle(result, report)
    before = deepcopy(frame.pdfs.project)
    monkeypatch.setattr('all_parts_ui.messagebox.showerror', Mock())
    monkeypatch.setattr('all_parts_ui.filedialog.askopenfilename', lambda **_: str(report))
    frame.import_report()
    window = frame.pdfs._all_parts_window
    try:
        wait_ui(root, lambda: not window.running)
        assert window.operation_ok, window.status.get()
        assert window.bom_path == ''
        assert len(window.table.get_children()) == len(result['records'])
        assert window.report_path == str(report.resolve())
        assert frame.pdfs.project == before
        assert window.search_button.instate(['disabled'])
        assert window.open_report_button.instate(['!disabled'])
        window.destroy()
        frame.pdfs.project = None
        frame.material.bom_path.set('')
        frame.import_report()
        window = frame.pdfs._all_parts_window
        wait_ui(root, lambda: not window.running)
        assert window.operation_ok and not frame.pdfs.project
    finally:
        window.destroy()


def test_workflow_report_failure_and_cancel_are_not_reported_as_success(workflow):
    root, frame = workflow
    window = frame.pdfs._all_parts()
    try:
        frame._stage = 'report'
        window.operation_ok = False
        window.status.set('Reference PDF changed')
        frame.pipeline()
        assert frame._stage is None
        assert 'not generated' in frame.status.get()
        assert 'Reference PDF changed' in frame.status.get()
        frame.sync()
        assert 'Reference PDF changed' in frame.status.get()
        frame._stage = 'report'
        window.cancel.clear()
        frame.cancel()
        assert window.cancel.is_set()
        assert frame._stage is None
    finally:
        window.destroy()
