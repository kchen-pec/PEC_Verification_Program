"""The whole-panel workflow is reachable and keeps reviews explicit."""

from copy import deepcopy
from pathlib import Path
import threading
import time
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from comparison.panel_verification import review_source
from panel_verification_ui import PanelVerificationFrame
from test_panel_verification import state


@pytest.fixture
def frame(state):
    root = tk.Tk()
    root.withdraw()
    by_kind = {s['kind']: s['path'] for s in state['sources'].values()}
    owner = SimpleNamespace(
        _selected_panel_paths=lambda: [Path(by_kind['panel'])],
        verification_report_path=Path(by_kind['report']),
        results=[],
    )
    widget = PanelVerificationFrame(root, owner)
    widget.outline_path = by_kind['outline']
    widget.assessment = state
    widget._loaded_context = widget._context()
    widget.refresh()
    yield widget
    root.destroy()


def test_source_review_requires_explicit_save_with_identity_and_reason(frame):
    key = next(iter(frame.assessment['sources']))
    window, values, buttons = frame._form(
        'Review source',
        [
            ('project', 'Project', '', None),
            ('revision', 'Revision', '', None),
            ('sheets', 'Pages', '', None),
        ]
        + frame._review_fields(),
        lambda state, v: review_source(state, key, **v),
    )
    assert frame.assessment['sources'][key]['review'] == {}
    for name, text in dict(
        project='Pompano',
        revision='G',
        sheets='1,12',
        reviewer='Engineer',
        note='Checked project and source revision.',
    ).items():
        values[name].set(text)
    save = next(
        b
        for b in buttons.winfo_children()
        if b.cget('text') == 'Save reviewed decision'
    )
    save.invoke()
    deadline = time.monotonic() + 3
    while frame.busy and time.monotonic() < deadline:
        frame.update()
        time.sleep(0.01)
    assert frame.assessment['sources'][key]['review']['project'] == 'Pompano'
    assert not window.winfo_exists()


def test_inventory_groups_expand_and_scoped_selection_survives_refresh(frame):
    group = next(iter(frame._pending))
    frame._expand(group=group)
    row = next(
        row for row, value in frame._rows.items() if value[0] == 'feature'
    )
    frame.table.item(group, open=True)
    frame.table.selection_set(row)
    key = frame._rows[row]
    frame.refresh()
    assert key in {frame._rows[r] for r in frame.table.selection()}


def test_cancel_discards_worker_result_and_retains_previous_assessment(frame):
    started = threading.Event()
    finish = threading.Event()
    published = Mock()
    old = deepcopy(frame.assessment)

    def task(cancel, progress):
        started.set()
        finish.wait(2)
        return 'completed'

    frame._work(task, published)
    assert started.wait(1)
    frame.cancel()
    finish.set()
    deadline = time.monotonic() + 3
    while frame.busy and time.monotonic() < deadline:
        frame.update()
        time.sleep(0.01)
    assert not frame.busy
    published.assert_not_called()
    assert frame.assessment == old


def test_changed_selection_cannot_export_old_panel_as_current(frame):
    frame.owner._selected_panel_paths = lambda: [Path('different.dxf')]
    with pytest.raises(ValueError, match='current selected inputs'):
        frame.report()


def test_invalid_review_is_atomic_and_never_publishes_partial_changes(
    frame, monkeypatch
):
    errors = Mock()
    monkeypatch.setattr('panel_verification_ui.messagebox.showerror', errors)
    old = deepcopy(frame.assessment)

    def apply(state, values):
        state['history'].append({'invalid': 'must not be published'})
        raise ValueError('Unreadable source quantity')

    window, _, buttons = frame._form(
        'Review test', frame._review_fields(), apply
    )
    next(
        b
        for b in buttons.winfo_children()
        if b.cget('text') == 'Save reviewed decision'
    ).invoke()
    deadline = time.monotonic() + 3
    while frame.busy and time.monotonic() < deadline:
        frame.update()
        time.sleep(0.01)
    assert frame.assessment == old
    errors.assert_called_once()
    window.destroy()


def test_failing_callback_reports_error_and_keeps_polling(frame, monkeypatch):
    errors = Mock()
    monkeypatch.setattr('panel_verification_ui.messagebox.showerror', errors)

    def broken(result):
        raise RuntimeError('callback failed')

    frame._work(lambda cancel, progress: 'done', broken)
    deadline = time.monotonic() + 3
    while not errors.called and time.monotonic() < deadline:
        frame.update()
        time.sleep(0.01)
    errors.assert_called_once()
    assert not frame.busy
    published = Mock()
    frame._work(lambda cancel, progress: 'again', published)
    deadline = time.monotonic() + 3
    while not published.called and time.monotonic() < deadline:
        frame.update()
        time.sleep(0.01)
    published.assert_called_once_with('again')
