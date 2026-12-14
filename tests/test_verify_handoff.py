"""Run workflow sends its All Parts report straight to Verification."""

from pathlib import Path
import tkinter as tk  # noqa: F401  (conftest keys the shared Tk interpreter on this name)
from unittest.mock import Mock

from desktop_app import PanelPartApp


def finished_run(app, monkeypatch, report):
    frame = app.bom_workflow
    for name in ('sync', 'navigate', 'open_report'):
        monkeypatch.setattr(frame, name, Mock())
    window = Mock(running=False, operation_ok=True, report_path=str(report),
                  result={'sources': [], 'records': []})
    window.winfo_exists.return_value = True
    frame.pdfs._all_parts_window = window
    frame._stage = 'report'
    frame.pipeline()
    return frame


def test_finished_run_loads_the_report_in_verification(monkeypatch, tmp_path):
    app = PanelPartApp()
    app.withdraw()
    try:
        app.panel_path = tmp_path / 'panel.dxf'
        start = Mock()
        monkeypatch.setattr(app, 'start_comparison', start)
        app.workflow_tabs.select(app.bom_workflow)
        frame = finished_run(app, monkeypatch, tmp_path / 'All Parts.pdf')
        assert app.verification_report_path == Path(tmp_path / 'All Parts.pdf')
        assert app.workflow_tabs.tab(app.workflow_tabs.select(), 'text') == 'Verification'
        start.assert_called_once_with()
        frame.open_report.assert_not_called()
    finally:
        app.destroy()


def test_without_a_panel_the_report_opens_and_can_be_sent_later(monkeypatch, tmp_path):
    app = PanelPartApp()
    app.withdraw()
    try:
        monkeypatch.setattr('desktop_app.filedialog.askopenfilenames', lambda **_: '')
        start = Mock()
        monkeypatch.setattr(app, 'start_comparison', start)
        frame = finished_run(app, monkeypatch, tmp_path / 'All Parts.pdf')
        frame.open_report.assert_called_once_with()
        assert 'Verify parts' in frame.status.get()
        start.assert_not_called()
        app.panel_path = tmp_path / 'panel.dxf'
        assert frame.verify_button.instate(['!disabled'])
        frame.verify_button.invoke()
        start.assert_called_once_with()
    finally:
        app.destroy()


def test_finished_run_keeps_existing_results_until_asked(monkeypatch, tmp_path):
    app = PanelPartApp()
    app.withdraw()
    try:
        app.panel_path = tmp_path / 'panel.dxf'
        app.results = [{'path': 'earlier.pdf'}]
        start = Mock()
        monkeypatch.setattr(app, 'start_comparison', start)
        frame = finished_run(app, monkeypatch, tmp_path / 'All Parts.pdf')
        start.assert_not_called()
        frame.open_report.assert_called_once_with()
        frame.verify_button.invoke()
        start.assert_called_once_with()
    finally:
        app.destroy()
