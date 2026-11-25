"""Native references arrive before OCR; skipped scans never grant approval."""

from copy import deepcopy
from pathlib import Path
import threading
import tkinter as tk
from unittest.mock import Mock

import pytest

from comparison.all_parts import find_all_parts, reference_choices, export_parts_bundle, collect_parts
from input.pdf_search import search_pdf_text
from input.pdf_dimensions import PdfExtractionCancelled
from test_bom_pdf_inventory import make_bom, make_pdf
from test_complete_pdf_search import scan_pages
from test_model_ocr_catalogue_speed import catalogue
from test_bom_workflow import workflow, wait_ui, connected_project


def row(number, model, brand='ABB'):
    return dict(
        bom=dict(
            part_number=number,
            manufacturer_info=f'{brand} - {model}',
            description='PUSHBUTTON',
        ),
        candidates=[],
    )


def outlined_project(bom, folder):
    from comparison.bom_pdf_inventory import build_bom_inventory

    project = build_bom_inventory(
        bom, [folder], pdf_discovery_only=True, defer_pdf_search=True
    )
    outline = bom.with_name('outline.pdf')
    make_pdf(outline, ['NP1\nNP2'])
    from input.pdf_dimensions import file_digest

    project['outline_organization'] = dict(
        tree=dict(
            bom_sha256=project['bom']['sha256'],
            outline=dict(
                path=str(outline), sha256=file_digest(outline), page=1
            ),
            nodes=[
                dict(
                    kind='nameplate',
                    tag=f'NP{i}',
                    nameplate=dict(
                        text=item['bom']['description'], source=dict(page=1)
                    ),
                    candidates=[
                        dict(
                            bom=item['bom'],
                            material=dict(
                                item['bom'], device=item['bom']['location']
                            ),
                            result_index=i - 1,
                        )
                    ],
                )
                for i, item in enumerate(project['items'], 1)
            ],
        )
    )
    return project


@pytest.mark.parametrize('weak_lead', [False, True])
def test_all_native_files_are_searched_before_ocr_and_native_matches_arrive_first(
    tmp_path, monkeypatch, weak_lead
):
    native, scan = tmp_path / 'Cutler Hammer.pdf', tmp_path / '918.pdf'
    catalogue(
        native, native='CUTLER HAMMER 10250T101 catalogue model information'
    )
    scan_pages(scan, ['ABB CL-100R'])
    items = [row('W-1', '10250T101', 'CUTLER HAMMER'), row('W-2', 'CL-100R')]
    if weak_lead:
        items[1]['candidates'] = [
            dict(path=str(native), score=25, lookup_kind='model_family')
        ]
    items[1]['candidates'].append(dict(path=str(scan), score=85))
    updates, reads, ocr_paths = [], [], []
    from input import pdf_search

    read_pages = pdf_search._read_pages

    def read(path, *args, **options):
        reads.append(Path(path))
        return read_pages(path, *args, **options)

    def recognize(path, *args, **options):
        assert native in reads and scan in reads
        assert any(update[0]['candidates'] for update in updates)
        ocr_paths.append(Path(path))
        return [dict(page=1, region=[0, 0, 300, 200], text='ABB CL-100R')]

    monkeypatch.setattr(pdf_search, '_read_pages', read)
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    report = {}
    assert not search_pdf_text(
        items,
        [native, scan],
        tmp_path / 'text.sqlite',
        search_scanned=True,
        report=report,
        on_result=lambda: updates.append(deepcopy(items)),
    )
    assert ocr_paths == [scan]
    assert items[0]['candidates'][0]['identity_pages'] == [1]
    assert items[0]['candidates'][0]['scan_coverage'] == 'native_text'
    assert items[0]['candidates'][0]['comparison_eligible'] is False
    assert items[1]['candidates'][0]['evidence'] == 'OCR model field'
    assert report['ocr_parts_requested'] == 1
    assert report['ocr_pdfs_skipped'] == 1


def test_searchable_catalogue_does_not_start_model_ocr(tmp_path, monkeypatch):
    path = catalogue(
        tmp_path / 'Cutler Hammer.pdf',
        native='CUTLER HAMMER 10250T101 native model information',
    )
    items = [row('W-1', '10250T101', 'CUTLER HAMMER')]
    recognize = Mock(
        side_effect=AssertionError('A readable model does not need OCR')
    )
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    report = {}
    assert not search_pdf_text(
        items,
        [path],
        tmp_path / 'text.sqlite',
        search_scanned=True,
        report=report,
    )
    recognize.assert_not_called()
    assert report['ocr_parts_requested'] == 0
    assert items[0]['candidates'][0]['lookup_warning']


def test_same_supplier_unresolved_model_can_still_use_an_illustrated_catalogue(
    tmp_path, monkeypatch
):
    path = catalogue(
        tmp_path / 'Cutler Hammer.pdf',
        native='CUTLER HAMMER 10250T101 catalogue model information',
    )
    items = [
        row('W-1', '10250T101', 'CUTLER HAMMER'),
        row('W-2', '10250T102', 'EATON'),
    ]
    items[1]['candidates'] = [dict(path=str(path), score=85)]
    recognize = Mock(
        return_value=[
            dict(page=1, region=[0, 0, 500, 700], text='EATON 10250T102')
        ]
    )
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    assert not search_pdf_text(
        items, [path], tmp_path / 'text.sqlite', search_scanned=True
    )
    recognize.assert_called_once()
    assert items[1]['candidates'][0]['evidence'] == 'OCR model field'


