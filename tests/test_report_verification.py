"""All Parts reports feed independent, review-only checks into Verification."""

from copy import deepcopy
import json
from pathlib import Path
import threading
import tkinter as tk
from unittest.mock import Mock
import pymupdf
import pytest
from desktop_app import PanelPartApp
from comparison.all_parts import collect_parts, export_parts_bundle, import_parts_pdf
from comparison.report_verification import report_jobs, report_result_status
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from input.part import extract_part
from test_bom_pdf_inventory import make_bom, make_pdf
from test_dxf_regression import drawing
from test_verification_speed import app_for, terminal


@pytest.fixture
def report(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(
        bom,
        [
            ('W-100', 'ABB - CL-100R'),
            ('W-200', 'ABB - CL-100G'),
            ('W-300', ''),
            ('W-400', 'ABB - CL-400'),
            ('W-500', 'ABB - CL-100R'),
        ],
    )
    pdf = tmp_path / 'shared-catalogue.pdf'
    make_pdf(
        pdf,
        [
            'ABB CL-100R\nALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT',
            'ABB CL-100G\nALL DIMENSIONS IN INCHES\n1.250 DIA.\nCUTOUT',
            'ABB CL-400\nSupplier instructions without dimensions',
        ],
    )
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    for row, page in zip(result['records'], [1, 2, None, 3, 1]):
        if page:
            row['candidates'] = [
                dict(
                    path=str(pdf),
                    pages_hint=[page],
                    manual=True,
                    part_document=page != 3,
                    dimensional_pdf=page != 3,
                    content_sha256=file_digest(pdf),
                    score=100,
                )
            ]
    result['records'][0]['source_conflicts'] = ['Review source variant']
    path = tmp_path / 'All Parts.pdf'
    export_parts_bundle(result, path)
    return path, bom, pdf, result


def rewrite_report(source, target, change):
    with pymupdf.open(source) as doc:
        manifest = json.loads(doc.embfile_get('PEC All Parts.json'))
        change(manifest)
        doc.embfile_del('PEC All Parts.json')
        doc.embfile_add('PEC All Parts.json', json.dumps(manifest).encode())
        doc.save(target)
    return target


def test_jobs_keep_shared_pdf_pages_and_missing_rows_separate(report, tmp_path):
    path, bom, pdf, _ = report
    bom.unlink()
    jobs = report_jobs(path, tmp_path / 'imported')
    assert len(jobs) == 5
    assert [j.get('spec', {}).get('pages') for j in jobs] == [
        [1],
        [2],
        None,
        None,
        [1],
    ]
    assert jobs[0]['path'] == jobs[1]['path'] == str(pdf)
    assert jobs[2]['report_status'] == 'PDF MISSING'
    assert jobs[0]['report_row']['source_conflicts'] == [
        'Review source variant'
    ]
    assert [j['report_row']['bom']['part_number'] for j in jobs] == [
        'W-100',
        'W-200',
        'W-300',
        'W-400',
        'W-500',
    ]
    with pytest.raises(OSError):
        import_parts_pdf(path, tmp_path / 'strict')


@pytest.mark.parametrize('failure', ['missing', 'changed'])
def test_unavailable_references_are_rows_and_strict_import_still_rejects(
    report, tmp_path, failure
):
    path, _, pdf, _ = report
    if failure == 'missing':
        pdf.unlink()
    else:
        with pdf.open('ab') as f:
            f.write(b'new revision')
    jobs = report_jobs(path, tmp_path / 'imported')
    assert all(j.get('error') for j in jobs)
    assert jobs[0]['report_status'] == 'PDF UNAVAILABLE'
    with pytest.raises((OSError, ValueError)):
        import_parts_pdf(path, tmp_path / 'strict')


def test_invalid_duplicate_row_ids_are_rejected(report, tmp_path):
    path, _, _, _ = report
    changed = rewrite_report(
        path,
        tmp_path / 'bad.pdf',
        lambda m: m['records'][1].update(id=m['records'][0]['id']),
    )
    with pytest.raises(ValueError, match='Duplicate part row'):
        report_jobs(changed, tmp_path / 'imported')


def test_rejected_reference_is_not_checked(report, tmp_path, monkeypatch):
    path, _, pdf, _ = report

    def change(m):
        for row in m['records']:
            for c in row['candidates']:
                c['rejected'] = True

    changed = rewrite_report(path, tmp_path / 'rejected.pdf', change)
    read = Mock(side_effect=AssertionError('Rejected PDF must not be opened'))
    monkeypatch.setattr('comparison.all_parts.file_digest', read)
    jobs = report_jobs(changed, tmp_path / 'imported')
    assert jobs[0]['report_status'] == 'REJECTED'
    read.assert_not_called()


def test_report_ordinary_pdf_and_cancellation_fail_cleanly(tmp_path):
    plain = tmp_path / 'plain.pdf'
    make_pdf(plain, ['No inventory'])
    with pytest.raises(ValueError, match='no parts inventory'):
        report_jobs(plain, tmp_path / 'imported')
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        report_jobs(plain, tmp_path / 'imported', cancel=cancel)


def run_report(report, tmp_path, monkeypatch):
    path, _, _, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, Path('unrelated-old-part.pdf'))
    app.verification_report_path = path
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'state'))

    def read(path, number, **options):
        options['ocr_mode'] = 'never'
        return extract_part(path, number, **options)

    extract = Mock(side_effect=read)
    monkeypatch.setattr('desktop_app.extract_part', extract)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, events = terminal(app)
    assert done[0] == 'done', done
    return app, done, events, extract


def test_real_report_native_dimensions_compare_to_real_dxf_without_approval(
    report, tmp_path, monkeypatch
):
    _, done, events, extract = run_report(report, tmp_path, monkeypatch)
    results = done[3]
    assert len(results) == 5
    assert [report_result_status(r) for r in results] == [
        'VALUES MATCH',
        'NEEDS OCR',
        'PDF MISSING',
        'NO DIMENSIONED PDF',
        'VALUES MATCH',
    ]
    assert extract.call_count == 2
    assert all(
        call.kwargs['ocr_mode'] == 'cached' for call in extract.call_args_list
    )
    assert any(event[0] == 'partial' for event in events)
    assert results[0]['part']['part_number'] == 'W-100'
    assert results[4]['part']['part_number'] == 'W-500'
    assert results[0]['part'] is not results[4]['part']
    assert all(
        not v.get('verified')
        for v in results[0]['part']['unresolved_dimensions']
    )
    assert (
        results[0]['comparison']['results']['DETAIL A']['association_status']
        == 'UNCONFIRMED'
    )
    assert results[0]['report_row']['source_conflicts'] == [
        'Review source variant'
    ]


def test_shared_pdf_comparisons_reused_without_merging_rows(
    report, tmp_path, monkeypatch
):
    from comparison.detail_part import compare_all_details

    compare = Mock(wraps=compare_all_details)
    monkeypatch.setattr('comparison.detail_part.compare_all_details', compare)
    _, done, _, _ = run_report(report, tmp_path, monkeypatch)
    assert compare.call_count == 2
    first, last = done[3][0]['comparison'], done[3][4]['comparison']
    assert first is not last
    assert (
        first['part_number']
        == first['results']['DETAIL A']['part_number']
        == 'W-100'
    )
    assert (
        last['part_number']
        == last['results']['DETAIL A']['part_number']
        == 'W-500'
    )
    last['results']['DETAIL A']['status'] = 'changed'
    assert first['results']['DETAIL A']['status'] != 'changed'


