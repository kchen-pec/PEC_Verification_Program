"""Bus reference nameplates need their own hole checks, not component drawings."""

from copy import deepcopy
import json
import tkinter as tk
from unittest.mock import patch

import ezdxf
import pytest

from comparison.bom_outline import attach_outline_tree, bind_bom_item, outline_groups
from comparison.bom_pdf_inventory import validate_inventory
from comparison.component_cross_reference import cross_reference_components
from comparison.nameplate_checks import find_nameplates
from comparison.part_discovery import build_part_tree, component_kind, component_pdf_required
from comparison.parts_view import LABEL_ONLY_STATUS
from input.dxf import extract_dxf
from test_bom_outline import make_tab
from test_cs_tree_level import cs_project
from test_optimization_regressions import mapped
from comparison.project_layout import apply_tag_detail_map


@pytest.mark.parametrize('text', ['115kV "RED" BUS 1', '115kV "RED" BUS',
                                  '115KV RED BUS 1', '13.8 kV BUS 2'])
def test_bus_reference_is_information_without_a_component_pdf(text):
    node = {'kind': 'nameplate', 'tag': 'NP5', 'nameplate': {'text': text}}
    assert component_kind(text) == 'information'
    assert not component_pdf_required(node)


@pytest.mark.parametrize('text', ['I/O PROCESSOR', 'VOLTAGE TRANSFORMER -BA9',
                                  '115kV BUS VOLTAGE SELECTOR SWITCH', 'BUS BAR HOLDER'])
def test_np5_and_bus_hardware_in_other_projects_still_require_parts(text):
    assert component_pdf_required({'kind': 'nameplate', 'tag': 'NP5', 'nameplate': {'text': text}})


def bus_project(tmp_path):
    project, tree, report = cs_project(tmp_path, '1', False)
    plates = [n['nameplate'] for n in tree['nodes'] if n['kind'] == 'nameplate']
    plates.append({'tag': 'NP5', 'text': '115kV "RED" BUS 1',
                   'source': {'page': 1, 'bbox': {}}})
    tree = build_part_tree(dict(tree['outline'], plates=plates), report)
    return attach_outline_tree(project, tree)


def test_bus_number_does_not_guess_an_unrelated_material_device(tmp_path):
    project = bus_project(tmp_path)
    node = next(n for n in project['outline_organization']['tree']['nodes'] if n['tag'] == 'NP5')
    assert node['role'] == 'information' and not node['candidates']


def test_imported_bus_label_does_not_report_a_missing_component_detail(mapped):
    project, path, data = mapped
    data['entries'].append({'tag': 'NP5', 'description': '115kV "RED" BUS 1', 'detail': None})
    path.write_text(json.dumps(data))
    result = apply_tag_detail_map(project, path)
    assert not any(issue.startswith('NP5:') for issue in result['tag_detail_map']['issues'])
    bus = next(group for group in outline_groups(result) if group['tag'] == 'NP5')
    assert not bus['component_pdf_required'] and not bus['devices']
    assert result['items'] == project['items']


def test_old_bus_groups_keep_all_bom_parts_but_do_not_request_a_pdf(tmp_path):
    project = bus_project(tmp_path)
    tree = project['outline_organization']['tree']
    node = next(n for n in tree['nodes'] if n['tag'] == 'NP5')
    node['role'] = None  # Legacy saved projects need no migration.
    for device in tree['nodes']:
        if device.get('display_tag') == '1':
            device['parent_tag'] = 'NP5'
    bind_bom_item(project, 'NP5', 2, 'Older mistaken association')
    original = deepcopy(project)
    groups = outline_groups(validate_inventory(json.loads(json.dumps(project))))
    bus = next(g for g in groups if g['tag'] == 'NP5')
    assert not bus['component_pdf_required'] and not bus['devices']
    assert {p['index'] for g in groups for d in g['devices'] for p in d['parts'] if p['index'] is not None} == set(range(len(project['items'])))
    assert project == original
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        assert tab.tree.set('outline:NP5', 'status') == LABEL_ONLY_STATUS
        assert not tab.tree.get_children('outline:NP5')
        tab.tree.selection_set('outline:NP5')
        tab._selected(None)
        details = tab.details.get('1.0', 'end')
        assert 'mounting holes' in details and 'No matching BOM item' not in details
        with patch('webbrowser.open') as browser, patch('bom_match_ui.BomMatchPicker') as picker:
            tab._find_online()
            tab._choose_bom_match()
            browser.assert_not_called()
            picker.assert_not_called()
        tab._next_issue()
        assert tab.tree.selection() != ('outline:NP5',)
        for issue in ('Missing PDFs', 'Unlinked items', 'Needs review', 'Failed measurements'):
            tab.issue_filter.set(issue)
            assert not tab.tree.exists('outline:NP5')
        assert tab.project['items'] == original['items']
    finally:
        root.destroy()


def test_bus_nameplate_still_fails_wrong_mounting_holes(tmp_path):
    doc = ezdxf.new()
    doc.units = 1
    model = doc.modelspace()
    model.add_lwpolyline([(0, 0), (2, 0), (2, 1), (0, 1)], close=True)
    model.add_text('NP5', dxfattribs={'insert': (.5, .6), 'height': .1})
    model.add_text('115kV "RED" BUS 1', dxfattribs={'insert': (.5, .4), 'height': .1})
    for x in (.235, 1.765):
        model.add_circle((x, .5), .1)
    path = tmp_path / 'panel.dxf'
    doc.saveas(path)
    plates = find_nameplates(extract_dxf(path))
    assert plates and plates[0]['identified'] and plates[0]['check']['status'] == 'FAIL'
    report = cross_reference_components(bus_project(tmp_path), path)
    assert 'NP5' not in {n['tag'] for n in report['unresolved_outline_components']}
    assert 'NP5' in {n['tag'] for n in report['reference_outline_labels']}
