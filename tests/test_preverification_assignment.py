from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

import pytest

from comparison.bom_measurement_checks import numeric_part
from comparison.report_verification import compare_report_part, report_result_status
from desktop_app import PanelPartApp
from detail_assignment_ui import assignment_key, compare_selected
from input.pdf_dimensions import file_digest
from test_verification_speed import app_for, terminal, panel_data
from test_bom_pdf_inventory import make_pdf


def test_prepare_does_not_compare(tmp_path):
    panel, pdf = tmp_path / 'panel.dxf', tmp_path / 'part.pdf'
    panel.write_bytes(b'panel')
    make_pdf(pdf, ['ALL DIMENSIONS IN INCHES\n1.00 DIA.'])
    app = app_for(panel, pdf)
    app._prepare_only = True
    with patch('desktop_app.extract_dxf', return_value={}), patch(
        'desktop_app.extract_detail_measurements', return_value=panel_data()
    ), patch('desktop_app.render_drawing_png', return_value=b'PNG'), patch(
        'desktop_app.compare_all_details', side_effect=AssertionError('Verification before assignment')
    ):
        app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done', done
    assert done[3][0]['error'] is None
    assert done[3][0]['comparison']['results'] == {}
    assert done[3][0]['part_image'] == b'PNG'


def test_only_assigned_details_compared_and_changed_file_rejected(tmp_path):
    source = tmp_path / 'part.json'
    source.write_text('{}')
    result = dict(path=str(source), prepared_sha256=file_digest(source),
                  part={}, comparison={}, error=None)
    results = [result, dict(result, path=str(source), report_row={'id': 'unassigned'})]
    original = deepcopy(results)
    panel = dict(details={'A': {}, 'B': {}})
    with patch('detail_assignment_ui.validate_panel_sources'), patch(
        'comparison.detail_part.compare_all_details', return_value={'results': {'B': {}}, 'status': 'REVIEW'}
    ) as compare:
        output = compare_selected(panel, results, {assignment_key(result): ['B']}, 'verified', 'all')
        assert list(compare.call_args.args[0]['details']) == ['B']
        assert compare.call_count == 1
        assert output[1]['comparison']['results'] == {}
        from comparison.detail_matches import related_to_detail
        assert related_to_detail(output[0], 'B')
        assert not related_to_detail(output[0], 'A')
        assert results == original
        source.write_text('changed')
        with pytest.raises(ValueError, match='changed'):
            compare_selected(panel, results, {assignment_key(result): ['B']}, 'verified', 'all')


def test_assignment_window_and_removed_panel_tab(tmp_path, monkeypatch):
    from desktop_app import PanelPartApp
    from detail_assignment_ui import assign_before_verification
    from drawing_preview import ZoomablePreview

    app = PanelPartApp()
    app.withdraw()
    try:
        assert 'Whole Panel Verification' not in [app.verification_views.tab(t, 'text') for t in app.verification_views.tabs()]
        panel = tmp_path / 'panel.dxf'
        panel.write_bytes(b'panel')
        app.panel_path = panel
        app.panel_paths = [panel]
        names = ['DETAIL Z', 'REGION Model 196', 'DETAIL B', 'DETAIL AA',
                 'DETAIL A [sheet2.dxf]', 'DETAIL A', 'detail ab',
                 'DETAIL ZZ', 'DETAIL BA', 'DETAIL AZ']
        app.panel_data = {'details': dict.fromkeys(names, {})}
        app.panel_images = dict.fromkeys(names, b'preview')
        app.results = [dict(path=f'part{index}.pdf', part={'part_number': f'CS-{index}'}, error=None)
                       for index in (1, 2)]
        monkeypatch.setattr(ZoomablePreview, 'show_png', lambda *args: None)
        assign_before_verification(app)
        app.update_idletasks()
        window = next(w for w in app.winfo_children() if isinstance(w, tk.Toplevel))
        lists = [w for w in window.winfo_children() if isinstance(w, tk.Listbox)]
        assert lists[0].get(0, 'end') == (
            'DETAIL A', 'DETAIL A [sheet2.dxf]', 'DETAIL B', 'DETAIL Z',
            'DETAIL AA', 'detail ab', 'DETAIL AZ', 'DETAIL BA', 'DETAIL ZZ',
            'REGION Model 196')
        assert lists[1].curselection() == ()
        assert lists[1].cget('selectmode') == 'multiple'
        lists[1].selection_set(0, 1)
        navigation = next(w for w in window.winfo_children()
                          if any(isinstance(child, tk.ttk.Button) and child.cget('text') == 'Next Detail'
                                 for child in w.winfo_children()))
        next_button = next(w for w in navigation.winfo_children()
                           if isinstance(w, tk.ttk.Button) and w.cget('text') == 'Next Detail')
        next_button.invoke()
        assert lists[0].curselection() == (1,)
        assert lists[1].curselection() == ()
        assert not next_button.instate(['disabled'])
        lists[1].selection_set(1)
        previous_button = next(w for w in navigation.winfo_children()
                               if w.cget('text') == 'Previous Detail')
        previous_button.invoke()
        assert lists[1].curselection() == (0, 1)
        next_button.invoke()
        assert lists[1].curselection() == (1,)
        for _ in range(len(names) - 2):
            next_button.invoke()
        assert lists[0].curselection() == (len(names) - 1,)
        assert next_button.instate(['disabled'])
        window.destroy()
    finally:
        app.destroy()


