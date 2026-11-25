"""Drawing keyword -> nearby identity -> BOM -> a small PDF shortlist."""

from copy import deepcopy
import json
import threading
import time
import tkinter as tk
from unittest.mock import Mock, patch

import pymupdf
import pytest

from comparison.bom_outline import attach_outline_tree, bind_bom_item, outline_groups
from comparison.drawing_evidence import resolve_drawing_evidence
from comparison.drawing_part_links import TEXT_CACHE_VERSION, current_drawing_search, trace_drawing_parts
from comparison.part_discovery import build_part_tree
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from input.pdf_folder_index import _write_snapshot
from test_bom_outline import make_tab
from test_cs_tree_level import cs_project


@pytest.fixture
def camera_project(tmp_path):
    project, old, report = cs_project(tmp_path, 'CS-QA1', False)
    row = project['items'][0]['bom']
    row.update(
        item='381',
        part_number='X-001-097',
        location='SC',
        description='MONITOR, 10 INCH',
        manufacturer_info='BEETRONICS - 10VG7M',
    )
    report['results'][0]['bom'] = deepcopy(row)
    report['results'][0]['material'].update(
        device='SC',
        description='SCREEN CAMERAS, MONITOR 10 INCH',
        manufacturer_info='BEETRONICS - 10VG7M',
    )
    document = pymupdf.open()
    document.new_page().insert_text(
        (30, 40), 'NP10 CAMERA | NP5 115kV RED BUS 1'
    )
    page = document.new_page()
    page.insert_text((100, 100), 'CAMERA')
    page.insert_text((100, 130), 'SC 10VG7M X-001-097')
    page.insert_text((350, 650), 'ABB CL-100R R2-1')
    path = tmp_path / 'drawing.pdf'
    document.save(path)
    document.close()
    plates = [
        {
            'tag': 'NP10',
            'text': 'CAMERA',
            'source': {'page': 1, 'legend_order': 0},
        },
        {
            'tag': 'NP5',
            'text': '115kV "RED" BUS 1',
            'source': {'page': 1, 'legend_order': 1},
        },
    ]
    tree = build_part_tree(
        {
            'path': str(path),
            'sha256': file_digest(path),
            'page': 1,
            'plates': plates,
        },
        report,
    )
    project['material_report'] = report
    return attach_outline_tree(project, tree)


def node_for(project, tag='NP10'):
    return next(
        n
        for n in project['outline_organization']['tree']['nodes']
        if n['tag'] == tag
    )


def test_native_drawing_matches_exact_bom_identity_without_ocr_or_nas_scan(
    camera_project, tmp_path
):
    before = deepcopy(camera_project)
    with patch(
        'input.bom_lookup.index_pdfs',
        side_effect=AssertionError('No folder scan'),
    ), patch(
        'ocr.engine.create_ocr',
        side_effect=AssertionError('Native text must win'),
    ):
        result = trace_drawing_parts(
            camera_project, 'NP10', cache_dir=tmp_path / 'cache'
        )
    assert (
        result['status'] == 'MATCH'
        and not result['verified']
        and not result['ocr_pages']
    )
    assert [m['bom']['part_number'] for m in result['matches']] == ['X-001-097']
    assert all(
        e['page'] == 2 and e['coordinate_space'] == 'display'
        for e in result['matches'][0]['evidence']
    )
    assert camera_project == before


def test_label_only_nameplate_never_opens_or_searches_a_pdf(camera_project):
    with patch(
        'comparison.drawing_part_links.file_digest',
        side_effect=AssertionError('A label needs no PDF lookup'),
    ):
        result = trace_drawing_parts(camera_project, 'NP5')
    assert result['status'] == 'LABEL ONLY' and result['matches'] == []


def test_legend_keyword_alone_cannot_link_an_unrelated_part(
    camera_project, tmp_path
):
    project = deepcopy(camera_project)
    node_for(project)['nameplate']['text'] = 'CAMERA SELECTOR'
    result = trace_drawing_parts(project, 'NP10', cache_dir=tmp_path)
    assert result['status'] == 'NO MATCH' and not result['matches']