@pytest.mark.parametrize('invalid', ['rejected', 'project_document'])
def test_invalid_scanned_reference_does_not_skip_ocr_for_another_supplier(
    tmp_path, monkeypatch, invalid
):
    from input import pdf_search

    scan = tmp_path / 'mixed.pdf'
    resolved = row('W-100', 'CL-100R')
    resolved['candidates'] = [
        dict(path='valid.pdf', identity_in_content=True),
        dict(
            path=str(scan),
            evidence='OCR model field',
            reference_only=True,
            part_document=True,
            content_sha256='a' * 64,
            matched_terms=['W-100'],
            **{invalid: True},
        ),
    ]
    read = Mock(return_value=[])
    monkeypatch.setattr(pdf_search, '_search_pdf_text', read)
    missing = row('W-200', 'OTHER-200', 'NOVA')
    missing['candidates'] = [dict(path=str(scan), score=85)]
    assert not pdf_search.search_scanned_text(
        [resolved, missing],
        [scan],
        tmp_path / 'text.sqlite',
    )
    assert read.call_args.args[1] == [scan]


def test_deep_scan_can_screen_scanned_context_after_a_native_model_match(
    tmp_path, monkeypatch
):
    path = catalogue(
        tmp_path / '918.pdf', native='ABB CL-100R catalogue model information'
    )
    items = [row('W-1', 'CL-100R')]
    recognize = Mock(
        return_value=[
            dict(
                page=1,
                region=[0, 0, 500, 700],
                text='ENGINEERING BILL OF MATERIAL',
            )
        ]
    )
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    assert not search_pdf_text(
        items,
        [path],
        tmp_path / 'text.sqlite',
        search_scanned=True,
        deep_scan=True,
    )
    recognize.assert_called_once()
    assert items[0]['candidates'][0]['project_document']
    assert not items[0]['candidates'][0]['identity_in_content']


def test_old_ocr_reference_does_not_resolve_lookup_after_pdf_bytes_change(
    tmp_path, monkeypatch
):
    path = tmp_path / 'scan.pdf'
    scan_pages(path, ['model'])
    item = row('W-1', 'CL-100R')
    item['candidates'] = [
        dict(
            path=str(path),
            score=65,
            evidence='OCR model field',
            content_sha256='old digest',
            identity_in_content=False,
            model_fields=[dict(text='ABB CL-100R')],
        )
    ]
    recognize = Mock(return_value=[])
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    assert not search_pdf_text(
        [item], [path], tmp_path / 'text.sqlite', search_scanned=True
    )
    recognize.assert_called_once()
    assert not item['candidates'][0].get('model_fields')


def test_cancellation_after_native_update_never_starts_ocr(
    tmp_path, monkeypatch
):
    native, scan = tmp_path / 'native.pdf', tmp_path / '918.pdf'
    make_pdf(native, ['ABB CL-100R'])
    scan_pages(scan, ['ABB CL-200R'])
    event = threading.Event()
    recognize = Mock()
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    with pytest.raises(PdfExtractionCancelled):
        search_pdf_text(
            [row('W-1', 'CL-100R'), row('W-2', 'CL-200R')],
            [native, scan],
            tmp_path / 'text.sqlite',
            search_scanned=True,
            on_result=event.set,
            cancel=event,
        )
    recognize.assert_not_called()