def test_report_status_is_scoped_to_selected_detail():
    result = {
        'part': {'measurements': [{'value': 1}]},
        'comparison': {
            'results': {
                'DETAIL A': {'requirements_satisfied': True},
                'DETAIL B': {'status': 'MISSING'},
            }
        },
    }
    assert report_result_status(result) == 'VALUES MATCH'
    assert report_result_status(result, 'DETAIL B') == 'NO MATCH / REVIEW'


def test_material_row_keeps_manufacturer_model_as_its_visible_part_identity(
    report, tmp_path
):
    def change(manifest):
        row = manifest['records'][0]
        row['origin'] = 'Outline material list'
        row['bom'].update(
            part_number='', item='', manufacturer_info='SEL-2411A1A3A3A3A3A0440'
        )

    path = rewrite_report(report[0], tmp_path / 'material.pdf', change)
    jobs = report_jobs(path, tmp_path / 'imported')
    assert jobs[0]['spec']['part_number'] == 'SEL-2411A1A3A3A3A3A0440'


def test_shared_pdf_comparison_cache_keeps_component_feature_scopes_separate(
    report, tmp_path, monkeypatch
):
    panel = tmp_path / 'panel.dxf'
    panel.write_bytes(b'panel source')

    def change(manifest):
        for index, handle in ((0, 'A1'), (4, 'A2')):
            manifest['records'][index]['detail_links'] = {
                'panel_sha256': file_digest(panel),
                'details': {
                    'DETAIL A': {'requirements': {f'measurements:{handle}': 1}}
                },
            }

    path = rewrite_report(report[0], tmp_path / 'scoped.pdf', change)
    data = {
        'details': {
            'DETAIL A': {
                'region': {'x0': 0, 'y0': 0, 'x1': 10, 'y1': 10},
                'measurements': [
                    dict(
                        category='diameter',
                        value=value,
                        unit='inch',
                        verified=True,
                        source={'handle': handle},
                    )
                    for value, handle in ((0.875, 'A1'), (1.25, 'A2'))
                ],
            }
        }
    }
    monkeypatch.setattr('desktop_app.extract_dxf', lambda *_: {})
    monkeypatch.setattr(
        'desktop_app.extract_detail_measurements', lambda *_: deepcopy(data)
    )
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **kw: b'PNG'
    )
    app = app_for(panel, report[2])
    app.verification_report_path = path
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done'
    first, last = done[3][0], done[3][4]
    assert not first['error'] and not last['error']
    assert first['comparison']['results']['DETAIL A']['requirements_satisfied']
    assert not last['comparison']['results']['DETAIL A'][
        'requirements_satisfied'
    ]


def test_explicitly_outside_panel_sources_do_not_schedule_scan_ocr(
    report, tmp_path, monkeypatch
):
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])

    def change(manifest):
        for row in manifest['records']:
            row['detail_links'] = {
                'panel_sha256': file_digest(panel),
                'details': {},
            }

    path = rewrite_report(report[0], tmp_path / 'outside.pdf', change)
    modes = []

    def read(path, number, **options):
        modes.append(options['ocr_mode'])
        return extract_part(path, number, **options)

    monkeypatch.setattr('desktop_app.extract_part', read)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **kw: b'PNG'
    )
    app = app_for(panel, report[2])
    app.verification_report_path = path
    app._verification_read_scans = True
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done'
    assert modes == ['cached'] * 2
    assert all(
        not r['comparison'].get('needs_ocr')
        for r in done[3]
        if not r.get('error')
    )


def test_empty_details_are_hidden_but_unlinked_references_remain_visible(
    report, tmp_path, monkeypatch
):
    _, done, _, _ = run_report(report, tmp_path, monkeypatch)
    # All references fail: retain the source detail and the failed references.
    for result in done[3]:
        result['error'] = 'PDF unavailable'
    app = PanelPartApp()
    app.withdraw()
    try:
        app._show_png = Mock()
        app.worker_messages.put(done)
        app._poll_worker()
        roots = app.result_tree.get_children()
        assert len(roots) == 1
        assert app.result_tree.item(roots[0], 'text') == 'Parts without a detail match'
        assert len(app.result_tree.get_children(roots[0])) == 5
        assert app.panel_data['details']
        assert not app.detail_nodes
        assert not app.detail_results
        assert len(app.results) == 5
    finally:
        app.destroy()


def test_every_report_row_is_visible_even_without_a_related_footprint(
    report, tmp_path, monkeypatch
):
    _, done, _, _ = run_report(report, tmp_path, monkeypatch)
    app = PanelPartApp()
    app.withdraw()
    try:
        app._show_png = Mock()
        app.worker_messages.put(done)
        app._poll_worker()
        visible = {
            result['report_row']['id']
            for result, _ in app.result_lookup.values()
            if result is not None
        }
        assert visible == {'1', '2', '3', '4', '5'}
        assert (
            'references without a related footprint hidden'
            not in app.status_label.cget('text')
        )
        for row_id in ('2', '3', '4'):
            expected = report_result_status(
                next(r for r in done[3] if r['report_row']['id'] == row_id)
            )
            node = next(
                node
                for node, (result, name) in app.result_lookup.items()
                if result is not None
                and result['report_row']['id'] == row_id
                and name is None
            )
            app.result_tree.selection_set(node)
            app.show_selected()
            assert expected in app.detail_title.cget('text')
            assert app.tables['review'].get_children()
            assert not app.tables['matched'].get_children()
            assert not app.tables['missing'].get_children()
            assert app._preview_context is None
            assert not app._base_panel_preview
    finally:
        app.destroy()


def test_linked_and_missing_components_keep_their_sheet_in_a_multi_dxf_report(
    report, tmp_path, monkeypatch
):
    from comparison.component_assignment import requirements
    from grouping.details import extract_detail_measurements
    from input.dxf import extract_dxf

    paths = [tmp_path / 'first.dxf', tmp_path / 'second.dxf']
    for path in paths:
        drawing(path, ['.875 DIA.'])
    data = extract_detail_measurements(extract_dxf(paths[1]))
    requested = {
        key: item.get('quantity', 1)
        for key, (_, item) in requirements(data['details']['DETAIL A']).items()
    }

    def change(manifest):
        for index in (0, 2):
            manifest['records'][index]['detail_links'] = {
                'panel_sha256': file_digest(paths[1]),
                'details': {
                    'DETAIL A': {
                        'requirements': requested,
                        'role': 'control switch',
                    }
                },
            }

    source = rewrite_report(report[0], tmp_path / 'linked.pdf', change)
    worker = app_for(paths[0], report[2])
    worker.panel_paths = paths
    worker.verification_report_path = source
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **kw: b'PNG'
    )
    worker._run_comparison()
    done, _ = terminal(worker)
    assert done[0] == 'done', done
    name = 'DETAIL A [second.dxf]'
    assert done[3][0]['comparison']['source_details'] == [name]
    assert done[3][2]['comparison']['source_details'] == [name]
    app = PanelPartApp()
    app.withdraw()
    try:
        app._show_png = Mock()
        app.worker_messages.put(done)
        app._poll_worker()
        root = next(
            node
            for node in app.detail_nodes
            if app.result_lookup[node][1] == name
        )
        assert 'control switch' in app.result_tree.item(root, 'text')
        missing = next(
            node
            for node, (result, detail) in app.result_lookup.items()
            if result and result['report_row']['id'] == '3' and detail == name
        )
        app.result_tree.selection_set(missing)
        app.show_selected()
        assert 'control switch - PDF MISSING' in app.detail_title.cget('text')
        assert app.tables['missing'].get_children()
        assert not app.tables['matched'].get_children()
    finally:
        app.destroy()