@pytest.mark.parametrize('physical_keyword', [False, True])
def test_outline_page_can_contain_both_legend_and_component(
    camera_project, tmp_path, physical_keyword
):
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((20, 40), 'NP10 CAMERA')
    if physical_keyword:
        page.insert_text((100, 300), 'CAMERA')
    page.insert_text((100, 325), 'SC 10VG7M')
    path = tmp_path / 'one-page.pdf'
    document.save(path)
    document.close()
    tree = camera_project['outline_organization']['tree']
    tree['outline'].update(path=str(path), sha256=file_digest(path), page=1)
    node_for(camera_project)['nameplate']['source'].update(
        bbox={'x0': 10, 'y0': 20, 'x1': 200, 'y1': 50}
    )
    result = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )
    assert bool(result['matches']) == physical_keyword
    if physical_keyword:
        assert all(e['page'] == 1 for e in result['matches'][0]['evidence'])


def test_same_page_is_not_enough_for_an_unrelated_nearby_part(
    camera_project, tmp_path
):
    row = camera_project['items'][1]['bom']
    row['part_number'] = 'R2-1'
    result = trace_drawing_parts(camera_project, 'NP10', cache_dir=tmp_path)
    assert [m['bom']['item'] for m in result['matches']] == ['381']


@pytest.mark.parametrize(
    'changed',
    [
        'outline',
        'bom',
        'material',
        'query',
        'version',
        'source_path',
        'bom_path',
    ],
)
def test_cached_relationships_require_the_current_sources(
    camera_project, tmp_path, changed
):
    tree = camera_project['outline_organization']['tree']
    node = node_for(camera_project)
    node['drawing_search'] = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path
    )
    assert current_drawing_search(tree, node)
    node['drawing_search'][changed] = 'stale'
    assert current_drawing_search(tree, node) is None
    assert not any(
        d['association'].get('reason', '').startswith('Drawing keyword')
        for g in outline_groups(camera_project)
        for d in g['devices']
    )


def test_source_changes_are_detected_before_lookup(camera_project, tmp_path):
    camera_project['outline_organization']['tree']['outline']['sha256'] = (
        '0' * 64
    )
    with pytest.raises(ValueError, match='Source document changed'):
        trace_drawing_parts(camera_project, 'NP10', cache_dir=tmp_path)


@pytest.mark.parametrize(
    'evidence', [None, [{}], [{'bbox': [0, 0, float('nan'), 10]}], []]
)
def test_damaged_saved_drawing_evidence_is_not_used(
    camera_project, tmp_path, evidence
):
    tree = camera_project['outline_organization']['tree']
    node = node_for(camera_project)
    node['drawing_search'] = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path
    )
    node['drawing_search']['matches'][0]['evidence'] = evidence
    assert current_drawing_search(tree, node) is None
    assert all(
        entry['page'] == 1
        for entry in resolve_drawing_evidence(tree, node)['Outline']['entries']
    )


def test_cancellation_does_not_mutate_the_project(camera_project, tmp_path):
    cancel = threading.Event()
    cancel.set()
    before = deepcopy(camera_project)
    with pytest.raises(PdfExtractionCancelled):
        trace_drawing_parts(
            camera_project, 'NP10', cache_dir=tmp_path, cancel=cancel
        )
    assert camera_project == before


@pytest.mark.parametrize('rotation', [90, 270])
def test_rotated_diagrams_keep_source_boxes_and_reject_distant_parts(
    camera_project, tmp_path, rotation
):
    path = tmp_path / 'rotated.pdf'
    document = pymupdf.open()
    document.new_page().insert_text((20, 40), 'NP10 CAMERA')
    page = document.new_page()
    page.insert_text((100, 100), 'CAMERA')
    page.insert_text((100, 120), 'SC 10VG7M')
    page.insert_text((350, 650), 'CL-100R')
    page.set_rotation(rotation)
    width, height = page.rect.width, page.rect.height
    document.save(path)
    document.close()
    camera_project['outline_organization']['tree']['outline'].update(
        path=str(path), sha256=file_digest(path)
    )
    result = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )
    assert [match['bom']['item'] for match in result['matches']] == ['381']
    for evidence in result['matches'][0]['evidence']:
        x0, y0, x1, y1 = evidence['bbox']
        assert 0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height


