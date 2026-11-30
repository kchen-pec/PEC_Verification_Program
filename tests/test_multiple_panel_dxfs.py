"""Multiple native sheets stay visible, independent and tied to their sources."""

from copy import deepcopy
import json
from pathlib import Path
import queue
import threading
import tkinter as tk
from unittest.mock import Mock, patch

import ezdxf
import pytest

from comparison.assignment_review import restore_assignments
from comparison.detail_part import compare_all_details
from desktop_app import PanelPartApp
from grouping.details import extract_detail_measurements
from input.dxf import extract_dxf
from input.panels import combine_panel_details, panel_digest
from input.pdf_dimensions import file_digest
from test_dxf_regression import drawing


def sheet(path, name, value, units=1):
    drawing(path, [f'{value} DIA.'], units=units)
    document = ezdxf.readfile(path)
    for text in document.modelspace().query('TEXT'):
        if text.dxf.text == 'DETAIL A':
            text.dxf.text = name
    document.saveas(path)
    return path


def grouped(path):
    data = extract_detail_measurements(extract_dxf(path))
    data['source']['sha256'] = file_digest(path)
    return data


def worker(paths, part):
    app = object.__new__(PanelPartApp)
    app.panel_path, app.panel_paths = paths[0], paths
    app.part_paths = [part]
    app.pdf_review_sources = {}
    app.comparison_mode = 'displayed_values'
    app.comparison_scope = 'all'
    app.pdf_cancel_event = threading.Event()
    app.worker_messages = queue.Queue()
    return app


def completed(app):
    events = []
    while not app.worker_messages.empty():
        events.append(app.worker_messages.get_nowait())
    return events[-1], events


def test_repeated_detail_names_and_handles_are_not_overwritten(tmp_path):
    paths = []
    for index, (name, unit, value) in enumerate(
        [
            ('DETAIL AC', 1, 1),
            ('DETAIL AC', 4, 25.4),
            ('DETAIL AJ', 1, 2),
        ]
    ):
        folder = tmp_path / str(index)
        folder.mkdir()
        paths.append(sheet(folder / 'sheet.dxf', name, value, unit))
    documents = [grouped(path) for path in paths]
    original = deepcopy(documents)
    panel = combine_panel_details(documents)
    assert len(panel['details']) == 3
    assert len(panel['sources']) == 3
    assert documents == original
    details = list(panel['details'].values())
    assert [d['source']['cad_file'] for d in details] == [str(p) for p in paths]
    assert [d['measurements'][0]['unit'] for d in details] == [
        'inch',
        'mm',
        'inch',
    ]
    assert [d['measurements'][0]['value'] for d in details] == [1, 25.4, 2]
    assert (
        details[0]['measurements'][0]['source']['handle']
        == details[1]['measurements'][0]['source']['handle']
    )
    assert (
        len({name for name in panel['details'] if name.startswith('DETAIL AC')})
        == 2
    )
    assert 'DETAIL AJ' in panel['details']
    report = compare_all_details(
        panel,
        {
            'purpose': 'part_measurements',
            'part_number': 'ONE-INCH',
            'measurements': [
                {
                    'category': 'diameter',
                    'value': 1,
                    'unit': 'inch',
                    'verified': True,
                    'source': {'handle': 'P1'},
                }
            ],
        },
        comparison_mode='displayed_values',
    )
    assert [
        r['status']
        for name, r in report['results'].items()
        if name.startswith('DETAIL AC')
    ] == ['PASS', 'PASS']