def test_report_overview_keeps_shared_pdf_rows_distinct_and_never_pools_a_pass(
    report, tmp_path, monkeypatch
):
    _, done, _, _ = run_report(report, tmp_path, monkeypatch)
    from comparison.bom_measurement_checks import numeric_part
    from comparison.detail_part import compare_all_details

    panel = deepcopy(done[1])
    original = panel['details']['DETAIL A']['measurements'][0]
    panel['details']['DETAIL A']['measurements'].append(
        dict(original, value=1.25, source={'handle': 'EXTRA'})
    )
    for result in done[3]:
        if not result.get('error'):
            numeric, _ = numeric_part(result['part'], all_dimensions=True)
            result['comparison'] = compare_all_details(
                panel, numeric, comparison_mode='displayed_values'
            )
            result['comparison']['pdf_pages'] = result['part']['selected_pages']
            result['comparison']['source_details'] = ['DETAIL A']
    app = PanelPartApp()
    app.withdraw()
    try:
        app._show_png = Mock()
        app.worker_messages.put(('done', panel, done[2], done[3]))
        app._poll_worker()
        root = app.result_tree.get_children()[0]
        assert app.result_tree.item(root, 'values')[0] == 'REVIEW'
        assert len(app.result_tree.get_children(root)) == 3
        app.result_tree.selection_set(root)
        app.show_selected()
        rows = [r['item'] for r in app._table_rows['matched'].values()]
        assert {r['report_row_id'] for r in rows} == {'1', '2', '5'}
        assert {tuple(r['pdf_pages']) for r in rows} == {(1,), (2,)}
        child = app.result_tree.get_children(root)[1]
        app.result_tree.selection_set(child)
        app.show_selected()
        assert {
            r['item']['report_row_id']
            for r in app._table_rows['matched'].values()
        } == {'2'}
        render = Mock(return_value=b'highlighted')
        monkeypatch.setattr('desktop_app.render_drawing_png', render)
        item = next(iter(app._table_rows['matched'].values()))
        image = app._part_source_image(item, app.result_lookup[root][0])
        assert image[0] == b'highlighted'
        assert render.call_args.kwargs['page_number'] == 2
    finally:
        app.destroy()


def test_changed_pdf_during_comparison_invalidates_its_checks(
    report, tmp_path, monkeypatch
):
    path, _, pdf, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, pdf)
    app.verification_report_path = path

    def read(path, number, **options):
        options['ocr_mode'] = 'never'
        part = extract_part(path, number, **options)
        with Path(path).open('ab') as stream:
            stream.write(b'changed while processing')
        return part

    monkeypatch.setattr('desktop_app.extract_part', read)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done'
    assert all(r.get('error') for r in done[3])
    assert all(report_result_status(r) != 'VALUES MATCH' for r in done[3])


def test_report_results_ui_groups_related_rows_under_details_without_assigning_models(
    report, tmp_path, monkeypatch
):
    _, done, _, _ = run_report(report, tmp_path, monkeypatch)
    app = PanelPartApp()
    app.withdraw()
    try:
        previous = {'DETAIL A': {'measurements:1': 'old-part.pdf'}}
        app.component_assignments = deepcopy(previous)
        app.worker_messages.put(done)
        assign = Mock(
            side_effect=AssertionError(
                'Report import must not assign physical parts'
            )
        )
        monkeypatch.setattr('desktop_app.suggest_assignments', assign)
        app._poll_worker()
        assert len(app.result_tree.get_children()) == 2
        detail = app.result_tree.get_children()[0]
        assert app.result_tree.item(detail, 'text') == 'DETAIL A'
        children = app.result_tree.get_children(detail)
        assert len(children) == 2
        assert {
            app.result_lookup[c][0]['report_row']['bom']['part_number']
            for c in children
        } == {'W-100', 'W-500'}
        assert (
            app.result_tree.item(children[0], 'values')[0].startswith('SOURCE CONFLICT')
        )
        assert len(app.results) == 5
        assert all(
            app.result_tree.item(row, 'values')[1] == 'Needs review'
            for row in app.result_tree.get_children()
        )
        assert app.component_assignments == previous
        assert app.assign_button.instate(['disabled'])
        assert '5 part rows' in app.status_label.cget('text')
        assert app.save_button.instate(['!disabled'])
    finally:
        app.destroy()


def test_import_button_starts_report_verification_and_prompts_for_dxf(
    report, monkeypatch
):
    path, _, _, _ = report
    app = PanelPartApp()
    app.withdraw()
    try:
        monkeypatch.setattr(
            'desktop_app.filedialog.askopenfilename', lambda **k: str(path)
        )
        app.choose_panel = Mock(
            side_effect=lambda: setattr(app, 'panel_path', Path('chosen.dxf'))
        )
        app.start_comparison = Mock()
        app.verification_import_button.invoke()
        app.choose_panel.assert_called_once()
        assert app.verification_report_path == path
        app.start_comparison.assert_called_once()
        assert app.workflow_tabs.index(app.workflow_tabs.select()) == 0
        assert app.bom_workflow.pdfs.project is None
    finally:
        app.destroy()


def test_add_part_drawings_recognizes_report_without_starting_verification(report, monkeypatch):
    path, _, _, _ = report
    app = PanelPartApp()
    app.withdraw()
    try:
        monkeypatch.setattr('desktop_app.filedialog.askopenfilenames', lambda **k: (str(path),))
        app.start_comparison = Mock()
        app.add_parts()
        assert app.verification_report_path == path
        assert path not in app.part_paths
        assert app.fast_report_pages.get()
        app.start_comparison.assert_not_called()
    finally:
        app.destroy()


def test_report_previously_added_as_drawing_expands_into_parts(report, tmp_path, monkeypatch):
    path, _, _, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, path)
    app._prepare_only = True
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'state'))
    monkeypatch.setattr('desktop_app.render_drawing_png', lambda *a, **k: b'PNG')
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done', done
    assert len(done[3]) == 5
    valid = [r for r in done[3] if not r.get('error')]
    assert valid
    assert all(Path(r['path']) != path for r in valid)
    assert all(r['comparison']['results'] == {} for r in valid)
    assert all('report_row' in r for r in done[3])