def test_exact_printed_part_number_resolves_a_shared_manufacturer_model(
    camera_project, tmp_path
):
    other = deepcopy(camera_project['items'][0])
    other['id'] = 'other-camera'
    other['bom'].update(item='999', part_number='X-001-098')
    camera_project['items'].append(other)
    result = trace_drawing_parts(camera_project, 'NP10', cache_dir=tmp_path)
    assert result['status'] == 'MATCH' and not result['verified']
    assert {match['bom']['item'] for match in result['matches']} == {
        '381',
    }


def test_failed_lookup_does_not_restart_a_queued_click(camera_project):
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(
            root, camera_project, camera_project['outline_organization']['tree']
        )
        tab.running = True
        tab._job_kind = 'diagram'
        tab._diagram_pending = True
        tab.events.put(('error', 'Source changed', tab.project))
        tab.tree.selection_set('outline:NP10')
        with patch.object(tab, '_start') as start, patch(
            'bom_pdf_ui.messagebox.showerror'
        ):
            tab._poll()
        start.assert_not_called()
        assert not tab.running and not tab._diagram_pending
    finally:
        root.destroy()


@pytest.mark.parametrize('job', ['auto', 'search', 'organize'])
def test_camera_clicked_during_another_job_is_traced_when_it_finishes(
    camera_project, job
):
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(
            root, camera_project, camera_project['outline_organization']['tree']
        )
        tab.running = True
        tab._job_kind = job
        tab.tree.selection_set('outline:NP10')
        tab._trace_selected_drawing()
        tab.running = False
        with patch.object(tab, '_start') as start:
            tab._poll()
        assert start.call_args.args[0] == 'diagram'
        assert start.call_args.args[1]['tag'] == 'NP10'
    finally:
        root.destroy()


def test_diagram_match_joins_once_and_preserves_review_boundaries(
    camera_project, tmp_path
):
    project = camera_project
    tree = project['outline_organization']['tree']
    node = node_for(project)
    before = deepcopy(project['items'])
    node['drawing_search'] = trace_drawing_parts(
        project, 'NP10', cache_dir=tmp_path
    )
    group = next(g for g in outline_groups(project) if g['tag'] == 'NP10')
    assert (
        sum(p['index'] == 0 for d in group['devices'] for p in d['parts']) == 1
    )
    assert any(d['association']['status'] == 'REVIEW' for d in group['devices'])
    assert not node['layout_verified'] and not node['part_link_confirmed']
    assert before == project['items']
    evidence = resolve_drawing_evidence(tree, node)['Outline']['entries']
    assert any(e['page'] == 2 and 'BOM 381' in e['label'] for e in evidence)
    restored = json.loads(json.dumps(project))
    assert current_drawing_search(
        restored['outline_organization']['tree'], node_for(restored)
    )


def test_reviewed_bom_choice_is_not_replaced(camera_project, tmp_path):
    node_for(camera_project)['drawing_search'] = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path
    )
    bind_bom_item(camera_project, 'NP10', 1, 'Checked the actual assembly')
    group = next(
        g for g in outline_groups(camera_project) if g['tag'] == 'NP10'
    )
    assert {p['index'] for d in group['devices'] for p in d['parts']} == {1}