@pytest.mark.parametrize('link_field', ['reviewed_detail_assignment', 'source_details'])
@pytest.mark.parametrize('keep_check', [True, False])
def test_results_hide_empty_details_and_keep_assigned_conflicts(tmp_path, link_field, keep_check):
    from unittest.mock import Mock
    from desktop_app import PanelPartApp
    from comparison.detail_matches import related_to_detail

    path = tmp_path / 'counter.json'
    path.write_text('{}')
    row = dict(id='counter', outline_tags=['NP3'],
               bom=dict(part_number='COUNTER', item='67', location='77'),
               verification_excluded_reason='Counter model conflicts with issued outline.')
    result = dict(path=str(path), prepared_sha256=file_digest(path), error=None,
                  part=dict(purpose='part_measurements', part_number='COUNTER', measurements=[]),
                  report_row=row, comparison={})
    panel = dict(details={name: {} for name in ('DETAIL A', 'DETAIL B', 'DETAIL C')})
    with patch('detail_assignment_ui.validate_panel_sources'):
        output = compare_selected(panel, [result],
            {assignment_key(result): ['DETAIL C']}, 'verified', 'all')
    check = output[0]['comparison']['results']['DETAIL C']
    assert check['status'] == 'REVIEW'
    assert not check['requirements_satisfied']
    assert not any(check['matched'].values())
    assert related_to_detail(output[0], 'DETAIL C')
    if not keep_check:
        output[0]['comparison']['results'] = {}
    output[0]['comparison'].pop('reviewed_detail_assignment')
    output[0]['comparison'][link_field] = ['DETAIL C']
    assert related_to_detail(output[0], 'DETAIL C') == keep_check
    app = object.__new__(PanelPartApp)
    app.panel_data = panel
    app.results = output
    app.component_reports = {}
    app.result_tree = Mock()
    app.result_tree.get_children.return_value = ()
    app.result_lookup = {}
    app.status_label = Mock()
    app.save_button = Mock()
    app._populate_results()
    inserted = app.result_tree.insert.call_args_list
    headings = [call.kwargs['text'] for call in inserted if call.args[0] == '']
    assert headings == (['DETAIL C'] if keep_check else ['Parts without a detail match'])
    assert list(panel['details']) == ['DETAIL A', 'DETAIL B', 'DETAIL C']
    assert any(call.kwargs.get('values', ('',))[0] == 'SOURCE CONFLICT' for call in inserted)
    status = app.status_label.configure.call_args.kwargs['text']
    assert f'{int(keep_check)} details with parts' in status
    assert f'{int(not keep_check)} references listed without a detail match' in status