def test_broken_reference_does_not_block_another_pdf(
    report, tmp_path, monkeypatch
):
    path, bom, pdf, result = report
    other = tmp_path / 'other.pdf'
    make_pdf(other, ['ABB CL-400\nALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT'])

    def change(m):
        m['records'][3]['candidates'] = [deepcopy(m['records'][0]['candidates'][0])]
        m['records'][3]['report_skip_reason'] = ''
        m['records'][3]['candidates'][0].update(
            path=str(other),
            content_path=str(other),
            content_sha256=file_digest(other),
            pages_hint=[1],
        )

    updated = rewrite_report(path, tmp_path / 'mixed.pdf', change)
    pdf.unlink()
    _, done, _, _ = run_report(
        (updated, bom, pdf, result), tmp_path, monkeypatch
    )
    assert done[3][0]['error']
    assert report_result_status(done[3][3]) == 'VALUES MATCH'


@pytest.mark.parametrize('pages', [[999], [True], '1-2'])
def test_bad_page_selection_is_an_individual_failure(
    report, tmp_path, monkeypatch, pages
):
    path, bom, pdf, result = report
    updated = rewrite_report(
        path,
        tmp_path / 'bad-pages.pdf',
        lambda m: m['records'][1]['candidates'][0].update(pages_hint=pages),
    )
    _, done, _, _ = run_report(
        (updated, bom, pdf, result), tmp_path, monkeypatch
    )
    assert done[3][1]['error']
    assert report_result_status(done[3][0]) == 'VALUES MATCH'


def test_pdf_page_alternatives_remain_independent_references(
    report, tmp_path, monkeypatch
):
    path, bom, pdf, result = report

    def change(m):
        alternative = deepcopy(m['records'][0]['candidates'][0])
        alternative['pages_hint'] = [2]
        m['records'][0]['candidates'].append(alternative)

    updated = rewrite_report(path, tmp_path / 'alternatives.pdf', change)
    _, done, _, _ = run_report(
        (updated, bom, pdf, result), tmp_path, monkeypatch
    )
    assert len(done[3]) == 6
    assert [r['report_row']['id'] for r in done[3]] == ['1', '1', '2', '3', '4', '5']
    assert report_result_status(done[3][0]) == 'VALUES MATCH'
    assert done[3][0]['report_row']['reference_pdf']['pages'] != done[3][1]['report_row']['reference_pdf']['pages']
    from detail_assignment_ui import assignment_key
    assert assignment_key(done[3][0]) != assignment_key(done[3][1])


@pytest.mark.parametrize('missing', [False, True])
def test_all_distinct_part_pdfs_import_without_duplicate_jobs(report, tmp_path, missing):
    path, _, pdf, _ = report
    alternative = tmp_path / 'alternate-mounting.pdf'
    make_pdf(alternative, ['ABB CL-100R\nALL DIMENSIONS IN INCHES\n1.00 DIA.\nCUTOUT'])

    def change(manifest):
        candidates = manifest['records'][0]['candidates']
        candidate = dict(deepcopy(candidates[0]), path=str(alternative),
                         content_path=str(alternative), content_sha256=file_digest(alternative))
        candidates.extend([candidate, deepcopy(candidate), deepcopy(candidates[0])])

    updated = rewrite_report(path, tmp_path / 'multiple-pdfs.pdf', change)
    if missing:
        alternative.unlink()
    jobs = report_jobs(updated, tmp_path / 'imported')
    first_part = [job for job in jobs if job['report_row']['id'] == '1']
    assert len(first_part) == 2
    assert [job['path'] for job in first_part] == [str(pdf), str(alternative)]
    assert not first_part[0].get('error')
    assert bool(first_part[1].get('error')) == missing
    assert first_part[0]['report_row']['reference_pdf']['path'] == str(pdf)
    assert first_part[1]['report_row']['reference_pdf']['path'] == str(alternative)
    assert first_part[0]['report_row'] is not first_part[1]['report_row']


def test_scanned_values_remain_possible_matches(report, tmp_path, monkeypatch):
    path, _, pdf, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, pdf)
    app.verification_report_path = path
    app._verification_read_scans = True
    part = dict(
        purpose='part_measurements',
        part_number='temporary',
        source=dict(format='PDF', pdf_file=str(pdf)),
        measurements=[],
        unresolved_dimensions=[
            dict(
                category='diameter',
                value=0.875,
                unit='inch',
                verified=False,
                source=dict(extraction='ocr'),
            )
        ],
    )

    def extract(path, number, **options):
        value = deepcopy(part)
        if options['ocr_mode'] == 'cached':
            value['unresolved_dimensions'] = []
            value['pages'] = [{'needs_ocr': True, 'ocr_attempted': False}]
        else:
            value['pages'] = [{'needs_ocr': True, 'ocr_attempted': True}]
        return value

    monkeypatch.setattr('desktop_app.extract_part', extract)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done'
    assert report_result_status(done[3][0]) == 'POSSIBLE MATCH'
    assert done[3][0]['part']['unresolved_dimensions'][0]['verified'] is False


@pytest.mark.parametrize('ocr_failure', [False, True])
@pytest.mark.parametrize(
    'scan_issues',
    [
        [],
        ['MuPDF page diagnostics: convert gray to alpha for image mask'],
        [
            'PDF required repair or reported missing objects on open; inspect page evidence',
            'MuPDF diagnostics: source warning',
        ],
        ['OCR unavailable for this source'],
        ['No text recovered; inspect this page manually'],
    ],
)
def test_optional_ocr_runs_after_all_readable_checks_and_keeps_rows(
    report, tmp_path, monkeypatch, ocr_failure, scan_issues
):
    app, _, _, _ = run_report(report, tmp_path, monkeypatch)
    app._verification_read_scans = True
    modes = []

    def read(path, number, **options):
        mode = options.pop('ocr_mode')
        modes.append(mode)
        if mode == 'auto':
            partials = [
                event
                for event in app.worker_messages.queue
                if event[0] == 'partial'
            ]
            assert partials and len(partials[-1][3]) == 5
            if ocr_failure:
                raise RuntimeError('OCR unavailable for this source')
        part = extract_part(path, number, ocr_mode='never', **options)
        if mode == 'auto':
            for page in part['pages']:
                page.update(ocr_attempted=True, issues=scan_issues)
        return part

    monkeypatch.setattr('desktop_app.extract_part', read)
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done' and len(done[3]) == 5
    assert modes[:2] == ['cached'] * 2
    assert all(mode == 'auto' for mode in modes[2:])
    assert len(modes) == (5 if ocr_failure else 4)
    assert done[3][0]['part']['part_number'] == 'W-100'
    assert done[3][4]['part']['part_number'] == 'W-500'
    assert report_result_status(done[3][0]) == 'VALUES MATCH'
    assert not done[3][0]['error']
    if ocr_failure:
        assert 'OCR unavailable' in done[3][0]['comparison']['ocr_error']
        assert done[3][0]['comparison']['needs_ocr']
    else:
        assert done[3][0]['comparison']['needs_ocr'] == (
            bool(scan_issues)
            and not scan_issues[0].startswith(
                ('MuPDF ', 'PDF required repair ')
            )
        )
        assert done[3][0]['part']['pages'][0]['issues'] == scan_issues