def test_index_directs_selective_ocr_and_raw_results_are_reused(
    camera_project, tmp_path
):
    project = camera_project
    metadata = project['outline_organization']['tree']['outline']
    path = tmp_path / 'indexed.pdf'
    doc = pymupdf.open()
    doc.new_page().insert_text((20, 30), 'NP10 CAMERA')
    doc.new_page().insert_text((20, 30), 'DL01')
    doc.new_page().insert_text((20, 30), 'DC09')
    doc.new_page().insert_text((20, 30), 'DC10')
    doc.save(path)
    doc.close()
    metadata.update(path=str(path), sha256=file_digest(path))

    def recognize(image, number):
        if number == 2:
            return [
                {
                    'text': 'CAMERA SYSTEM',
                    'confidence': 0.99,
                    'bbox': {'x0': 100, 'y0': 200, 'x1': 300, 'y1': 220},
                },
                {
                    'text': 'DC09',
                    'confidence': 0.99,
                    'bbox': {'x0': 600, 'y0': 200, 'x1': 680, 'y1': 220},
                },
            ]
        assert number == 3
        return [
            {
                'text': 'CAMERA',
                'confidence': 0.99,
                'bbox': {'x0': 100, 'y0': 200, 'x1': 240, 'y1': 220},
            },
            {
                'text': 'SC 10VG7M',
                'confidence': 0.99,
                'bbox': {'x0': 100, 'y0': 240, 'x1': 300, 'y1': 260},
            },
        ]

    ocr = Mock(side_effect=recognize)
    result = trace_drawing_parts(
        project, 'NP10', cache_dir=tmp_path / 'cache', recognize=ocr
    )
    assert result['status'] == 'MATCH' and result['ocr_pages'] == [2, 3]
    assert [call.args[1] for call in ocr.call_args_list] == [2, 3]
    assert result['matches'][0]['evidence'][0]['bbox'] == [50, 100, 120, 110]
    second = trace_drawing_parts(
        project,
        'NP10',
        cache_dir=tmp_path / 'cache',
        recognize=lambda *_: pytest.fail('Cached OCR must be reused'),
    )
    assert second['matches'] == result['matches']


def test_bad_native_cache_is_rebuilt(camera_project, tmp_path):
    digest = camera_project['outline_organization']['tree']['outline']['sha256']
    _write_snapshot(
        tmp_path / f'{digest}-native-v{TEXT_CACHE_VERSION}.json',
        {'source_digest': digest, 'items': [{'text': 'CAMERA', 'page': 2}]},
        None,
    )
    assert (
        trace_drawing_parts(camera_project, 'NP10', cache_dir=tmp_path)[
            'status'
        ]
        == 'MATCH'
    )


@pytest.mark.parametrize(
    'page_texts,hints,target',
    [
        (['NP10 CAMERA', 'DC01', 'DC02', 'DC03', 'DC04'], {}, 5),
        (
            ['NP10 CAMERA', 'DL01', 'DC01', 'DC02', 'DC03'],
            {2: 'CAMERA DC01 DC02 DC03'},
            5,
        ),
        (
            ['NP10 CAMERA', 'DL01', 'DL02', 'DL03', 'DC09', 'DC10'],
            {4: 'CAMERA DC09'},
            5,
        ),
    ],
)
def test_camera_lookup_reaches_late_pages_and_reuses_ocr(
    camera_project, tmp_path, page_texts, hints, target
):
    path = tmp_path / 'whole-outline.pdf'
    with pymupdf.open() as document:
        for text in page_texts:
            document.new_page().insert_text((20, 30), text)
        document.save(path)
    tree = camera_project['outline_organization']['tree']
    tree['outline'].update(path=str(path), sha256=file_digest(path))
    before = deepcopy(camera_project)

    def recognize(image, number):
        text = 'CAMERA SC 10VG7M' if number == target else hints.get(number, '')
        return (
            [
                {
                    'text': text,
                    'confidence': 0.99,
                    'bbox': {'x0': 100, 'y0': 200, 'x1': 400, 'y1': 220},
                }
            ]
            if text
            else []
        )

    result = trace_drawing_parts(
        camera_project,
        'NP10',
        cache_dir=tmp_path / 'cache',
        recognize=recognize,
    )
    assert result['status'] == 'MATCH' and target in result['ocr_pages']
    assert [match['bom']['item'] for match in result['matches']] == ['381']
    assert {entry['page'] for entry in result['matches'][0]['evidence']} == {
        target
    }
    assert not result['verified'] and camera_project == before
    second = trace_drawing_parts(
        camera_project,
        'NP10',
        cache_dir=tmp_path / 'cache',
        recognize=lambda *_: pytest.fail('Completed OCR must be reused'),
    )
    assert second['matches'] == result['matches']


