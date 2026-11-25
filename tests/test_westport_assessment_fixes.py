"""Regressions from the real Westport workflow assessment."""

from copy import deepcopy
from types import SimpleNamespace
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from bom_match_ui import BomMatchPicker
from bom_workflow_ui import BomWorkflowFrame
from comparison.bom_outline import attach_outline_tree, bind_bom_item, organize_from_outline, outline_groups
from comparison.online_pdf import equipment_search_rows
from comparison.part_discovery import DISCOVERY_VERSION, build_part_tree, device_tags
from comparison.parts_view import bom_match_indexes
from comparison.switch_links import bom_location_indexes, location_tags, outline_switches
from test_cs_tree_level import cs_project


@pytest.mark.parametrize('parse', [location_tags, device_tags])
@pytest.mark.parametrize('tag', ['CS-QZ6/G', 'CS-QZ9/G', '143LR/52-04'])
def test_compound_tags_remain_atomic(parse, tag):
    assert parse(tag.lower()) == [tag]
    assert parse(f'{tag}, K1') == sorted([tag, 'K1'])


def test_compound_bom_lookup_does_not_match_base_or_separate_suffix():
    tags = ['CS-QZ6', 'CS-QZ6/G', 'G', '143LR/52-04', '143LR-52-04']
    project = {'items': [{'bom': {'location': tag}} for tag in tags]}
    for index, tag in enumerate(tags):
        assert bom_location_indexes(project, tag) == [index]


def test_printed_ground_switch_does_not_resolve_to_base_switch():
    project = {
        'items': [
            {'bom': {'location': tag, 'description': 'CONTROL SWITCH'}}
            for tag in ['CS-QZ6', 'CS-QZ6/G']
        ],
        'outline_organization': {
            'tree': {
                'outline': {},
                'nodes': [
                    {
                        'kind': 'nameplate',
                        'tag': 'NP1',
                        'role': 'control_switch:general',
                        'nameplate': {'text': 'CONTROL SWITCH CS-QZ6/G'},
                        'candidates': [],
                    }
                ],
            }
        },
    }
    (switch,) = outline_switches(project)
    assert switch['possible_tags'] == ['CS-QZ6/G']
    assert switch['device_tag'] == 'CS-QZ6/G'


@pytest.mark.parametrize('tag', ['CS-QZ6/G', '143LR/52-04'])
def test_compound_material_rows_reach_the_outline_group(tmp_path, tag):
    project, old, report = cs_project(tmp_path, tag, False)
    tree = build_part_tree(
        dict(
            old['outline'],
            plates=[
                {
                    'tag': tag,
                    'text': 'CONTROL SWITCH',
                    'source': {'legend_order': 0},
                }
            ],
        ),
        report,
    )
    devices = [
        node['display_tag']
        for node in tree['nodes']
        if node['kind'] == 'device_part'
    ]
    assert tag in devices and 'G' not in devices and '52-04' not in devices
    project = attach_outline_tree(project, tree)
    group = next(
        group for group in outline_groups(project) if group['tag'] == tag
    )
    assert {
        part['index'] for device in group['devices'] for part in device['parts']
    } == {0, 1}
    assert all(not node['part_link_confirmed'] for node in tree['nodes'])


def test_old_parser_cache_rebuilds_and_keeps_reviewed_bom_bindings(tmp_path):
    project, old, report = cs_project(tmp_path, 'CS-QZ6/G', False)
    outline = dict(
        old['outline'],
        plates=[
            {
                'tag': 'CS-QZ6/G',
                'text': 'GROUND SWITCH',
                'source': {'legend_order': 0},
            }
        ],
    )
    tree = build_part_tree(outline, report)
    tree['discovery_version'] = DISCOVERY_VERSION - 1
    project = attach_outline_tree(project, tree)
    bind_bom_item(project, 'CS-QZ6/G', 0, 'Checked the exact source tag')
    before = deepcopy(project)
    with patch(
        'comparison.bom_outline.read_nameplates', return_value=outline
    ) as read, patch(
        'comparison.bom_outline.refine_outline_locations', return_value=outline
    ), patch(
        'comparison.bom_outline.compare_documents'
    ) as compare:
        rebuilt = organize_from_outline(
            project,
            outline['path'],
            1,
            material_path=report['material_list']['path'],
            material_report=report,
            existing_tree=tree,
        )
    read.assert_called_once()
    compare.assert_not_called()
    assert (
        rebuilt['outline_organization']['tree']['discovery_version']
        == DISCOVERY_VERSION
    )
    assert (
        rebuilt['outline_organization']['bom_bindings']
        == before['outline_organization']['bom_bindings']
    )
    assert rebuilt['items'] == before['items'] and project == before


