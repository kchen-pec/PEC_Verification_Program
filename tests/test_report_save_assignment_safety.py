"""Keep original files and reviewed ownership safe across saves and reruns."""

import json
import os
import queue
from unittest.mock import Mock

import pytest

from comparison.assignment_review import restore_assignments
from comparison.detail_part import compare_all_details
from desktop_app import PanelPartApp
from input.pdf_dimensions import file_digest


@pytest.fixture
def app(tmp_path):
    app = object.__new__(PanelPartApp)
    panel, part = tmp_path / 'panel.dxf', tmp_path / 'part.json'
    panel.write_text('panel version 1')
    part.write_text('{"part_number": "original"}')
    dimension = dict(category='diameter', value=1, unit='inch', verified=True,
                     source={'handle': 'H1'})
    app.panel_path, app.panel_paths, app.part_paths = panel, [panel], [part]
    app.panel_data = {'details': {'A': {'measurements': [dimension]}}}
    data = dict(purpose='part_measurements', part_number='original', measurements=[dimension])
    app.results = [dict(path=str(part), part=data, error=None,
                        prepared_sha256=file_digest(part),
                        comparison=compare_all_details(app.panel_data, data))]
    app.pdf_review_sources, app.verification_report_path = {}, None
    app.nameplate_checks = Mock(report=lambda: {})
    app.manual_corrections = []
    app.component_assignments, app.component_reports = {}, {}
    app.comparison_scope, app.comparison_mode = 'all', 'displayed_values'
    app.discovery_tree = None
    return app


@pytest.mark.parametrize('source', ['panel', 'part', 'extraction', 'result', 'report'])
def test_report_cannot_replace_source(app, tmp_path, source):
    target = tmp_path / 'source.json'
    target.write_text('original data')
    if source == 'panel':
        app.panel_paths = [target]
    elif source == 'part':
        app.part_paths = [target]
    elif source == 'extraction':
        app.pdf_review_sources = {'review.json': str(target)}
    elif source == 'result':
        app.results[0]['path'] = str(target)
    else:
        app.verification_report_path = str(target)
    with pytest.raises(ValueError, match='separate from'):
        app._write_report(target.parent / '.' / target.name)
    assert target.read_text() == 'original data'


def test_failed_report_save_keeps_previous_report(app, tmp_path, monkeypatch):
    target = tmp_path / 'report.json'
    target.write_text('previous report')
    before = set(tmp_path.iterdir())
    monkeypatch.setattr('output.serialization.os.replace', Mock(side_effect=OSError('disk error')))
    with pytest.raises(OSError, match='disk error'):
        app._write_report(target)
    assert target.read_text() == 'previous report'
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize('change', ['unchanged', 'changed', 'missing', 'legacy'])
def test_assignment_fingerprints_survive_save_and_guard_restore(app, tmp_path, change):
    part = app.part_paths[0]
    mapping = {'A': {'measurements:H1': str(part)}}
    app._apply_component_assignments(mapping, reviewed=True)
    target = tmp_path / 'report.json'
    app._write_report(target)
    report = json.loads(target.read_text())
    assert report['assignment_part_sha256'] == {str(part): file_digest(part)}
    if change == 'unchanged':
        assert restore_assignments(report, app.panel_paths, app.panel_data, [str(part)]) == mapping
        return
    if change == 'changed':
        stamp = part.stat()
        part.write_text('{"part_number": "replaced"}')
        os.utime(part, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    elif change == 'missing':
        part.unlink()
    else:
        report.pop('assignment_part_sha256')
    with pytest.raises(ValueError, match='review component assignments again'):
        restore_assignments(report, app.panel_paths, app.panel_data, [part])


@pytest.mark.parametrize('assignment_first', [False, True])
@pytest.mark.parametrize('changed', [False, True])
def test_rerun_restores_ownership_only_for_unchanged_part(app, assignment_first, changed):
    part = app.part_paths[0]
    mapping = {'A': {'measurements:H1': str(part)}}
    app._apply_component_assignments(mapping, reviewed=True)
    if changed:
        part.write_text('replacement drawing')
    app.results[0]['prepared_sha256'] = file_digest(part)
    if assignment_first:
        app.results[0]['comparison']['reviewed_detail_assignment'] = ['A']
    app.worker_messages = queue.Queue()
    app.worker_messages.put(('done', app.panel_data, {}, app.results))
    for name in ('progress', 'compare_button', 'assign_button', 'status_label', '_populate_results'):
        setattr(app, name, Mock())
    app._poll_worker()
    if changed:
        assert app.component_assignments == {}
        assert app.component_reports == {}
        assert 'no longer match' in app.status_label.configure.call_args.kwargs['text']
    else:
        assert app.component_assignments == mapping
        assert app.component_reports['A']['status'] == 'PASS'


@pytest.mark.parametrize('missing', [False, True])
def test_changed_prepared_part_cannot_receive_reviewed_ownership(app, missing):
    part = app.part_paths[0]
    if missing:
        part.unlink()
    else:
        part.write_text('replacement drawing')
    with pytest.raises(ValueError, match='Part drawing (changed|unavailable)'):
        app._apply_component_assignments({'A': {'measurements:H1': str(part)}}, reviewed=True)
    assert app.component_assignments == {}


def test_save_dialog_reports_source_collision_without_success(app, monkeypatch):
    app.status_label = Mock()
    target = app.part_paths[0]
    original = target.read_bytes()
    monkeypatch.setattr('desktop_app.filedialog.asksaveasfilename', lambda **kw: str(target))
    error = Mock()
    monkeypatch.setattr('desktop_app.messagebox.showerror', error)
    app.save_report()
    error.assert_called_once()
    app.status_label.configure.assert_not_called()
    assert target.read_bytes() == original