def test_unresolved_lookup_reads_all_remaining_pages_and_can_cancel(
    camera_project, tmp_path
):
    path = tmp_path / 'missing-camera.pdf'
    with pymupdf.open() as document:
        for number in range(6):
            document.new_page().insert_text((20, 30), f'DC{number:02}')
        document.save(path)
    tree = camera_project['outline_organization']['tree']
    tree['outline'].update(path=str(path), sha256=file_digest(path))
    result = trace_drawing_parts(
        camera_project,
        'NP10',
        cache_dir=tmp_path / 'cache',
        recognize=lambda *_: [],
    )
    assert result['status'] == 'NO MATCH'
    assert set(result['ocr_pages']) == set(range(1, 7))
    cancel = threading.Event()
    before = deepcopy(camera_project)

    def stop(image, number):
        cancel.set()
        return []

    with pytest.raises(PdfExtractionCancelled):
        trace_drawing_parts(
            camera_project,
            'NP10',
            cache_dir=tmp_path / 'cancel',
            recognize=stop,
            cancel=cancel,
        )
    assert camera_project == before


@pytest.mark.parametrize(
    'identifier', ['10VG7M2', 'XX10VG7M', 'X-001-0970', '10VG7M-A']
)
def test_longer_model_or_part_number_is_not_an_exact_drawing_identity(
    camera_project, tmp_path, identifier
):
    path = tmp_path / 'wrong-variant.pdf'
    document = pymupdf.open()
    document.new_page().insert_text((20, 40), 'NP10 CAMERA')
    page = document.new_page()
    page.insert_text((100, 100), 'CAMERA')
    page.insert_text((100, 120), identifier)
    document.save(path)
    document.close()
    camera_project['outline_organization']['tree']['outline'].update(
        path=str(path), sha256=file_digest(path)
    )
    assert not trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )['matches']


def test_real_tree_click_uses_worker_and_keeps_only_two_pdf_choices(
    camera_project, tmp_path, monkeypatch
):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'state'))
    project = camera_project
    for n in range(3):
        candidate = deepcopy(project['items'][0]['candidates'][0])
        candidate.update(
            path=str(tmp_path / f'10VG7M-{n}.pdf'), part_document=True
        )
        project['items'][0]['candidates'].append(candidate)
    root = tk.Tk()
    root.withdraw()
    errors = []
    root.report_callback_exception = lambda *args: errors.append(args)
    try:
        tab = make_tab(root, project, project['outline_organization']['tree'])
        tab.pdf_discovery_only = True
        tab._populate()
        tab.tree.selection_set('outline:NP10')
        tab._trace_selected_drawing()
        end = time.monotonic() + 10
        while tab.running and time.monotonic() < end:
            root.update()
            time.sleep(0.01)
        root.update()
        assert not errors and not tab.running
        node = node_for(tab.project)
        assert node['drawing_search']['status'] == 'MATCH'
        assert (
            not node['layout_verified']
            and not tab.project['items'][0]['confirmed_pdf']
        )
        group = tab.group_locations['outline:NP10']
        assert group['indexes'] == {0}
        rows = [
            row
            for row, location in tab.locations.items()
            if location[0] == 0
            and location[1] is not None
            and row.startswith('outline:NP10')
        ]
        assert len(rows) == 2
        with patch.object(tab, '_start') as start:
            tab._trace_selected_drawing()
        start.assert_not_called()
        tab.tree.selection_set('outline:NP5')
        with patch.object(tab, '_start') as start:
            tab._trace_selected_drawing()
        start.assert_not_called()
    finally:
        root.destroy()