def test_incremental_report_keeps_selection_and_cancel_cannot_export_unfinished_batch(
    report, tmp_path, monkeypatch
):
    _, done, _, _ = run_report(report, tmp_path, monkeypatch)
    app = PanelPartApp()
    app.withdraw()
    try:
        assert not app.read_scanned_pdfs.get()
        app._show_png = Mock()
        app.after = Mock()
        app.comparison_running = True
        app.verification_report_path = report[0]
        app.worker_messages.put(('partial', *done[1:]))
        app._poll_worker()
        assert app.comparison_running
        assert app.save_button.instate(['disabled'])
        root = app.result_tree.get_children()[0]
        child = app.result_tree.get_children(root)[1]
        app.result_tree.selection_set(child)
        selected = app.result_lookup[child][0]['report_row']['id']
        app.worker_messages.put(('partial', *done[1:]))
        app._poll_worker()
        restored = app.result_tree.selection()[0]
        assert app.result_lookup[restored][0]['report_row']['id'] == selected
        app.worker_messages.put(('cancelled',))
        app._poll_worker()
        assert not app.comparison_running
        assert len(app.results) == 5
        assert app.save_button.instate(['disabled'])
        assert 'canceled' in app.status_label.cget('text')
    finally:
        app.destroy()


def test_cancellation_during_report_check_does_not_publish_partial_results(
    report, tmp_path, monkeypatch
):
    path, _, pdf, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, pdf)
    app.verification_report_path = path

    def read(path, number, **options):
        app.pdf_cancel_event.set()
        raise PdfExtractionCancelled('Canceled')

    monkeypatch.setattr('desktop_app.extract_part', read)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'cancelled'


def test_report_save_preserves_row_context_and_no_placement_approvals(
    report, tmp_path, monkeypatch
):
    _, done, _, _ = run_report(report, tmp_path, monkeypatch)
    app = PanelPartApp()
    app.withdraw()
    try:
        app.panel_path = tmp_path / 'panel.dxf'
        app.panel_paths = [app.panel_path]
        app.component_assignments = {
            'DETAIL A': {'measurements:1': 'old-part.pdf'}
        }
        app.worker_messages.put(done)
        app._poll_worker()
        target = tmp_path / 'checks.json'
        monkeypatch.setattr(
            'desktop_app.filedialog.asksaveasfilename', lambda **k: str(target)
        )
        app.save_report()
        saved = json.loads(target.read_text())
        assert len(saved['parts']) == 5
        assert [
            r['report_row']['bom']['part_number'] for r in saved['parts']
        ] == ['W-100', 'W-200', 'W-300', 'W-400', 'W-500']
        assert (
            saved['component_assignments'] == {}
            and saved['component_reports'] == {}
        )
        assert saved['comparison_scope'] == 'all'
        assert 'old-part.pdf' not in target.read_text()
    finally:
        app.destroy()


def test_report_compares_all_selected_dxf_sheets(report, tmp_path, monkeypatch):
    path, _, pdf, _ = report
    first, second = tmp_path / 'one.dxf', tmp_path / 'two.dxf'
    drawing(first, ['.875 DIA.'])
    drawing(second, ['1.250 DIA.'])
    app = app_for(first, pdf)
    app.panel_paths = [first, second]
    app.verification_report_path = path

    def read(path, number, **options):
        options['ocr_mode'] = 'never'
        return extract_part(path, number, **options)

    monkeypatch.setattr('desktop_app.extract_part', read)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done'
    assert report_result_status(done[3][0]) == 'VALUES MATCH'
    assert report_result_status(done[3][1]) == 'VALUES MATCH'
    assert len(done[3][0]['comparison']['results']) == 2


def test_native_linear_values_are_compared_but_not_approved():
    from comparison.bom_measurement_checks import numeric_part

    part = dict(
        measurements=[],
        unresolved_dimensions=[
            dict(
                category='linear',
                value=130.8,
                unit='mm',
                verified=False,
                source=dict(extraction='native_text'),
            )
        ],
    )
    previous = deepcopy(part)
    default, _ = numeric_part(part)
    all_dimensions, accepted = numeric_part(part, all_dimensions=True)
    assert not default['measurements']
    assert accepted and all_dimensions['measurements'][0]['value'] == 130.8
    assert all_dimensions['measurements'][0]['verified'] is False
    assert part == previous


def test_report_input_changed_during_comparison_is_rejected(
    report, tmp_path, monkeypatch
):
    path, _, pdf, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, pdf)
    app.verification_report_path = path

    def read(pdfpath, number, **options):
        options['ocr_mode'] = 'never'
        part = extract_part(pdfpath, number, **options)
        with path.open('ab') as stream:
            stream.write(b'changed report')
        return part

    monkeypatch.setattr('desktop_app.extract_part', read)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'fatal' and 'report changed' in done[1]


@pytest.mark.parametrize(
    'filename', ['relative.pdf', 'https://example.invalid/part.pdf']
)
def test_invalid_active_link_paths_are_rejected(report, tmp_path, filename):
    path, _, _, _ = report
    changed = rewrite_report(
        path,
        tmp_path / 'unsafe.pdf',
        lambda m: m['records'][0]['candidates'][0].update(path=filename),
    )
    with pytest.raises(ValueError, match='absolute PDF'):
        report_jobs(changed, tmp_path / 'imported')


def test_declared_reference_sha_is_used_even_without_content_sha(
    report, tmp_path
):
    path, _, pdf, _ = report

    def change(m):
        for row in m['records']:
            for c in row['candidates']:
                c['sha256'] = c.pop('content_sha256')

    changed = rewrite_report(path, tmp_path / 'sha.pdf', change)
    jobs = report_jobs(changed, tmp_path / 'imported')
    assert jobs[0]['spec']['sha256'] == file_digest(pdf)


def test_canceling_report_chooser_preserves_current_inputs(monkeypatch):
    app = PanelPartApp()
    app.withdraw()
    try:
        app.part_paths = [Path('old.pdf')]
        app.verification_report_path = Path('previous-report.pdf')
        monkeypatch.setattr(
            'desktop_app.filedialog.askopenfilename', lambda **k: ''
        )
        app.start_comparison = Mock()
        app.import_verification_report()
        assert app.part_paths == [Path('old.pdf')]
        assert app.verification_report_path == Path('previous-report.pdf')
        app.start_comparison.assert_not_called()
    finally:
        app.destroy()


def test_verification_import_button_prepares_before_assignment(
    report, tmp_path, monkeypatch
):
    from test_bom_workflow import wait_ui

    path, _, _, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = PanelPartApp()
    app.withdraw()
    try:
        assignment_dialog = Mock()
        monkeypatch.setattr('detail_assignment_ui.assign_before_verification', assignment_dialog)
        app.panel_path = panel
        app.panel_paths = [panel]
        assert app.fast_report_pages.get() is True
        app.fast_report_pages.set(True)
        monkeypatch.setattr(
            'desktop_app.filedialog.askopenfilename', lambda **k: str(path)
        )

        def read(path, number, **options):
            options['ocr_mode'] = 'never'
            return extract_part(path, number, **options)

        monkeypatch.setattr('desktop_app.extract_part', read)
        monkeypatch.setattr(
            'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
        )
        app.bom_workflow.import_report = Mock(
            side_effect=AssertionError(
                'Verification import must not redirect to the search tab'
            )
        )
        app.verification_import_button.invoke()
        assert app.comparison_running
        assert app._report_model_pages is True
        assert app.verification_import_button.instate(['disabled'])
        wait_ui(app, lambda: not app.comparison_running, timeout=20)
        assert len(app.result_tree.get_children()) == 0
        assert len(app.results) == 5
        assert app.verification_import_button.instate(['!disabled'])
        assert app.bom_workflow.pdfs.project is None
        assignment_dialog.assert_called_once_with(app)
        assert app.results[0]['comparison']['results'] == {}
        assert (
            app.results[0]['comparison']['page_selection']
            == 'report/model pages'
        )
    finally:
        app.destroy()