def test_worker_compares_every_sheet_and_renders_its_own_source(tmp_path):
    paths = [
        sheet(tmp_path / f'sheet{n}.dxf', label, n)
        for n, label in enumerate(['DETAIL D', 'DETAIL AC', 'DETAIL AJ'], 1)
    ]
    original = [file_digest(p) for p in paths]
    part = tmp_path / 'part.json'
    part.write_text(
        json.dumps(
            {
                'purpose': 'part_measurements',
                'part_number': 'MONITOR',
                'measurements': [
                    {
                        'category': 'diameter',
                        'value': 3,
                        'unit': 'inch',
                        'verified': True,
                        'source': {'handle': 'P1'},
                    }
                ],
            }
        )
    )
    app = worker(paths, part)
    with patch('desktop_app.render_drawing_png', return_value=b'PNG') as render:
        app._run_comparison()
    done, events = completed(app)
    assert done[0] == 'done', done
    _, app.panel_data, images, app.results = done
    assert set(app.panel_data['details']) == {
        'DETAIL D',
        'DETAIL AC',
        'DETAIL AJ',
    }
    assert list(images) == ['DETAIL D', 'DETAIL AC', 'DETAIL AJ']
    assert [call.args[0] for call in render.call_args_list[:3]] == paths
    assert (
        app.results[0]['comparison']['results']['DETAIL AJ']['status'] == 'PASS'
    )
    assert set(app.results[0]['comparison']['results']) == set(images)
    assert (
        sum(e[0] == 'progress' and 'Reading panel DXF' in e[1] for e in events)
        == 3
    )
    assert [file_digest(p) for p in paths] == original
    app.component_reports = {}
    app.result_tree = Mock()
    app.result_tree.get_children.return_value = ()
    app.result_tree.insert.side_effect = lambda *a, **kw: kw['text']
    app.result_lookup = {}
    app.status_label, app.save_button = Mock(), Mock()
    app._populate_results()
    # Details without related parts are hidden; only AJ matches the part.
    assert app.detail_nodes == {'DETAIL AJ'}


@pytest.mark.parametrize('failure', ['invalid', 'cancel', 'changed'])
def test_no_partial_comparison_after_sheet_failure(tmp_path, failure):
    paths = [
        sheet(tmp_path / 'one.dxf', 'DETAIL D', 1),
        sheet(tmp_path / 'two.dxf', 'DETAIL AC', 2),
    ]
    if failure == 'invalid':
        paths[1].write_text('invalid DXF')
    app = worker(paths, tmp_path / 'part.json')
    read = extract_dxf

    def extract(path):
        result = read(path)
        if failure == 'cancel' and path == paths[0]:
            app.pdf_cancel_event.set()
        return result

    def render(*args, **kwargs):
        if failure == 'changed':
            paths[1].write_text('changed while comparing')
        return b'PNG'

    with patch('desktop_app.extract_dxf', side_effect=extract), patch(
        'desktop_app.render_drawing_png', side_effect=render
    ):
        app._run_comparison()
    done, events = completed(app)
    assert done[0] == ('cancelled' if failure == 'cancel' else 'fatal'), done
    assert not any(event[0] == 'done' for event in events)


def test_assignment_digest_checks_every_file_and_retains_single_file_reports(
    tmp_path,
):
    paths = [
        sheet(tmp_path / 'one.dxf', 'DETAIL D', 1),
        sheet(tmp_path / 'two.dxf', 'DETAIL AC', 2),
    ]
    panel = combine_panel_details([grouped(p) for p in paths])
    detail = panel['details']['DETAIL AC']
    handle = detail['measurements'][0]['source']['handle']
    part = str(tmp_path / 'part.json')
    Path(part).write_text('part version 1')
    mapping = {'DETAIL AC': {f'measurements:{handle}': part}}
    report = {
        'panel_sha256': panel_digest(paths),
        'component_assignments': mapping,
        'assignment_part_sha256': {part: file_digest(part)},
    }
    assert restore_assignments(report, paths, panel, [part]) == mapping
    assert panel_digest(paths[:1]) == file_digest(paths[0])
    assert panel_digest(paths[0]) == file_digest(paths[0])
    assert panel_digest(paths[::-1]) != report['panel_sha256']
    paths[1].write_text('changed second sheet')
    with pytest.raises(ValueError, match='exact panel'):
        restore_assignments(report, paths, panel, [part])


def test_picker_selects_multiple_sheets_and_cancel_preserves_selection(
    tmp_path,
):
    paths = [tmp_path / 'one.dxf', tmp_path / 'two.dxf']
    app = PanelPartApp()
    app.withdraw()
    try:
        with patch(
            'desktop_app.filedialog.askopenfilenames',
            return_value=tuple(map(str, paths)),
        ), patch.object(app.nameplate_checks, 'load_path_async') as load:
            app.choose_panel()
        assert app.panel_paths == paths and app.panel_path == paths[0]
        assert '2 panel DXFs' in app.panel_label.cget('text')
        load.assert_called_once_with(paths[0])
        app.component_assignments = {
            'DETAIL D': {'measurements:1': 'part.json'}
        }
        with patch('desktop_app.filedialog.askopenfilenames', return_value=()):
            app.choose_panel()
        assert app.panel_paths == paths and app.component_assignments
        app._manual_snapshots['panel'] = {'sha256': 'old'}
        with patch(
            'desktop_app.filedialog.askopenfilenames',
            return_value=(str(paths[1]),),
        ), patch.object(app.nameplate_checks, 'load_path_async'):
            app.choose_panel()
        assert app.panel_paths == [paths[1]]
        assert (
            not app.component_assignments and not app._manual_snapshots['panel']
        )
    finally:
        app.destroy()


