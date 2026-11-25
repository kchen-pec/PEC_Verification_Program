"""Unique part rows, reviewed matches, actionable statuses and issue navigation."""

from copy import deepcopy
import json
import tkinter as tk
from unittest.mock import patch

import pytest

from comparison.bom_outline import attach_outline_tree, bind_bom_item, outline_groups
from comparison.bom_pdf_inventory import validate_inventory
from comparison.parts_view import bom_match_indexes, bom_source_text, item_issues, unique_part_rows, unlinked_status
from test_bom_outline import make_tab
from test_cs_tree_level import cs_project


@pytest.fixture
def parts_view(tmp_path):
    project, tree, _ = cs_project(tmp_path, 'CS-QZ1', False)
    root = tk.Tk()
    root.withdraw()
    tab = make_tab(root, project, tree)
    yield root, tab
    root.destroy()


def test_unique_rows_retain_material_only_rows_and_all_evidence():
    references = [{'index': 1, 'node_tag': 'CS1', 'result_index': 0},
                  {'index': 1, 'node_tag': 'CS1', 'result_index': 1},
                  {'index': None, 'node_tag': 'CS1', 'result_index': 2},
                  {'index': None, 'node_tag': 'CS1', 'result_index': 3}]
    original = deepcopy(references)
    rows = unique_part_rows(references)
    assert len(rows) == 3 and len(rows[0]['evidence_references']) == 2
    assert references == original


def test_one_bom_row_per_device_keeps_both_supporting_material_rows(parts_view):
    _, tab = parts_view
    cs = next(row for row, group in tab.group_locations.items()
              if group['kind'] == 'device' and group['device']['label'] == 'CS-QZ1')
    assert len(tab.tree.get_children(cs)) == 2
    part = next(row for row in tab.tree.get_children(cs) if tab.locations[row] == (1, None))
    assert len(tab.part_references[part]) == 2
    tab.tree.selection_set(part)
    tab._selected(None)
    text = tab.details.get('1.0', 'end')
    assert 'Supporting evidence (2 references; one BOM item)' in text
    assert 'CONTROL SWITCH' in text and 'RED PILOT LIGHT' in text
    assert len(tab.project['items']) == 3


def test_specific_statuses_keep_same_model_rows_from_different_sources_distinct(parts_view):
    _, tab = parts_view
    project = tab.project
    assert unlinked_status(project, 'CAMERA')[0] == 'Not found'
    first = deepcopy(project['items'][0])
    first['id'] = 'camera-electrical'
    first['bom'].update(description='CAMERA', remarks='CAM1')
    project['items'].append(first)
    assert unlinked_status(project, 'CAMERA')[0] == 'BOM match available'
    second = deepcopy(first)
    second['id'] = 'camera-mechanical'
    second['bom']['page'] = 2
    project['items'].append(second)
    assert bom_match_indexes(project, 'CAMERA') == [3, 4]
    assert unlinked_status(project, 'CAMERA')[0] == 'Multiple possible matches'
    assert bom_match_indexes(project, 'CAMERA SELECTOR') == []
    tab._populate()
    assert tab.tree.set('outline:NP2', 'status') == 'Multiple possible matches'
    tab.tree.selection_set('outline:NP2')
    tab._selected(None)
    assert 'Choose BOM match' in tab.details.get('1.0', 'end')
    row = dict(first['bom'], bom_source={'path': r'C:\project\mechanical.pdf', 'page': 4})
    assert bom_source_text(project, row) == 'mechanical.pdf page 4'


def test_reviewed_match_retains_other_links_and_survives_save_reorganize(parts_view):
    _, tab = parts_view
    project = tab.project
    items = deepcopy(project['items'])
    bind_bom_item(project, 'NP2', 0, 'Checked the electrical BOM remarks and equipment schedule')
    bind_bom_item(project, 'NP2', 1, 'Checked lamp in the same assembly')
    groups = outline_groups(project)
    camera = next(g for g in groups if g['tag'] == 'NP2')
    assert {p['index'] for d in camera['devices'] for p in d['parts']} == {0, 1}
    assert len(camera['devices']) == 1
    assert not groups[-1]['devices']
    assert any(g['tag'] == 'NP1' and g['devices'] for g in groups)
    assert project['items'] == items
    restored = validate_inventory(json.loads(json.dumps(project)))
    rebuilt = attach_outline_tree(restored, deepcopy(restored['outline_organization']['tree']))
    assert rebuilt['outline_organization']['bom_bindings'] == project['outline_organization']['bom_bindings']
    tab._populate()
    cs = [r for r, g in tab.group_locations.items() if g['kind'] == 'device' and g['group']['tag'] == 'NP2']
    assert len(cs) == 1 and len(tab.tree.get_children(cs[0])) == 2
    changed = deepcopy(restored['outline_organization']['tree'])
    changed['outline']['page'] += 1
    assert not attach_outline_tree(restored, changed)['outline_organization'].get('bom_bindings')
    changed['outline']['sha256'] = 'changed'
    assert not attach_outline_tree(restored, changed)['outline_organization'].get('bom_bindings')
    restored['outline_organization']['bom_bindings']['NP2'][0]['bom']['part_number'] = 'wrong'
    with pytest.raises(ValueError, match='BOM match source'):
        validate_inventory(restored)