def test_selecting_report_pdf_never_shows_matches_from_another_row(
    report, tmp_path, monkeypatch
):
    _, done, _, _ = run_report(report, tmp_path, monkeypatch)
    app = PanelPartApp()
    app.withdraw()
    try:
        app._show_png = Mock()
        app.worker_messages.put(done)
        app._poll_worker()
        assert [
            name
            for result, name in app.result_lookup.values()
            if result and result['report_row']['bom']['part_number'] == 'W-200'
        ] == [None]
        matching = next(
            row
            for row, (result, detail) in app.result_lookup.items()
            if result['report_row']['bom']['part_number'] == 'W-100'
            and detail == 'DETAIL A'
            and row not in app.detail_nodes
        )
        app.result_tree.selection_set(matching)
        app.show_selected()
        assert app.tables['matched'].get_children()
        assert {
            r['item']['part_number']
            for r in app._table_rows['matched'].values()
        } == {'W-100'}
        assert (
            'Still to confirm: right model and placement'
            in app.detail_caveats.cget('text')
        )
        kinds = {
            app.tables['review'].item(row, 'values')[0]
            for row in app.tables['review'].get_children()
        }
        assert 'Source conflict' in kinds
        assert not kinds & {'PDF coverage', 'Coverage', 'Report PDF review'}
    finally:
        app.destroy()


def test_preview_cache_reuses_pdf_page_without_merging_rows(
    report, tmp_path, monkeypatch
):
    path, _, pdf, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, pdf)
    app.verification_report_path = path

    def extract(path, number, **options):
        options['ocr_mode'] = 'never'
        return extract_part(path, number, **options)

    render = Mock(return_value=b'PNG')
    monkeypatch.setattr('desktop_app.extract_part', extract)
    monkeypatch.setattr('desktop_app.render_drawing_png', render)
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done' and len(done[3]) == 5
    pdf_calls = [
        c for c in render.call_args_list if Path(c.args[0]).suffix == '.pdf'
    ]
    assert len(pdf_calls) == 2
    assert [c.kwargs['page_number'] for c in pdf_calls] == [1, 2]
    assert done[3][0]['part_image'] is done[3][4]['part_image']
    assert done[3][0]['part']['part_number'] == 'W-100'
    assert done[3][4]['part']['part_number'] == 'W-500'


@pytest.mark.parametrize('identity', [True, False])
def test_model_page_mode_is_optional_and_uses_confirmed_native_identity(
    report, tmp_path, identity
):
    path, _, _, _ = report

    def change(m):
        c = m['records'][0]['candidates'][0]
        c.pop('pages_hint', None)
        c.update(identity_in_content=identity, identity_pages=[2])

    changed = rewrite_report(path, tmp_path / 'model.pdf', change)
    normal = report_jobs(changed, tmp_path / 'normal')
    fast = report_jobs(changed, tmp_path / 'fast', model_pages=True)
    assert normal[0]['spec']['pages'] is None
    assert fast[0]['spec']['pages'] == ([2] if identity else None)
    assert len(fast) == len(normal) == 5


@pytest.mark.parametrize(
    'note,expected',
    [('pgs 1+2', [1, 2]), ('pages 1-3', [1, 2, 3]), ('pg 999', None)],
)
def test_model_page_mode_preserves_mounting_pages_noted_in_filename(
    report, tmp_path, note, expected
):
    path, _, pdf, _ = report
    named = tmp_path / ('Vendor Mounting ' + note + '.pdf')
    named.write_bytes(pdf.read_bytes())

    def change(m):
        c = m['records'][0]['candidates'][0]
        c.update(
            path=str(named),
            content_path=str(named),
            identity_in_content=True,
            identity_pages=[1],
        )
        c.pop('pages_hint', None)

    changed = rewrite_report(path, tmp_path / 'named.pdf', change)
    fast = report_jobs(changed, tmp_path / 'fast', model_pages=True)
    assert fast[0]['spec']['pages'] == expected


def test_fast_model_scope_is_recorded_with_comparison(
    report, tmp_path, monkeypatch
):
    path, _, pdf, _ = report

    def change(m):
        c = m['records'][0]['candidates'][0]
        c.pop('pages_hint', None)
        c.update(identity_in_content=True, identity_pages=[1])

    changed = rewrite_report(path, tmp_path / 'fast.pdf', change)
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, pdf)
    app.verification_report_path = changed
    app._report_model_pages = True

    def extract(path, number, **options):
        options['ocr_mode'] = 'never'
        return extract_part(path, number, **options)

    monkeypatch.setattr('desktop_app.extract_part', extract)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done'
    assert done[3][0]['comparison']['pdf_pages'] == [1]
    assert done[3][0]['comparison']['page_selection'] == 'report/model pages'
    assert done[3][0]['part']['coverage_confirmed'] is False


def test_fast_model_pages_preserve_an_explicit_report_page_selection(
    report, tmp_path
):
    path, _, pdf, _ = report
    named = tmp_path / 'Vendor Mounting pgs 1+2.pdf'
    named.write_bytes(pdf.read_bytes())

    def change(m):
        m['records'][0]['candidates'][0].update(
            path=str(named),
            content_path=str(named),
            pages_hint=[3],
            identity_in_content=True,
            identity_pages=[1],
        )

    changed = rewrite_report(path, tmp_path / 'explicit.pdf', change)
    fast = report_jobs(changed, tmp_path / 'fast', model_pages=True)
    assert fast[0]['spec']['pages'] == [3]


def test_repeat_report_reuses_validated_panel_and_pdf_previews(
    report, tmp_path, monkeypatch
):
    path, _, pdf, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, pdf)
    app.verification_report_path = path

    def extract(path, number, **options):
        options['ocr_mode'] = 'never'
        return extract_part(path, number, **options)

    render = Mock(return_value=b'PNG')
    monkeypatch.setattr('desktop_app.extract_part', extract)
    monkeypatch.setattr('desktop_app.render_drawing_png', render)
    app._run_comparison()
    first, _ = terminal(app)
    assert first[0] == 'done'
    assert render.call_count == 3
    render.reset_mock()
    render.side_effect = AssertionError(
        'Unchanged previews must not be redrawn'
    )
    monkeypatch.setattr(
        'desktop_app.extract_dxf',
        Mock(side_effect=AssertionError('Must reuse prepared DXF')),
    )
    app._run_comparison()
    second, _ = terminal(app)
    assert second[0] == 'done'
    render.assert_not_called()
    assert [report_result_status(r) for r in first[3]] == [
        report_result_status(r) for r in second[3]
    ]
    assert len(second[3]) == len(first[3]) == 5
    assert all(
        a.get('comparison') == b.get('comparison')
        for a, b in zip(first[3], second[3])
    )