def test_assigned_source_conflict_shows_its_values_but_never_passes():
    # Trumeter P12-4916 vs P12-491BC: both cutout sizes are printed in the PDF.
    from comparison.report_verification import report_result_status
    from grouping.details import extract_detail_measurements
    from input.dxf import extract_dxf
    from input.pdf_dimensions import extract_pdf_dimensions

    fixtures = Path(__file__).parent / 'fixtures' / 'real_drawings'
    pdf = fixtures / 'trumeter' / 'drawing.pdf'
    panel = extract_detail_measurements(extract_dxf(fixtures / 'swing-panel.dxf'))
    row = dict(id='counter', bom=dict(part_number='W-626-128', description='COUNTER'),
               verification_excluded_reason='Issued drawing lists another model.')
    result = dict(path=str(pdf), prepared_sha256=file_digest(pdf), error=None,
                  part=extract_pdf_dimensions(pdf, 'P', ocr_mode='never'),
                  report_row=row, comparison={})
    with patch('detail_assignment_ui.validate_panel_sources'):
        output = compare_selected(panel, [result], {assignment_key(result): ['DETAIL C']},
                                  'displayed_values', 'cutout_diameter')[0]
    check = output['comparison']['results']['DETAIL C']
    assert [r['display_key'][1] for r in check['matched']['measurements']] == [1.01, 1.46]
    assert not check['missing_from_part']['measurements']
    assert check['status'] == 'REVIEW' and not check['requirements_satisfied']
    assert not output['comparison']['matching_details']
    assert row['verification_excluded_reason'] in output['comparison']['notes']
    assert report_result_status(output, 'DETAIL C').startswith('SOURCE CONFLICT')


def test_detail_letters_sort_after_z_and_keep_duplicate_sheets_together():
    from input.panels import detail_sort_key
    names = ['DETAIL AB', 'REGION Model 210', 'DETAIL AA', 'DETAIL Z [2]',
             'DETAIL B', 'DETAIL A [sheet2.dxf]', 'DETAIL Z', 'DETAIL A',
             'DETAIL AZ', 'DETAIL BA']
    assert sorted(names, key=detail_sort_key) == [
        'DETAIL A', 'DETAIL A [sheet2.dxf]', 'DETAIL B', 'DETAIL Z',
        'DETAIL Z [2]', 'DETAIL AA', 'DETAIL AB', 'DETAIL AZ', 'DETAIL BA',
        'REGION Model 210']


def _poll_app(results):
    import queue
    from unittest.mock import Mock
    from desktop_app import PanelPartApp

    app = object.__new__(PanelPartApp)
    app.worker_messages = queue.Queue()
    app.worker_messages.put(('done', {'details': {}}, {}, results))
    for name in ('status_label', 'progress', 'pdf_button', 'abort_pdf_button',
                 'compare_button', 'assign_button', 'save_button', 'result_tree',
                 '_populate_results', '_apply_component_assignments'):
        setattr(app, name, Mock())
    app.result_tree.get_children.return_value = ()
    app.result_lookup = {}
    app.panel_paths = ['panel.dxf']
    app.component_assignments = {'DETAIL A': {'measurements:1': 'part.json'}}
    app.component_reports = {'DETAIL A': {}}
    return app


def test_prepare_again_keeps_assignments_and_reports_unreadable_dxf():
    app = _poll_app([dict(path='part.json', error=None, comparison={})])
    app._prepare_only = True
    with patch('detail_assignment_ui.assign_before_verification',
               side_effect=OSError('panel.dxf is locked')), \
            patch('desktop_app.messagebox.showerror') as error:
        app._poll_worker()
    assert app.component_assignments == {'DETAIL A': {'measurements:1': 'part.json'}}
    assert app.component_reports == {}
    error.assert_called_once()
    assert 'panel.dxf is locked' in error.call_args.args[1]


def test_verification_restores_previous_component_assignments():
    result = dict(path='part.json', error=None,
                  comparison={'reviewed_detail_assignment': ['DETAIL A']})
    app = _poll_app([result])
    with patch('desktop_app.restore_assignments', return_value={'DETAIL A': {}}) as restore:
        app._poll_worker()
    assert restore.call_args.args[0]['component_assignments'] == {
        'DETAIL A': {'measurements:1': 'part.json'}}
    app._apply_component_assignments.assert_called_once_with({'DETAIL A': {}})
    app._populate_results.assert_called_once_with()