@pytest.fixture
def counter_project():
    rows = [
        (
            '117',
            'W-626-131',
            'COUNTER, 6 FIGURES, MANUAL RESET 125VDC',
            '0 464 637',
            'H1L',
        ),
        ('396', 'W-680-421', 'FRAME FOR COUNTER', '1 405 491', 'H1L'),
        ('398', 'W-680-422', 'CONNECTION BOX FOR COUNTER', '1 405 464', 'H1L'),
        ('999', 'W-999-999', 'COUNTER', '0 464 999', 'H1L2'),
    ]
    return {
        'bom': {'path': 'electrical.pdf'},
        'items': [
            {
                'bom': {
                    'item': item,
                    'part_number': part,
                    'description': text,
                    'manufacturer_info': 'HENGSTLER - ' + model,
                    'location': location,
                    'page': 2,
                }
            }
            for item, part, text, model, location in rows
        ],
        'material_report': {
            'results': [
                {
                    'material': {
                        'description': 'TOTALIZING COUNTER, 6 DIGITS',
                        'device': 'H1L',
                        'manufacturer_info': 'HENGSTLER - 0 464 175',
                    },
                    'bom': None,
                }
            ]
        },
    }


def test_counter_picker_offers_item_117_without_approving_or_hiding_conflicts(
    counter_project,
):
    before = deepcopy(counter_project)
    assert bom_match_indexes(counter_project, 'H1L (OPERATION COUNTER)') == [
        0,
        1,
        2,
    ]
    root = tk.Tk()
    root.withdraw()
    on_select = Mock()
    try:
        picker = BomMatchPicker(
            root, counter_project, 'H1L (OPERATION COUNTER)', on_select
        )
        assert picker.tree.get_children() == ('0', '1', '2')
        values = picker.tree.item('0', 'values')
        assert values[0] == 'W-626-131 / 117' and values[3] == '0 464 637'
        assert 'electrical.pdf' in values[-1]
        on_select.assert_not_called()
    finally:
        root.destroy()
    assert counter_project == before


def test_counter_online_context_keeps_each_source_model_visible(
    counter_project,
):
    before = deepcopy(counter_project)
    rows = equipment_search_rows(counter_project, 'H1L (OPERATION COUNTER)')
    assert [row['manufacturer_info'] for row in rows] == [
        'HENGSTLER - 0 464 637',
        'HENGSTLER - 1 405 491',
        'HENGSTLER - 1 405 464',
        'HENGSTLER - 0 464 175',
    ]
    assert equipment_search_rows(counter_project, 'OPERATION COUNTER') == []
    assert bom_match_indexes(counter_project, 'OPERATION COUNTER') == []
    assert counter_project == before


def progress_frame(items):
    return SimpleNamespace(
        _stage=None,
        _pipeline_notice='',
        status=Mock(),
        material=SimpleNamespace(running=False),
        parts=SimpleNamespace(running=False),
        pdfs=SimpleNamespace(
            running=False,
            project={'items': items, 'source_issues': ['conflict']},
            _item_issue_flags={
                'missing': {'Unlinked items'},
                'available': set(),
            },
        ),
    )


@pytest.mark.parametrize('available', [False, True])
def test_banner_counts_unresolved_work_even_when_all_pdfs_exist(available):
    item = {'id': 'missing', 'required': True, 'bom': {}, 'candidates': []}
    if available:
        item['candidates'] = [
            {'path': 'counter.pdf', 'manual': True, 'part_document': True}
        ]
        item['bom'] = {'description': 'COUNTER'}
    frame = progress_frame([item])
    BomWorkflowFrame._progress_text(frame)
    message = frame.status.set.call_args.args[0]
    assert (
        f'{int(available)}/1 available; {int(not available)} need review'
        in message
    )
    assert '1 unlinked items; 1 source issues' in message
    assert 'ready' not in message.lower() and 'Verification' in message


def test_banner_excludes_out_of_scope_rows_and_handles_empty_inventory():
    frame = progress_frame([{'id': 'excluded', 'required': False}])
    BomWorkflowFrame._progress_text(frame)
    assert (
        frame.status.set.call_args.args[0]
        == 'No BOM items requiring PDFs are loaded.'
    )
    frame.pdfs.project['items'] = []
    BomWorkflowFrame._progress_text(frame)
    assert (
        frame.status.set.call_args.args[0]
        == 'No BOM items requiring PDFs are loaded.'
    )


def test_banner_does_not_overwrite_active_pipeline_or_pdf_search():
    frame = progress_frame([])
    frame._stage = 'search'
    BomWorkflowFrame._progress_text(frame)
    frame.status.set.assert_not_called()
    frame._stage = None
    frame.pdfs.running = True
    BomWorkflowFrame._progress_text(frame)
    assert frame.status.set.call_args.args[0].startswith('Finding part PDFs')