def test_invalidated_pdf_preview_is_not_cached_for_a_later_report_run(
    report, tmp_path, monkeypatch
):
    path, _, pdf, _ = report
    original = pdf.read_bytes()
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, pdf)
    app.verification_report_path = path

    def extract(path, number, **options):
        options['ocr_mode'] = 'never'
        return extract_part(path, number, **options)

    def changed_preview(path, *args, **kwargs):
        if Path(path) == pdf:
            with pdf.open('ab') as stream:
                stream.write(b'changed during preview')
        return b'PNG'

    monkeypatch.setattr('desktop_app.extract_part', extract)
    monkeypatch.setattr('desktop_app.render_drawing_png', changed_preview)
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done'
    assert all(key[0] != str(pdf) for key in app._verification_previews)
    pdf.write_bytes(original)
    render = Mock(return_value=b'PNG')
    monkeypatch.setattr('desktop_app.render_drawing_png', render)
    app._run_comparison()
    retried, _ = terminal(app)
    assert retried[0] == 'done'
    assert report_result_status(retried[3][0]) == 'VALUES MATCH'
    assert (
        len(
            [
                c
                for c in render.call_args_list
                if Path(c.args[0]).suffix == '.pdf'
            ]
        )
        == 2
    )


def test_counter_preview_uses_mounting_page_instead_of_title(report, tmp_path, monkeypatch):
    path, _, pdf, _ = report
    make_pdf(pdf, ['4916 Series Counter title', 'Ordering specifications',
                  'ALL DIMENSIONS IN INCHES\nPANEL CUTOUT 1.46 x 1.01\n.138 DIA. 2 HOLES'])
    changed = path
    job = dict(path=str(pdf), report_path=str(path), report_sha256=file_digest(path),
               spec=dict(part_number='COUNTER', pages=None, sha256=file_digest(pdf)),
               report_row=dict(id='counter', bom={}, outline_tags=[],
                               reference_pdf=dict(path=str(pdf), pages=None, sha256=file_digest(pdf))))
    monkeypatch.setattr('comparison.report_verification.report_jobs', lambda *a, **k: [job])
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.138 DIA.'])
    app = app_for(panel, pdf)
    app.verification_report_path = changed
    app._report_model_pages = True
    def extract(path, number, **options):
        options['ocr_mode'] = 'never'
        return extract_part(path, number, **options)
    monkeypatch.setattr('desktop_app.extract_part', extract)
    renders = []
    def render(path, *args, **kwargs):
        renders.append((str(path), kwargs.get('page_number',1)))
        return b'PNG'
    monkeypatch.setattr('desktop_app.render_drawing_png', render)
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done', done
    first = done[3][0]
    assert first['error'] is None, first
    assert first['part']['selected_pages'] == [1,2,3]
    assert (str(pdf),3) in renders


@pytest.mark.parametrize('selected', [None, [167,168]])
def test_report_never_falls_back_to_whole_catalogue_ocr(report, tmp_path, monkeypatch, selected):
    path, _, pdf, _ = report
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    job = dict(path=str(pdf), report_path=str(path), report_sha256=file_digest(path),
               spec=dict(part_number='CATALOGUE-PART', pages=selected, sha256=file_digest(pdf)),
               report_row=dict(id='catalogue', bom={}, outline_tags=[],
                               reference_pdf=dict(path=str(pdf), pages=selected, sha256=file_digest(pdf))))
    monkeypatch.setattr('comparison.report_verification.report_jobs', lambda *a, **k: [deepcopy(job)])
    app = app_for(panel, pdf)
    app.verification_report_path = path
    app._verification_read_scans = True
    modes = []
    def extract(path, number, **options):
        modes.append((options['ocr_mode'],options.get('pages')))
        assert options['ocr_mode'] != 'auto' or selected is not None
        return dict(purpose='part_measurements',part_number=number,
                    source=dict(format='PDF'),page_count=256,
                    selected_pages=selected or list(range(1,257)),
                    pages=[dict(needs_ocr=True,ocr_attempted=options['ocr_mode']=='auto')],
                    measurements=[],unresolved_dimensions=[])
    monkeypatch.setattr('desktop_app.extract_part',extract)
    monkeypatch.setattr('desktop_app.render_drawing_png',lambda *a,**k:b'PNG')
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0]=='done',done
    result=done[3][0]
    assert result['error'] is None,result
    assert modes == ([('cached',None)] if selected is None else [('cached',selected),('auto',selected)])
    if selected is None:
        assert result['comparison']['needs_ocr']
        assert result['comparison']['ocr_scope_required']
        assert report_result_status(result) == 'CHOOSE PDF PAGES'
        assert 'Review selected PDF pages' in ' '.join(result['comparison']['notes'])


def test_report_pages_gain_cutout_pages_found_by_current_rules(tmp_path):
    # ABB HMI manual: a report made with older rules chose page 2 (wall
    # thickness only); the cutout size is printed on page 1.
    from comparison.report_verification import _with_current_dimension_pages
    from test_bom_pdf_inventory import make_pdf

    pdf = tmp_path / 'HMI manual.pdf'
    make_pdf(pdf, [
        'Dimensions of the installation cutout for this variant: 130.8 +/-1 mm x 86.8 +/-1 mm',
        'Properties of the installation cutout\nMin. wall thickness\n2mm',
    ])
    candidate = {'path': str(pdf), 'dimension_pages': [2]}
    assert _with_current_dimension_pages(candidate, pdf)['dimension_pages'] == [1, 2]
    assert _with_current_dimension_pages(dict(candidate, dimension_pages=[1]), pdf)[
        'dimension_pages'] == [1]  # nothing new: unchanged
    assert _with_current_dimension_pages(candidate, tmp_path / 'gone.pdf') == candidate


def test_report_is_refused_while_part_drawings_are_selected(report, monkeypatch):
    path, _, _, _ = report
    app = PanelPartApp()
    app.withdraw()
    try:
        shown = Mock()
        monkeypatch.setattr('desktop_app.messagebox.showinfo', shown)
        monkeypatch.setattr('desktop_app.filedialog.askopenfilenames', lambda **k: (str(path),))
        app.part_paths.append(Path('part.dxf'))
        app.add_parts()
        shown.assert_called_once()
        assert app.verification_report_path is None
        assert app.part_paths == [Path('part.dxf')]
    finally:
        app.destroy()


@pytest.mark.parametrize(
    'checks, expected',
    [
        ([(1, 'VALUES MATCH'), (1, 'REVIEW')], 'VALUES MATCH'),  # two PDFs
        ([(1, 'VALUES MATCH'), (2, 'VALUES MATCH')], 'VALUES MATCH'),
        ([(1, 'VALUES MATCH'), (2, 'NO MATCH / REVIEW')], 'REVIEW'),
        ([(1, 'VALUES MATCH'), (2, 'PDF UNAVAILABLE')], 'REVIEW'),
        ([(1, 'VALUES MATCH'), (2, 'PARTIAL MATCH')], 'PARTIAL MATCH'),
    ],
)
def test_one_bad_part_keeps_a_detail_from_green(checks, expected):
    from comparison.report_verification import detail_row_status

    assert detail_row_status(checks) == expected


