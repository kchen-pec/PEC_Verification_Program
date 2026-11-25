"""The whole workflow traces every equipment label with shared page evidence."""

from copy import deepcopy
import json
import queue
import threading
import time
import tkinter as tk
from unittest.mock import Mock, patch

import pymupdf
import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_outline import bind_bom_item, outline_groups, organize_from_outline
from comparison.drawing_part_links import current_drawing_search, trace_outline_parts, trace_project_parts
from comparison.bom_pdf_inventory import validate_inventory
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from test_drawing_part_links import camera_project
from test_bom_outline import make_tab


def words(text, x, y):
    return dict(
        text=text, confidence=0.99, bbox=dict(x0=x, y0=y, x1=x + 300, y1=y + 20)
    )


@pytest.fixture
def all_parts(camera_project, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'state'))
    project = camera_project
    tree = project['outline_organization']['tree']
    template = next(n for n in tree['nodes'] if n['tag'] == 'NP10')
    for tag, query, item, number, manufacturer, location in [
        (
            'NP2',
            'I/O PROCESSOR',
            '382',
            '73-153-289-003',
            'SEL - 2411A1',
            'IO1',
        ),
        (
            'NP4',
            'OPERATION COUNTER',
            '383',
            'W-626-131',
            'HENGSTLER - 0464637',
            'H1L',
        ),
    ]:
        node = deepcopy(template)
        node.update(tag=tag, project_description=query, candidates=[])
        node['nameplate'].update(tag=tag, text=query)
        node.pop('drawing_search', None)
        tree['nodes'].append(node)
        row = deepcopy(project['items'][0])
        row['id'] = item
        row['bom'].update(
            item=item,
            part_number=number,
            description=query,
            manufacturer_info=manufacturer,
            location=location,
        )
        project['items'].append(row)
    path = tmp_path / 'all-parts.pdf'
    with pymupdf.open() as document:
        for text in ['NAMEPLATE LEGEND', 'DL01', 'DC01', 'DC02']:
            page = document.new_page()
            page.insert_text((20, 30), text)
            if text != 'NAMEPLATE LEGEND':
                page.draw_rect(pymupdf.Rect(50, 50, 60, 60))
        document.save(path)
    tree['outline'].update(path=str(path), sha256=file_digest(path))
    tree['material_list']['pages'] = [1]
    project['material_report']['material_list']['pages'] = [1]
    project['material_report']['actual_bom']['rows'] = deepcopy(
        [item['bom'] for item in project['items']]
    )
    project['material_report']['counts'] = {
        status: sum(
            result['status'] == status
            for result in project['material_report']['results']
        )
        for status in ('MATCH', 'DIFFERENCE', 'NOT FOUND', 'REVIEW')
    }
    raw = {
        2: [
            words('CAMERA DC01', 100, 200),
            words('I/O PROCESSOR DC01', 100, 300),
            words('OPERATION COUNTER DC02', 100, 400),
        ],
        3: [
            words('CAMERA', 100, 200),
            words('SC 10VG7M', 100, 240),
            words('I/O PROCESSOR', 850, 200),
            words('IO1 2411A1', 850, 240),
        ],
        4: [
            words('OPERATION COUNTER', 100, 200),
            words('H1L 0464637', 100, 240),
        ],
    }
    return project, raw


def assert_all_matches(searches):
    for tag, item, page in [
        ('NP10', '381', 3),
        ('NP2', '382', 3),
        ('NP4', '383', 4),
    ]:
        assert searches[tag]['status'] == 'MATCH'
        assert [match['bom']['item'] for match in searches[tag]['matches']] == [
            item
        ]
        assert {
            entry['page'] for entry in searches[tag]['matches'][0]['evidence']
        } == {page}
        assert not searches[tag]['verified']
    assert searches['NP5']['status'] == 'LABEL ONLY'