def test_partial_lookup_cannot_be_exported_as_a_completed_report(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    result = dict(collect_parts(bom), lookup_in_progress=True)
    with pytest.raises(ValueError, match='incomplete'):
        export_parts_bundle(result, tmp_path / 'report.pdf')
    assert not (tmp_path / 'report.pdf').exists()


def test_deep_scan_reaches_later_folders_even_when_native_lookup_is_resolved(
    tmp_path, monkeypatch
):
    first, second = tmp_path / 'first', tmp_path / 'second'
    first.mkdir()
    second.mkdir()
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-1', 'ABB - CL-100R')])
    make_pdf(first / 'ABB CL-100R.pdf', ['ABB CL-100R\nPANEL CUTOUT 22 mm'])
    scan = second / '918.pdf'
    scan_pages(scan, ['ABB CL-100R'])
    monkeypatch.setattr(
        'input.search_folders.staged_search_folders',
        lambda roots: [('first', [str(first)]), ('second', [str(second)])],
    )
    recognize = Mock(
        return_value=[dict(page=1, region=[0, 0, 300, 200], text='ABB CL-100R')]
    )
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    options = dict(
        cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index'
    )
    find_all_parts(bom, [first, second], **options)
    recognize.assert_not_called()
    deep = find_all_parts(bom, [first, second], deep_scan=True, **options)
    assert any(Path(call.args[0]) == scan for call in recognize.call_args_list)
    assert deep['lookup_coverage']['deep_scan']


def test_bom_deep_scan_bypasses_a_native_lookup_cache_but_reuses_ocr(
    tmp_path, monkeypatch
):
    from comparison.bom_pdf_inventory import build_bom_inventory

    bom, folder = tmp_path / 'bom.pdf', tmp_path / 'library'
    folder.mkdir()
    make_bom(bom, [('W-1', 'ABB - CL-100R')])
    catalogue(
        folder / 'ABB CL-100R.pdf',
        native='ABB CL-100R catalogue model information',
    )
    recognize = Mock(return_value=[dict(text='ABB CL-100R', confidence=0.99)])
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr('ocr.engine.run_ocr', recognize)
    options = dict(
        cache_path=tmp_path / 'text.sqlite',
        folder_index_directory=tmp_path / 'index',
        pdf_discovery_only=True,
    )
    build_bom_inventory(bom, [folder], **options)
    recognize.assert_not_called()
    build_bom_inventory(bom, [folder], deep_scan=True, **options)
    assert recognize.call_count == 3
    recognize.reset_mock()
    build_bom_inventory(bom, [folder], deep_scan=True, **options)
    recognize.assert_not_called()


def test_all_parts_ui_shows_native_matches_while_ocr_is_blocked(
    workflow, tmp_path, monkeypatch
):
    root, frame = workflow
    bom, folder = tmp_path / 'bom.pdf', tmp_path / 'library'
    folder.mkdir()
    make_bom(
        bom, [('W-1', 'CUTLER HAMMER - 10250T101'), ('W-2', 'ABB - CL-100R')]
    )
    catalogue(
        folder / 'Cutler Hammer.pdf',
        native='CUTLER HAMMER 10250T101 catalogue model information',
    )
    scan_pages(folder / 'ABB CL-100R.pdf', ['ABB CL-100R'])
    entered, release = threading.Event(), threading.Event()

    def recognize(*args, **options):
        entered.set()
        assert release.wait(10)
        return [dict(page=1, region=[0, 0, 300, 200], text='ABB CL-100R')]

    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    owner = frame.pdfs
    owner.bom_path.set(str(bom))
    owner.roots.set(str(folder))
    owner.project = outlined_project(bom, folder)
    window = owner._all_parts()
    window.material_input = window.material_report = None
    try:
        window._search()
        wait_ui(
            root,
            lambda: (entered.is_set() and bool(window.paths))
            or not window.running,
        )
        assert entered.is_set() and window.paths, window.status.get()
        assert window.running
        assert any(
            'pages 1' in window.table.item(node, 'text')
            for node in window.paths
        )
        assert window.pdf_button.instate(['disabled'])
        window.cancel.set()
        release.set()
        wait_ui(root, lambda: not window.running)
        assert window.result['lookup_in_progress']
        assert window.paths and not window.operation_ok
        assert window.pdf_button.instate(['disabled'])
    finally:
        release.set()
        wait_ui(root, lambda: not window.running)
        window.destroy()


def test_bom_picker_has_one_normal_search_action(
    workflow, tmp_path, monkeypatch
):
    root, frame = workflow
    owner = frame.pdfs
    assert owner.search_button.cget('text') in {
        'Find part PDFs',
        'Refresh PDFs',
    }
    assert not hasattr(owner, 'deep_scan_button')


def test_bom_picker_shows_native_matches_before_slow_ocr_finishes(
    workflow, tmp_path, monkeypatch
):
    root, frame = workflow
    owner = frame.pdfs
    bom, folder = tmp_path / 'bom.pdf', tmp_path / 'library'
    folder.mkdir()
    make_bom(
        bom, [('W-1', 'CUTLER HAMMER - 10250T101'), ('W-2', 'ABB - CL-100R')]
    )
    catalogue(
        folder / 'Cutler Hammer.pdf',
        native='CUTLER HAMMER 10250T101 catalogue model information',
    )
    scan_pages(folder / 'ABB CL-100R.pdf', ['ABB CL-100R'])
    entered, release = threading.Event(), threading.Event()

    def recognize(*args, **options):
        entered.set()
        assert release.wait(10)
        return [dict(page=1, region=[0, 0, 300, 200], text='ABB CL-100R')]

    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    frame._loading = True
    owner.material_tab.report = None
    owner.bom_path.set(str(bom))
    owner.roots.set(str(folder))
    owner.outline_path.set('')
    frame._loading = False
    owner.project = outlined_project(bom, folder)
    try:
        owner._find()
        wait_ui(
            root,
            lambda: entered.is_set()
            and bool(owner.project)
            and bool(reference_choices(owner.project['items'][0])),
        )
        assert owner.running and owner.project['lookup_in_progress']
        assert reference_choices(owner.project['items'][0])[0][
            'identity_pages'
        ] == [1]
        owner.cancel.set()
        release.set()
        wait_ui(root, lambda: not owner.running)
        assert reference_choices(owner.project['items'][0])
        assert owner.project['lookup_in_progress']
    finally:
        release.set()
        wait_ui(root, lambda: not owner.running)