def test_a_source_conflict_keeps_a_detail_from_green():
    def part(number, **row):
        check = dict(status='PASS', requirements_satisfied=True, matched={})
        return dict(
            path=f'{number}.pdf', error=None, part_image=None,
            part={'part_number': number, 'measurements': [{'category': 'diameter', 'value': 1}]},
            report_row=dict(
                id=number, bom={'part_number': number}, reference_review_required=True, **row
            ),
            comparison=dict(
                results={'A': check}, reviewed_detail_assignment=['A']
            ),
        )

    app = PanelPartApp()
    try:
        app.withdraw()
        app.panel_data = {'details': {'A': {}}}
        app.results = [part('P1'), part('P2', source_conflicts=['lists differ'])]
        app._populate_results()
        detail = app.result_tree.get_children()[0]
        assert app.result_tree.item(detail, 'values')[0] == 'REVIEW'
        app.result_tree.selection_set(detail)
        app.panel_images, app._show_png = {'A': b''}, Mock()
        app.show_selected()
        assert 'P2: SOURCE CONFLICT' in app.detail_caveats.cget('text')
    finally:
        app.destroy()


def test_a_rows_best_pdf_speaks_for_it(tmp_path, monkeypatch):
    from detail_assignment_ui import assignment_key, compare_selected

    head = 'ABB CL-100R\nALL DIMENSIONS IN INCHES\n'
    clean = head + '.875 DIA.\nCUTOUT'
    extra = head + '.875 DIA.\nCUTOUT\n1.250 DIA.'
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R'), ('W-200', 'ABB - CL-100R')])
    data = collect_parts(bom)
    data['report_roots'] = [str(tmp_path)]
    texts = [[extra, clean], [head + '1.250 DIA.\nCUTOUT']]
    for n, (record, pdfs) in enumerate(zip(data['records'], texts)):
        record['candidates'] = []
        for k, text in enumerate(pdfs):
            path = tmp_path / f'row{n}-{k}.pdf'
            make_pdf(path, [text])
            record['candidates'].append(dict(
                path=str(path), pages_hint=[1], manual=True, part_document=True,
                dimensional_pdf=True, reference_only=True,
                content_sha256=file_digest(path), score=100,
            ))
    report = tmp_path / 'report.pdf'
    export_parts_bundle(data, report)
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    worker = app_for(panel, tmp_path / 'unused.pdf')
    worker.verification_report_path = report
    worker._prepare_only = True
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'state'))
    monkeypatch.setattr('desktop_app.render_drawing_png', lambda *a, **k: b'PNG')
    worker._run_comparison()
    done, _ = terminal(worker)
    links = {assignment_key(r): ['DETAIL A'] for r in done[3]}
    results = compare_selected(
        done[1], done[3], links, 'displayed_values', 'cutout_diameter'
    )

    app = PanelPartApp()
    try:
        app.withdraw()
        app.panel_data, app.panel_images = done[1], done[2]
        app.results, app._show_png = results, Mock()

        def shown(node):
            return app.result_tree.item(node, 'values')[0]

        def open_detail():
            app._populate_results()
            detail = app.result_tree.get_children()[0]
            app.result_tree.selection_set(detail)
            app.show_selected()
            return detail

        detail = open_detail()
        rows = app.result_tree.get_children(detail)
        assert shown(detail) == 'REVIEW'
        assert shown(rows[0]) == 'VALUES MATCH'
        first_line = app.detail_caveats.cget('text').splitlines()[0]
        assert 'W-200' in first_line and 'W-100' not in first_line

        app.results = results[:2]
        detail = open_detail()
        assert shown(detail) == 'VALUES MATCH'
        assert shown(app.result_tree.get_children(detail)[0]) == 'VALUES MATCH'
        assert app.detail_title.cget('text') == 'DETAIL A: VALUES MATCH'
        assert not app.tables['review'].get_children()
        assert not app.tables['missing'].get_children()
    finally:
        app.destroy()


def test_correction_window_refuses_drawings_that_changed_behind_it(monkeypatch):
    """The window is not modal, so drawings can be reloaded while it is open."""
    shown = []
    monkeypatch.setattr(
        'desktop_app.messagebox.showerror', lambda *a, **k: shown.append(a[1])
    )
    app = PanelPartApp()
    try:
        app.withdraw()
        part = dict(part_number='P1', measurements=[
            dict(category='diameter', value=1.0, unit='inch', quantity=1)
        ])
        result = dict(path='part.pdf', error=None, part=part, comparison={})
        app.panel_data = {'details': {'DETAIL A': {'measurements': [
            dict(category='diameter', value=1.0, unit='inch', quantity=1)
        ]}}}
        app.results = [result]
        app.result_lookup = {'node': (result, 'DETAIL A')}
        app.result_tree.selection = lambda: ('node',)
        app.manual_correction()
        window = next(w for w in app.winfo_children() if w.winfo_class() == 'Toplevel')

        def buttons(widget):
            for child in widget.winfo_children():
                if child.winfo_class() == 'TButton':
                    yield child
                yield from buttons(child)

        by_label = {b.cget('text'): b for b in buttons(window)}
        app.panel_data = deepcopy(app.panel_data)
        app.results = [dict(result)]
        by_label['Confirm and recalculate'].invoke()
        by_label['Apply assignment'].configure(state='normal')
        by_label['Apply assignment'].invoke()
        assert len(shown) == 2
        assert all('changed while this window was open' in text for text in shown)
        assert app.component_assignments == {}
    finally:
        app.destroy()


def test_the_correction_window_allows_repeated_use_on_part_drawings(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(
        'desktop_app.messagebox.showerror', lambda *a, **k: shown.append(a[1])
    )
    monkeypatch.setattr('desktop_app.validate_panel_sources', lambda panel: None)
    app = PanelPartApp()
    try:
        app.withdraw()
        size = dict(category='diameter', value=1.0, unit='inch', quantity=1,
                    verified=True, source=dict(handle='H1'))
        app.panel_data = {'details': {'DETAIL A': dict(
            source=dict(cad_file='p.dxf'), measurements=[dict(size)])}}
        part = dict(purpose='part_measurements', part_number='P1',
                    source=dict(format='PDF'), measurements=[dict(size)],
                    unresolved_dimensions=[], thread_callouts=[])
        result = dict(path=str(tmp_path / 'p.pdf'), error=None, part=part,
                      comparison=dict(results={}))
        app.results = [result]
        app.result_lookup = {'node': (result, 'DETAIL A')}
        app.result_tree.selection = lambda: ('node',)
        app._populate_results = lambda **k: None
        app.manual_correction()
        window = next(w for w in app.winfo_children() if w.winfo_class() == 'Toplevel')

        def find(widget, kind):
            for child in widget.winfo_children():
                if child.winfo_class() == kind:
                    yield child
                yield from find(child, kind)

        buttons = {b.cget('text'): b for b in find(window, 'TButton')}
        buttons['Apply assignment'].invoke()
        buttons['Apply assignment'].invoke()
        for entry in find(window, 'TEntry'):
            row = int(entry.grid_info()['row'])
            if row in (6, 7):  # feature, reason
                entry.insert(0, 'cutout diameter')
        next(iter(find(window, 'TCheckbutton'))).invoke()
        buttons['Confirm and recalculate'].invoke()
        assert shown == []
        assert app.manual_corrections
    finally:
        app.destroy()
