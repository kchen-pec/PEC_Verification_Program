"""Open the real PEC window and drive its nameplate widgets with temporary DXFs.

Run: python -m pytest tests/test_nameplate_checks_ui.py -v
Requires an interactive desktop. File pickers are replaced; calculations are real.
"""

import hashlib
import json
import time
from tkinter import ttk

import ezdxf
import pytest

from comparison.nameplate_checks import NAMEPLATE_REFERENCE
from desktop_app import PanelPartApp


@pytest.fixture(scope='module')
def app():
    window = PanelPartApp()
    errors = []
    window.report_callback_exception = lambda *error: errors.append(error)
    window.workflow_tabs.select(window.workflow_tabs.tabs()[0])
    window.verification_views.select(window.nameplate_checks)
    window.update()
    assert window.winfo_viewable()
    yield window
    window.destroy()
    assert not errors, errors


def button(frame, text):
    for child in frame.winfo_children():
        if isinstance(child, ttk.Button) and child.cget('text') == text:
            return child
        match = button(child, text)
        if match is not None:
            return match
    return None


@pytest.mark.parametrize(
    'label,unit,scale,x,y,holes,expected',
    [
        ('NP1', 1, 1, .235, .5, True, 'PASS'),
        ('NP1', 1, 1, .125, .5, True, 'FAIL'),
        ('NP1', 1, 1, .235, .4, True, 'FAIL'),
        ('NP1', 4, 25.4, .235, .5, True, 'PASS'),
        ('NP1', 0, 1, .235, .5, True, 'REVIEW'),
        ('NP1', 1, 1, .235, .5, False, 'REVIEW'),
        ('', 1, 1, .235, .5, True, 'PASS'),
    ],
    ids=['inch', 'center-is-not-rim', 'vertical-offset', 'metric',
         'unitless-confirmation', 'missing-holes', 'manual-outline'],
)
def test_nameplate_widgets(app, tmp_path, monkeypatch, label, unit, scale,
                           x, y, holes, expected):
    frame = app.nameplate_checks
    dialogs = []
    monkeypatch.setattr('nameplate_checks_ui.messagebox.showerror',
                        lambda *args: dialogs.append(args))
    doc = ezdxf.new()
    doc.units = unit
    model = doc.modelspace()
    model.add_lwpolyline([(0, 0), (2 * scale, 0),
                         (2 * scale, scale), (0, scale)], close=True)
    if label:
        model.add_text(label, dxfattribs={'insert': (.5 * scale, .5 * scale),
                                         'height': .1 * scale})
    if holes:
        for center in (x, 2 - x):
            model.add_circle((center * scale, y * scale), .11 * scale)
    source = tmp_path / 'plate.dxf'
    doc.saveas(source)
    original = source.read_bytes()
    frame.units.set('From DXF')
    monkeypatch.setattr('desktop_app.filedialog.askopenfilenames',
                        lambda **kwargs: (str(source),))
    app.choose_panel()
    deadline = time.monotonic() + 10
    while frame.drawing is None and time.monotonic() < deadline:
        app.update()
        time.sleep(.01)
    app.update()
    assert frame.table.get_children() == ('0',)
    assert frame.candidates[0]['identified'] == bool(label)
    assert 'Nameplate Checks' not in [app.workflow_tabs.tab(tab, 'text') for tab in app.workflow_tabs.tabs()]
    assert app.verification_views.tab(frame, 'text') == 'Nameplate Rule'
    if not label:
        assert frame.table.item('0', 'values')[1] == 'NOT SELECTED'
        frame.table.selection_set('0')
        button(frame, 'Check selected outlines').invoke()
        app.update()
    assert frame.table.item('0', 'values')[1] == expected
    if unit == 0:
        frame.units.set('inch')
        frame.units.event_generate('<<ComboboxSelected>>')
        app.update()
        assert frame.table.item('0', 'values')[1] == 'PASS'
    destination = tmp_path / 'report.json'
    monkeypatch.setattr('nameplate_checks_ui.filedialog.asksaveasfilename',
                        lambda **kwargs: str(destination))
    button(frame, 'Save nameplate report').invoke()
    app.update()
    report = json.loads(destination.read_text(encoding='utf-8'))
    assert report['reference'] == NAMEPLATE_REFERENCE
    assert report['sha256'] == hashlib.sha256(original).hexdigest()
    assert report['source'] == str(source)
    assert report['coverage_status'] == 'REVIEW'
    assert report['candidates'][0]['selected_as_nameplate']
    assert report['candidates'][0]['check']['status'] == (
        'PASS' if unit == 0 else expected)
    assert source.read_bytes() == original
    assert not dialogs
    button(frame, 'Recalculate rule').invoke()
    deadline = time.monotonic() + 10
    while frame.drawing is None and time.monotonic() < deadline:
        app.update()
        time.sleep(.01)
    assert frame.candidates[0]['selected_as_nameplate']
    assert frame.report()['source'] == str(app.panel_path)
    main_report = tmp_path / 'verification.json'
    monkeypatch.setattr('desktop_app.filedialog.asksaveasfilename',
                        lambda **kwargs: str(main_report))
    app.save_report()
    combined = json.loads(main_report.read_text(encoding='utf-8'))
    assert combined['nameplate_rule']['source_current']
    assert combined['nameplate_rule']['sha256'] == combined['panel_sha256']
    assert combined['nameplate_rule']['candidates'][0]['check']['status'] == (
        'PASS' if unit == 0 else expected)
    original_candidates = frame.candidates
    frame.candidates = original_candidates + [
        {'selected_as_nameplate': True, 'check': {'status': 'FAIL'}},
        {'selected_as_nameplate': True, 'check': {'status': 'REVIEW'}},
    ]
    assert frame.report()['status'] == 'FAIL'
    frame.candidates = original_candidates
    with source.open('ab') as changed:
        changed.write(b'\n')
    assert not frame.report()['source_current']
    assert frame.report()['status'] == 'REVIEW'
    assert not frame.report()['candidates']