def test_all_equipment_share_one_document_and_one_ocr_model(all_parts):
    project, raw = all_parts
    before = deepcopy(project)
    with patch('pymupdf.open', wraps=pymupdf.open) as opened, patch(
        'ocr.engine.create_ocr', return_value=object()
    ) as create, patch(
        'ocr.engine.run_ocr', side_effect=list(raw.values())
    ) as recognize:
        searches = trace_outline_parts(project)
    assert_all_matches(searches)
    assert opened.call_count == create.call_count == 1
    assert recognize.call_count == 3
    assert project == before


def test_repeat_reuses_pages_for_all_parts_without_ocr(all_parts):
    project, raw = all_parts
    first = trace_outline_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    with patch(
        'ocr.engine.create_ocr', side_effect=AssertionError('Repeated OCR')
    ):
        second = trace_outline_parts(project)
    assert_all_matches(second)
    assert {tag: result['matches'] for tag, result in second.items()} == {
        tag: result['matches'] for tag, result in first.items()
    }


def test_automatic_organization_traces_all_parts_without_row_clicks(all_parts):
    project, raw = all_parts
    trace_outline_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    before = deepcopy(project)
    tree = project['outline_organization']['tree']
    events = queue.Queue()
    with patch(
        'ocr.engine.create_ocr', side_effect=AssertionError('Repeated OCR')
    ):
        BomPdfTab._worker(
            'organize',
            dict(
                project=project,
                outline_path=tree['outline']['path'],
                outline_page=1,
                material_path=tree['material_list']['path'],
                material_report=project['material_report'],
                existing_tree=tree,
            ),
            events,
            threading.Event(),
        )
    messages = list(events.queue)
    assert not [event for event in messages if event[0] == 'error'], messages
    result = next(
        event[2] for event in messages if event[:2] == ('done', 'organize')
    )
    assert_all_matches(
        {
            node['tag']: node['drawing_search']
            for node in result['outline_organization']['tree']['nodes']
            if node['kind'] == 'nameplate'
        }
    )
    for tag, number in [('NP10', '381'), ('NP2', '382'), ('NP4', '383')]:
        group = next(
            group for group in outline_groups(result) if group['tag'] == tag
        )
        assert any(
            result['items'][part['index']]['bom']['item'] == number
            for device in group['devices']
            for part in device['parts']
            if part['index'] is not None
        )
    assert project == before and result['items'] == before['items']


def test_saved_complete_results_skip_document_reads(all_parts):
    project, raw = all_parts
    result = trace_project_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    with patch(
        'pymupdf.open', side_effect=AssertionError('Completed trace reread')
    ):
        searches = trace_outline_parts(result)
    assert_all_matches(searches)
    assert all(
        current_drawing_search(result['outline_organization']['tree'], node)
        for node in result['outline_organization']['tree']['nodes']
        if node['kind'] == 'nameplate'
    )


def test_manual_bom_choice_survives_automatic_outline_search(all_parts):
    project, raw = all_parts
    bind_bom_item(project, 'NP10', 1, 'Independent reviewed assembly choice')
    before = deepcopy(project)
    result = trace_project_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    group = next(
        group for group in outline_groups(result) if group['tag'] == 'NP10'
    )
    assert {
        part['index'] for device in group['devices'] for part in device['parts']
    } == {1}
    assert (
        result['outline_organization']['bom_bindings']
        == before['outline_organization']['bom_bindings']
    )
    assert result['items'] == before['items'] and project == before


def test_cancel_retains_page_cache_without_publishing_partial_project(
    all_parts,
):
    project, raw = all_parts
    before = deepcopy(project)
    cancel = threading.Event()

    def recognize(image, number):
        if number == 4:
            cancel.set()
        return raw.get(number, [])

    with pytest.raises(PdfExtractionCancelled):
        trace_project_parts(project, recognize=recognize, cancel=cancel)
    assert project == before
    resumed = Mock(side_effect=lambda image, number: raw.get(number, []))
    assert_all_matches(trace_outline_parts(project, recognize=resumed))
    assert [call.args[1] for call in resumed.call_args_list] == [4]


def test_source_change_during_batch_rejects_all_results(all_parts):
    project, raw = all_parts
    before = deepcopy(project)

    def recognize(image, number):
        if number == 4:
            from pathlib import Path

            Path(project['bom']['path']).write_bytes(b'changed')
        return raw.get(number, [])

    with pytest.raises(ValueError, match='Source document changed'):
        trace_project_parts(project, recognize=recognize)
    assert project == before