def test_report_row_value_and_model_can_be_approved(tmp_path):
    from desktop_app import PanelPartApp
    from comparison.report_verification import report_result_status

    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['ALL DIMENSIONS IN INCHES\n1.00 DIA.'])
    reading = dict(id='c1', category='diameter', value=1.0, unit='inch',
                   display_value='1.00 DIA.', status='REVIEW',
                   source={'format': 'PDF', 'page': 1},
                   reason='OCR transcription needs review')
    part = dict(purpose='part_measurements', part_number='X-1',
                source={'format': 'PDF'}, measurements=[],
                unresolved_dimensions=[reading], thread_callouts=[])
    row = dict(id='r1', bom={'part_number': 'X-1', 'description': 'CONTROLLER'},
               reference_review_required=True,
               reference_review_notes=['Reference PDF requires model or dimension review'])
    first = dict(path=str(pdf), prepared_sha256=file_digest(pdf), error=None,
                 part=part, report_row=row, comparison={})
    second = deepcopy(first)  # another BOM row sharing the same PDF
    second['report_row']['id'] = 'r2'
    assignments = {assignment_key(r): ['DETAIL A'] for r in (first, second)}
    app = object.__new__(PanelPartApp)
    app.panel_data, app.comparison_mode, app.comparison_scope = panel_data(), 'displayed_values', 'all'
    app.component_assignments, app.component_reports = {}, {}
    app.manual_corrections, app._manual_snapshots = [], {'panel': {}, 'parts': {}}
    app._apply_component_assignments = lambda mapping: None
    with patch('detail_assignment_ui.validate_panel_sources'), patch(
        'desktop_app.validate_panel_sources'
    ):
        app.results = compare_selected(app.panel_data, [first, second], assignments,
                                       'displayed_values', 'all')
        app._reviewed_detail_parts = dict(parts=assignments)
        assert report_result_status(app.results[1], 'DETAIL A') != 'VALUES MATCH'
        app._apply_manual_correction(
            str(pdf), 'DETAIL A', 'Part', 'unresolved_dimensions', 0,
            dict(value=1.0, unit='inch', category='diameter', quantity=1,
                 feature='mounting hole'),
            'Checked page 1 and model X-1', True,
            result=app.results[1], model_confirmed=True,
        )
    untouched, approved = app.results
    check = approved['comparison']['results']['DETAIL A']
    assert check['status'] == 'PASS'
    assert report_result_status(approved, 'DETAIL A') == 'VALUES MATCH'
    assert approved['report_row']['reference_model_confirmation']['reason']
    assert untouched['report_row']['reference_review_required']
    assert untouched['part']['unresolved_dimensions'] == [reading]
    assert app.manual_corrections and app._manual_snapshots['parts'] == {}


def test_correction_keeps_report_rules_for_every_row_without_prior_verify(tmp_path):
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(b'%PDF-1.4 x')
    panel = dict(details={'DETAIL A': dict(source=dict(cad_file='p.dxf'), measurements=[
        dict(category='diameter', value=1.0, unit='inch', quantity=1,
             verified=True, source=dict(handle='H1'))])})

    def record(row_id, **extra):
        reading = dict(id='c1', category='diameter', value=1.0, unit='inch', quantity=1,
                       display_value='1.00 DIA.', status='REVIEW',
                       source=dict(format='PDF', page=1, extraction='native_text'))
        part = dict(purpose='part_measurements', part_number=row_id,
                    source=dict(format='PDF'), measurements=[],
                    unresolved_dimensions=[reading], thread_callouts=[])
        row = dict(id=row_id, bom=dict(part_number=row_id, description='CONTROLLER'), **extra)
        numeric, _ = numeric_part(part, all_dimensions=True)
        comparison = compare_report_part(panel, numeric, row, comparison_mode='displayed_values')
        comparison['page_coverage'] = dict(selected_pages=[1])
        return dict(path=str(pdf), prepared_sha256=file_digest(pdf), error=None,
                    part=part, report_row=row, comparison=comparison)

    app = object.__new__(PanelPartApp)
    app.panel_data = panel
    app.comparison_mode, app.comparison_scope = 'displayed_values', 'cutout_diameter'
    app.component_assignments, app.component_reports = {}, {}
    app.manual_corrections, app._manual_snapshots = [], {'panel': {}, 'parts': {}}
    app.results = [record('conflict', verification_excluded_reason='two models'), record('other')]
    with patch('desktop_app.validate_panel_sources'):
        app._apply_manual_correction(
            str(pdf), 'DETAIL A', 'Part', 'unresolved_dimensions', 0,
            dict(value=1.0, unit='inch', category='diameter', quantity=1, feature='hole'),
            'checked', True, result=app.results[0])
    conflict, other = app.results
    assert conflict['comparison']['results']['DETAIL A']['status'] == 'REVIEW'
    assert conflict['comparison']['matching_details'] == []
    assert report_result_status(other, 'DETAIL A') == 'VALUES MATCH'
    assert other['comparison']['page_coverage'] == dict(selected_pages=[1])
