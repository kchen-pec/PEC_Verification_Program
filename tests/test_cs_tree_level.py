"""CS devices share the NP display level without changing source associations."""

from copy import deepcopy
import json
from types import SimpleNamespace
import tkinter as tk
from unittest.mock import patch

import pytest

from comparison.bom_pdf_inventory import validate_inventory
from comparison.material_bom import compare_rows
from comparison.part_classification import classify_part
from comparison.part_discovery import build_part_tree, is_cs_tag
from input.pdf_dimensions import file_digest
from part_discovery_ui import PartDiscoveryTab
from test_bom_outline import make_tab
from test_bom_pdf_inventory import make_pdf
from test_material_bom import _bom, _material


def cs_project(tmp_path, tag, linked):
    sources = {}
    for name in ('outline', 'material', 'bom', 'part'):
        path = tmp_path / (name + '.pdf')
        make_pdf(path, ['Source evidence'])
        sources[name] = {'path': str(path), 'sha256': file_digest(path)}
    plates = [
        {'tag': 'NP1', 'text': 'CIRCUIT BREAKER', 'source': {'page': 1, 'bbox': {}}},
        {'tag': 'NP2', 'text': 'CAMERA', 'source': {'page': 1, 'bbox': {}}},
    ]
    materials, rows = [], []
    for index, (device, description) in enumerate([
        (tag, 'CONTROL SWITCH'), (tag, 'RED PILOT LIGHT'), ('R2-1', 'RED PILOT LIGHT'),
    ], 1):
        material = _material(device, 'ABB CL-100R', description)
        if linked or device == 'R2-1':
            material['equipment_section'] = {'text': 'CIRCUIT BREAKER', 'source': {'page': 1}}
        materials.append(material)
        rows.append(_bom(str(index), device, 'ABB - CL-100R', description))
    report = {
        'material_list': sources['material'], 'actual_bom': sources['bom'],
        'results': compare_rows(materials, rows),
    }
    tree = build_part_tree(dict(sources['outline'], page=1, plates=plates), report)
    project = {
        'kind': 'bom_pdf_inventory', 'schema_version': 1, 'bom': sources['bom'],
        'search_folders': [], 'indexed_pdfs': 0, 'search_errors': [],
        'native_text_search': False,
        'items': [
            {'id': f'{index}:{row["item"]}', 'bom': row,
             'classification': classify_part({}, row), 'required': True,
             'scope_note': '', 'confirmed_pdf': None,
             'candidates': [{'path': sources['part']['path'], 'score': 100,
                             'reason': 'Manual reference', 'manual': True}]}
            for index, row in enumerate(rows)
        ],
    }
    return project, tree, report


@pytest.mark.parametrize('tag,expected', [
    ('CS-QZ1', True), ('CS-Z1/G', True), ('CS-QZ1, CS-C9', True),
    ('cs-qa1', True), ('CS204', True), ('CS', True),
    ('MCS-QZ1', False), ('CST1', False), ('NP1', False), ('R2-1', False),
])
def test_cs_label_boundary(tag, expected):
    assert is_cs_tag(tag) is expected


@pytest.mark.parametrize('tag', ['CS-QZ1', 'CS-QA1', 'CS204', 'CS'])
@pytest.mark.parametrize('linked', [True, False])
def test_cs_roots_keep_parts_selection_and_saved_evidence(tmp_path, tag, linked):
    project, tree, report = cs_project(tmp_path, tag, linked)
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        before = deepcopy(tab.project)
        cs = next(row for row, group in tab.group_locations.items()
                  if group['kind'] == 'device' and group['device']['label'] == tag)
        assert tab.tree.parent(cs) == tab.tree.parent('outline:NP1') == ''
        assert {tab.locations[row][0] for row in tab.tree.get_children(cs)} == {0, 1}
        ordinary = next(row for row, group in tab.group_locations.items()
                        if group['kind'] == 'device' and group['device']['label'] == 'R2-1')
        assert tab.tree.parent(ordinary) == 'outline:NP1'
        assert not tab.tree.exists('outline:unassigned')
        tab.tree.selection_set(cs)
        tab._selected(None)
        assert 'CONTROL SWITCH' in tab.details.get('1.0', 'end')
        assert tab.outline_group_choice.get().startswith('NP1:') is linked
        part = tab.tree.get_children(cs)[0]
        tab.tree.selection_set(part)
        assert tab._selection()[0] is tab.project['items'][tab.locations[part][0]]
        pdf = next(row for row in tab.tree.get_children(part) if tab.locations.get(row, (None, None))[1] is not None)
        tab.tree.selection_set(pdf)
        assert tab._selection()[1]['path'] == project['items'][0]['candidates'][0]['path']
        tab.tree.item(cs, open=True)
        tab._populate()
        assert tab.tree.selection() == (pdf,)
        assert tab.tree.item(cs, 'open')
        assert tab.project == before
        saved = tmp_path / 'inventory.json'
        with patch('bom_pdf_ui.filedialog.asksaveasfilename', return_value=str(saved)):
            tab._save()
        restored = validate_inventory(json.loads(saved.read_text()))
        assert restored['items'] == before['items']
        assert restored['outline_organization'] == before['outline_organization']
        with patch('bom_pdf_ui.filedialog.askopenfilename', return_value=str(saved)):
            tab._load()
        assert tab.tree.exists(cs) and tab.tree.parent(cs) == ''
        assert tab.project['items'] == before['items']
        tab.search.set(tag)
        assert tab.tree.exists(cs) and tab.tree.parent(cs) == ''
        if linked:
            tab._choose_switch('NP1')
            tab.switch_tag.set(tag)
            tab._lookup_switch()
            assert tab.tree.parent('switch:device') == tab.tree.parent('switch:outline') == ''
            assert tab._summary_indexes('switch:outline') == {0, 1}
            assert tab._summary_indexes('switch:device') == {0, 1}
    finally:
        root.destroy()


@pytest.mark.parametrize('linked', [True, False])
def test_discovery_view_also_keeps_cs_at_nameplate_level(tmp_path, linked):
    _, tree, report = cs_project(tmp_path, 'CS-QZ1', linked)
    root = tk.Tk()
    root.withdraw()
    try:
        tab = PartDiscoveryTab(root, material_tab=SimpleNamespace(report=report),
                               on_compare=lambda *_: None)
        tab.tree_data = tree
        before = deepcopy(tree)
        tab._populate()
        cs = next(row for row, location in tab.tree_items.items()
                  if location[0] == 'device_group'
                  and tree['nodes'][location[1]]['display_tag'] == 'CS-QZ1')
        assert tab.tree.parent(cs) == ''
        assert len(tab.tree.get_children(cs)) == 2
        assert not any(tab.tree.item(row, 'text') == 'Equipment unassigned / review'
                       for row in tab.tree.get_children())
        tab.tree.selection_set(cs)
        tab._selected(None)
        assert tab.equipment_choice.get().startswith('NP1:') is linked
        assert tree == before
        tab.search_text.set('CS-QZ1')
        assert any(tab.tree.item(row, 'text').startswith('CS-QZ1 ')
                   for row in tab.tree.get_children())
    finally:
        root.destroy()