def test_parts_excluded_from_measurement_checks_still_get_outline_matches(
    all_parts,
):
    project, raw = all_parts
    project['items'][-1].update(
        required=False, scope_note='Excluded from automatic measurement checks'
    )
    before = deepcopy(project)
    result = trace_project_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    searches = {
        node['tag']: node['drawing_search']
        for node in result['outline_organization']['tree']['nodes']
        if node['kind'] == 'nameplate'
    }
    assert_all_matches(searches)
    assert not result['items'][-1]['required']
    assert result['items'] == before['items'] and project == before


def test_parts_pdf_tree_gets_all_matches_without_selecting_rows(
    all_parts, tmp_path
):
    project, raw = all_parts
    trace_outline_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, project['outline_organization']['tree'])
        with patch(
            'ocr.engine.create_ocr', side_effect=AssertionError('Repeated OCR')
        ):
            assert tab._maybe_organize()
            deadline = time.monotonic() + 15
            while tab.running and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
        assert not tab.running, tab.status.get()
        assert '3/3 part labels' in tab.status.get()
        for tag, item in [('NP10', '381'), ('NP2', '382'), ('NP4', '383')]:
            indexes = tab.group_locations[f'outline:{tag}']['indexes']
            assert any(
                tab.project['items'][index]['bom']['item'] == item
                for index in indexes
            )
        saved = tmp_path / 'all-parts-project.json'
        with patch(
            'bom_pdf_ui.filedialog.asksaveasfilename', return_value=str(saved)
        ):
            tab._save()
        restored = validate_inventory(json.loads(saved.read_text()))
        tree = restored['outline_organization']['tree']
        assert_all_matches(
            {
                node['tag']: current_drawing_search(tree, node)
                for node in tree['nodes']
                if node['kind'] == 'nameplate'
            }
        )
        assert restored['items'] == project['items']
    finally:
        root.destroy()


@pytest.mark.parametrize(
    'printed,expected',
    [
        ('H1L', True),
        ('H1L_EXTRA', False),
        ('H1L2', False),
        ('H1L-1', False),
        ('H1L/1', False),
    ],
)
def test_embedded_device_tag_links_parts_without_repeating_the_label_phrase(
    all_parts, printed, expected
):
    project, raw = all_parts
    node = next(
        node
        for node in project['outline_organization']['tree']['nodes']
        if node['tag'] == 'NP4'
    )
    node['nameplate']['text'] = 'H1L (OPERATION COUNTER)'
    raw[4] = [words(printed + ' 0464637', 100, 240)]
    searches = trace_outline_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    assert bool(searches['NP4']['matches']) == expected
    if expected:
        assert [
            match['bom']['item'] for match in searches['NP4']['matches']
        ] == ['383']
        assert any(
            'exact printed device tag: H1L' in entry['label']
            for entry in searches['NP4']['matches'][0]['evidence']
        )
        assert not searches['NP4']['verified']


def test_completed_parts_appear_and_survive_cancel_while_other_pages_read(
    all_parts,
):
    project, raw = all_parts

    def seed(image, number):
        if number == 4:
            raise PdfExtractionCancelled('Seed only the completed pages')
        return raw.get(number, [])

    with pytest.raises(PdfExtractionCancelled):
        trace_outline_parts(project, recognize=seed)
    entered, release = threading.Event(), threading.Event()

    def recognize(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return raw[4]

    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, project['outline_organization']['tree'])
        with patch('ocr.engine.create_ocr', return_value=object()), patch(
            'ocr.engine.run_ocr', side_effect=recognize
        ):
            assert tab._maybe_organize()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                root.update()
                if (
                    entered.is_set()
                    and tab.group_locations['outline:NP10']['indexes']
                    and tab.group_locations['outline:NP2']['indexes']
                ):
                    break
                time.sleep(0.01)
            assert tab.running and entered.is_set()
            assert tab.group_locations['outline:NP10']['indexes']
            assert tab.group_locations['outline:NP2']['indexes']
            tab.cancel.set()
            release.set()
            while tab.running and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
        assert not tab.running
        assert tab.group_locations['outline:NP10']['indexes']
        assert tab.group_locations['outline:NP2']['indexes']
        assert tab.project['items'] == project['items']
    finally:
        release.set()
        root.destroy()