def test_live_detail_highlight_and_saved_report_use_the_second_sheet(tmp_path):
    paths = [
        sheet(tmp_path / 'one.dxf', 'DETAIL D', 1),
        sheet(tmp_path / 'two.dxf', 'DETAIL AC', 2),
    ]
    part = tmp_path / 'part.json'
    part.write_text(
        json.dumps(
            {
                'purpose': 'part_measurements',
                'part_number': 'TEST',
                'measurements': [
                    {
                        'category': 'diameter',
                        'value': 2,
                        'unit': 'inch',
                        'verified': True,
                        'source': {'handle': 'P1'},
                    }
                ],
            }
        )
    )
    app = PanelPartApp()
    app.withdraw()
    app.panel_path, app.panel_paths, app.part_paths = paths[0], paths, [part]
    report = tmp_path / 'comparison.json'
    errors = []
    try:
        with patch(
            'desktop_app.render_drawing_png', return_value=b'PNG'
        ) as render, patch.object(app, '_show_png'), patch(
            'desktop_app.messagebox.showerror',
            side_effect=lambda *a, **kw: errors.append(a),
        ):
            app._run_comparison()
            app._poll_worker()
            node = next(
                i
                for i in app.result_tree.get_children()
                if app.result_lookup[i][1] == 'DETAIL AC'
            )
            app.result_tree.selection_set(node)
            app.show_selected()
            rows = app.tables['matched'].get_children()
            assert rows
            app.tables['matched'].selection_set(rows[0])
            app.highlight_selected_source(
                type('Event', (), {'widget': app.tables['matched']})()
            )
            assert render.call_args.args[0] == paths[1]
            assert render.call_args.kwargs['highlight_handles']
            with patch(
                'desktop_app.filedialog.asksaveasfilename',
                return_value=str(report),
            ):
                app.save_report()
            saved = json.loads(report.read_text())
            assert saved['panels'] == [
                {'path': str(p), 'sha256': file_digest(p)} for p in paths
            ]
            assert saved['panel_sha256'] == panel_digest(paths)
            assert saved['detail_sources']['DETAIL AC']['cad_file'] == str(
                paths[1]
            )
            assert saved['detail_statuses'].keys() == {'DETAIL D', 'DETAIL AC'}
            paths[1].write_text('changed after comparison')
            with patch('desktop_app.filedialog.asksaveasfilename') as choose:
                app.save_report()
            choose.assert_not_called()
            assert len(errors) == 1 and 'changed' in errors[0][1]
    finally:
        app.destroy()


def test_manual_correction_on_second_sheet_is_reused_only_for_unchanged_sources(
    tmp_path,
):
    paths = [
        sheet(tmp_path / 'one.dxf', 'DETAIL D', 1),
        sheet(tmp_path / 'two.dxf', 'DETAIL AC', 2),
    ]
    part = tmp_path / 'part.json'
    part.write_text(
        json.dumps(
            {
                'purpose': 'part_measurements',
                'part_number': 'TEST',
                'measurements': [],
            }
        )
    )
    app = worker(paths, part)
    app.component_assignments, app.component_reports = {}, {}
    app.manual_corrections = []
    with patch('desktop_app.render_drawing_png', return_value=b'PNG'):
        app._run_comparison()
        _, app.panel_data, _, app.results = completed(app)[0]
        app._apply_manual_correction(
            str(part),
            'DETAIL AC',
            'Panel',
            'measurements',
            0,
            {
                'value': 2.5,
                'unit': 'inch',
                'category': 'diameter',
                'feature': 'cutout diameter',
            },
            'Checked second sheet',
            True,
        )
        app._run_comparison()
        unchanged = completed(app)[0]
        assert unchanged[0] == 'done', unchanged
        assert (
            unchanged[1]['details']['DETAIL AC']['measurements'][0]['value']
            == 2.5
        )
        assert (
            unchanged[1]['details']['DETAIL D']['measurements'][0]['value'] == 1
        )
        sheet(paths[1], 'DETAIL AC', 3)
        app._run_comparison()
        changed = completed(app)[0]
        assert changed[0] == 'done', changed
        assert (
            changed[1]['details']['DETAIL AC']['measurements'][0]['value'] == 3
        )