def test_picker_explicit_selection_note_and_stale_project_guard(parts_view):
    _, tab = parts_view
    tab.tree.selection_set('outline:NP2')
    picker = tab._choose_bom_match()
    assert not picker.tree.get_children()
    picker.search.set('')
    assert len(picker.tree.get_children()) == 3
    assert picker.tree.set('0', 'manufacturer') == 'ABB'
    assert picker.tree.set('0', 'model') == 'CL-100R'
    assert 'bom.pdf page 1' in picker.tree.set('0', 'source')
    picker.tree.selection_set('0')
    with patch('bom_match_ui.messagebox.showerror') as error:
        picker._apply()
        assert error.called and not tab.project['outline_organization'].get('bom_bindings')
    picker.note.set('Electrical schedule checked')
    picker._apply()
    assert tab.project['outline_organization']['bom_bindings']['NP2'][0]['item_id'] == tab.project['items'][0]['id']
    tab.tree.selection_set('outline:NP2')
    picker = tab._choose_bom_match()
    picker.search.set('')
    picker.tree.selection_set('1')
    picker.note.set('Another source checked')
    old = tab.project
    tab.project = deepcopy(old)
    with patch('bom_match_ui.messagebox.showerror') as error:
        picker._apply()
        assert 'Project changed' in error.call_args.args[1]
    assert len(old['outline_organization']['bom_bindings']['NP2']) == 1
    picker.destroy()


def test_issue_filters_next_issue_and_live_measurement_updates(parts_view):
    _, tab = parts_view
    before = deepcopy(tab.project)
    tab.project['items'][0]['candidates'] = []
    tab.project['items'][1]['measurement_comparison'] = {'status': 'FAIL'}
    tab._populate()
    for name, expected in [('Missing PDFs', {0}), ('Failed measurements', {1}),
                           ('Unlinked items', {0, 1})]:
        tab.issue_filter.set(name)
        assert {i for i, candidate in tab.locations.values() if candidate is None} == expected
    tab.issue_filter.set('Failed measurements')
    assert not tab.tree.exists('outline:NP2')
    tab._next_issue()
    selected = tab.tree.selection()[0]
    assert tab.locations[selected] == (1, None) and tab.show_details.get()
    tab._next_issue()
    assert tab.tree.selection() == (selected,)
    tab.project['items'][1]['measurement_comparison'] = {'status': 'PASS'}
    tab._refresh_live_checks({1})
    assert not tab.locations
    tab._next_issue()
    assert 'No issues match' in tab.status.get()
    tab.issue_filter.set('Needs review')
    assert {i for i, candidate in tab.locations.values() if candidate is None} == {0, 1, 2}
    tab.issue_filter.set('All')
    assert len(tab.project['items']) == len(before['items'])


def test_pass_does_not_hide_identity_or_placement_review(parts_view):
    _, tab = parts_view
    item = tab.project['items'][0]
    item['measurement_comparison'] = {'status': 'PASS'}
    assert 'Needs review' in item_issues(item, linked=True)
    item['confirmed_pdf'] = {'path': item['candidates'][0]['path']}
    assert 'Needs review' not in item_issues(item, linked=True)
    assert 'Unlinked items' in item_issues(item, linked=False)


def test_setting_group_moves_only_the_selected_reviewed_match(parts_view):
    _, tab = parts_view
    bind_bom_item(tab.project, 'NP2', 0, 'First part checked')
    bind_bom_item(tab.project, 'NP2', 1, 'Second part checked')
    tab._populate()
    part = next(row for row, refs in tab.part_references.items()
                if refs[0].get('review_note') == 'First part checked')
    tab.tree.selection_set(part)
    tab.outline_group_choice.set('NP1: CIRCUIT BREAKER')
    with patch('bom_pdf_ui.simpledialog.askstring', return_value='Corrected from the equipment schedule'):
        tab._set_outline_group()
    bindings = tab.project['outline_organization']['bom_bindings']
    assert [m['item_id'] for m in bindings['NP1']] == [tab.project['items'][0]['id']]
    assert [m['item_id'] for m in bindings['NP2']] == [tab.project['items'][1]['id']]
    device = next(row for row, context in tab.group_locations.items()
                  if context.get('device', {}).get('bom_match') and context['group']['tag'] == 'NP2')
    tab.tree.selection_set(device)
    tab.outline_group_choice.set('NP1: CIRCUIT BREAKER')
    with patch('bom_pdf_ui.simpledialog.askstring', return_value='Assembly schedule checked'):
        tab._set_outline_group()
    assert not bindings['NP2']
    assert len(bindings['NP1']) == 2


def test_next_issue_continues_from_selected_pdf(parts_view):
    _, tab = parts_view
    cs = next(row for row, group in tab.group_locations.items()
              if group['kind'] == 'device' and group['device']['label'] == 'CS-QZ1')
    first, second = tab.tree.get_children(cs)
    pdf = next(row for row in tab.tree.get_children(first) if tab.locations.get(row, (None, None))[1] is not None)
    tab.tree.selection_set(pdf)
    tab._next_issue()
    assert tab.tree.selection() == (second,)