@pytest.mark.parametrize('stale,canceled', [(True, False), (False, True)])
def test_stale_or_canceled_partial_outline_results_are_ignored(
    all_parts, stale, canceled
):
    project, raw = all_parts
    completed = trace_project_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, project['outline_organization']['tree'])
        tab.running = True
        tab._job_kind = 'organize'
        key = tab._organization_key(tab._organization_arguments())
        tab._outline_job_key = key
        before = deepcopy(tab.project)
        if canceled:
            tab.cancel.set()
        tab.events.put(
            (
                'outline_partial',
                'stale' if stale else key,
                {'project': completed},
            )
        )
        tab._poll()
        assert tab.project == before
        tab.running = False
    finally:
        root.destroy()


def test_partial_tree_updates_do_not_invalidate_their_own_completion(all_parts):
    project, raw = all_parts
    completed = trace_project_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    completed['outline_organization']['tree']['nodes'][0][
        'equipment_association'
    ] = {'status': 'REVIEW', 'reason': 'Refreshed outline evidence'}
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, project['outline_organization']['tree'])
        tab.running = True
        tab._job_kind = 'organize'
        key = tab._organization_key(tab._organization_arguments())
        tab._outline_job_key = key
        tab.events.put(
            ('outline_partial', key, {'project': deepcopy(completed)})
        )
        tab.events.put(('done', 'organize', completed))
        with patch.object(tab, '_queue_organize') as restart:
            tab._poll()
        restart.assert_not_called()
        assert (
            tab.project['outline_organization']
            == completed['outline_organization']
        )
        assert not tab.running
    finally:
        root.destroy()


def test_multiple_bom_components_share_one_device_row_without_losing_candidates(
    all_parts,
):
    project, raw = all_parts
    extra = deepcopy(project['items'][-1])
    extra['id'] = 'counter-frame'
    extra['bom'].update(
        item='384',
        part_number='FRAME-004',
        description='COUNTER FRAME',
        manufacturer_info='HENGSTLER - X-1',
    )
    project['items'].append(extra)
    project['material_report']['actual_bom']['rows'] = deepcopy(
        [item['bom'] for item in project['items']]
    )
    node = next(
        node
        for node in project['outline_organization']['tree']['nodes']
        if node['tag'] == 'NP4'
    )
    node['nameplate']['text'] = 'H1L (OPERATION COUNTER)'
    result = trace_project_parts(
        project, recognize=lambda image, number: raw.get(number, [])
    )
    group = next(
        group for group in outline_groups(result) if group['tag'] == 'NP4'
    )
    devices = [
        device for device in group['devices'] if device['node_tag'] == 'NP4'
    ]
    assert len(devices) == 1
    assert {
        result['items'][part['index']]['bom']['item']
        for part in devices[0]['parts']
    } == {'383', '384'}
    assert devices[0]['association']['status'] == 'REVIEW'
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, result, result['outline_organization']['tree'])
        assert len(tab.group_locations['outline:NP4']['indexes']) == 2
        assert not tab.project['items'][-1].get('confirmed_pdf')
    finally:
        root.destroy()


def test_unmatched_outline_label_says_not_found(all_parts):
    project, raw = all_parts
    node = next(node for node in project['outline_organization']['tree']['nodes'] if node['tag'] == 'NP10')
    node['nameplate']['text'] = 'UNLISTED SENSOR'
    result = trace_project_parts(project, recognize=lambda image, number: raw.get(number, []))
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, result, result['outline_organization']['tree'])
        tab.pdf_discovery_only = True
        tab._populate()
        assert tab.tree.set('outline:NP10', 'status') == 'No PDF found'
        assert not tab.group_locations['outline:NP10']['indexes']
    finally:
        root.destroy()
