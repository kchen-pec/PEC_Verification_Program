"""The printed legend leads the list; part/PDF branches open only on request."""

from copy import deepcopy
import json
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch

from comparison.bom_outline import outline_groups, _restore_reviewed_links, attach_outline_tree
from comparison.part_discovery import build_part_tree, parse_nameplates
from part_discovery_ui import PartDiscoveryTab
from test_bom_outline import make_tab, part_indexes
from test_bom_workflow import workflow, connected_project
from test_cs_tree_level import cs_project
from test_nameplate_table import item
from test_optimization_regressions import mapped
from comparison.project_layout import apply_tag_detail_map


def all_rows(tree, parent=''):
    for row in tree.get_children(parent):
        yield row
        yield from all_rows(tree, row)


def assert_collapsed(tree):
    assert tree.get_children()
    assert all(not tree.item(row, 'open') for row in all_rows(tree))


def test_device_table_keeps_switches_and_slash_tags_in_printed_order():
    labels = [('CS-QA1', 'CIRCUIT BREAKER 52-04 GBR2'),
              ('CS-QZ1/G', 'GROUND SWITCH 57-041'),
              ('143LR/52-04', 'REMOTE / LOCAL SWITCH'),
              ('43BA', '43 BA CUT IN CUT OUT'),
              ('NP10', 'CAMERA'), ('NP2', 'I/O PROCESSOR')]
    items = [item('DEVICE', 100, 10), item('NAMEPLATE TEXT', 200, 10, 100)]
    for order, (tag, text) in enumerate(labels):
        y = 40 + order * 20
        items.extend([item(tag, 100, y), item(text, 180, y, 180)])
    items.extend([item('NP99', 600, 450), item('123', 100, 200), item('DIMENSION', 180, 200)])
    parsed = parse_nameplates(items, scale=1, page_number=7)
    assert [(plate['tag'], plate['text']) for plate in parsed] == labels
    assert [plate['source']['legend_order'] for plate in parsed] == list(range(len(labels)))
    assert all(plate['source']['page'] == 7 for plate in parsed)


def test_unlinked_cs_and_other_parts_follow_all_outline_roots(tmp_path):
    project, tree, _ = cs_project(tmp_path, 'CS-QA1', False)
    extra = deepcopy(project['items'][0])
    extra.update(id='extra:99')
    extra['bom'].update(item='99', part_number='W-999-999', location='K99')
    project['items'].append(extra)
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        before = deepcopy(tab.project)
        roots = list(tab.tree.get_children())
        cs = next(row for row in roots if tab.group_locations[row].get('device', {}).get('label') == 'CS-QA1')
        assert roots.index(cs) > roots.index('outline:NP2')
        assert roots[-1] == 'outline:unassigned'
        assert_collapsed(tab.tree)
        tab._populate()
        assert list(tab.tree.get_children()) == roots
        assert tab.project == before
    finally:
        root.destroy()


def test_source_legend_text_and_order_replace_generic_device_headings(tmp_path):
    project, old, report = cs_project(tmp_path, 'CS-QA1', True)
    # Saved node order is deliberately different from the printed row order.
    plates = [
        {'tag': 'NP2', 'text': 'CAMERA', 'source': {'legend_order': 2}},
        {'tag': 'CS-QA1', 'text': 'CIRCUIT BREAKER 52-04 GBR2', 'source': {'legend_order': 0}},
        {'tag': 'NP1', 'text': 'CIRCUIT BREAKER', 'source': {'legend_order': 1}},
    ]
    tree = build_part_tree(dict(old['outline'], plates=plates), report)
    next(n for n in tree['nodes'] if n['tag'] == 'CS-QA1')['project_description'] = 'GENERIC SWITCH DESCRIPTION'
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        original = deepcopy(tab.project)
        assert tab.tree.get_children()[:3] == ('outline:CS-QA1', 'outline:NP1', 'outline:NP2')
        assert tab.tree.item('outline:CS-QA1', 'text') == 'CS-QA1: CIRCUIT BREAKER 52-04 GBR2'
        assert not any(context['kind'] == 'device' and context['device']['label'] == 'CS-QA1'
                       for context in tab.group_locations.values())
        assert {tab.locations[row][0] for row in tab.tree.get_children('outline:CS-QA1')} == {0, 1}
        assert part_indexes(outline_groups(tab.project)) == set(range(3))
        assert_collapsed(tab.tree)
        assert tab.project == original
        assert all(not node['layout_verified'] and not node['part_link_confirmed'] for node in tree['nodes'])
    finally:
        root.destroy()


def test_user_can_open_one_switch_without_opening_its_parts_or_other_branches(tmp_path):
    project, tree, _ = cs_project(tmp_path, 'CS-QA1', True)
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        assert_collapsed(tab.tree)
        cs = next(row for row in tab.tree.get_children() if tab.group_locations[row].get('device', {}).get('label') == 'CS-QA1')
        tab.tree.item(cs, open=True)
        tab._populate()
        assert tab.tree.item(cs, 'open')
        assert all(not tab.tree.item(row, 'open') for row in all_rows(tab.tree) if row != cs)
        tab.tree.item(cs, open=False)
        tab.search.set('CS-QA1')
        assert_collapsed(tab.tree)
        tab.search.set('')
        tab._switch_filter = {'np_tag': 'NP1', 'device_tag': 'CS-QA1',
                              'bom_sha256': tab.project['bom']['sha256'],
                              'outline_sha256': tree['outline']['sha256']}
        tab._populate()
        assert tab.tree.exists('switch:device')
        assert_collapsed(tab.tree)
    finally:
        root.destroy()


def test_loading_project_starts_collapsed_even_if_same_project_was_open(workflow, tmp_path):
    _, frame = workflow
    tab = frame.pdfs
    for row in all_rows(tab.tree):
        tab.tree.item(row, open=True)
    saved = tmp_path / 'inventory.json'
    saved.write_text(json.dumps(tab.project), encoding='utf-8')
    with patch('bom_pdf_ui.filedialog.askopenfilename', return_value=str(saved)), patch.object(tab, '_start'):
        frame.load()
    assert_collapsed(tab.tree)


def test_rebuilding_complete_legend_keeps_project_tag_detail_annotations(mapped):
    project, path, _ = mapped
    project = apply_tag_detail_map(project, path)
    old = project['outline_organization']['tree']
    plates = [deepcopy(node['nameplate']) for node in old['nodes'] if node['kind'] == 'nameplate'
              and not node.get('tag_detail_source')]
    # Keep a map label that is now also present in the printed legend.
    plates.append({'tag': 'CS-QZ1', 'text': 'DISCONNECT SWITCH 89-041', 'source': {'legend_order': 0}})
    report = {'actual_bom': project['bom'], 'material_list': old['material_list'], 'results': []}
    rebuilt = build_part_tree(dict(old['outline'], plates=plates), report)
    _restore_reviewed_links(rebuilt, old)
    refreshed = attach_outline_tree(project, rebuilt)
    assert refreshed['tag_detail_map'] == project['tag_detail_map']
    assert refreshed['items'] == project['items']
    for node in old['nodes']:
        if node.get('tag_detail_source'):
            restored = next(n for n in rebuilt['nodes'] if n['tag'] == node['tag'])
            for field in ('tag_detail_source', 'detail', 'project_description'):
                assert restored[field] == node[field]
    group = next(group for group in outline_groups(refreshed) if group['tag'] == 'CS-QZ1')
    assert group['label'] == 'DISCONNECT SWITCH 89-041'


def test_discovery_view_also_starts_collapsed_and_keeps_unassigned_at_bottom(tmp_path):
    _, tree, report = cs_project(tmp_path, 'CS-QA1', False)
    root = tk.Tk()
    root.withdraw()
    try:
        tab = PartDiscoveryTab(root, material_tab=SimpleNamespace(report=report), on_compare=lambda *_: None)
        tab.tree_data = tree
        tab._populate()
        assert_collapsed(tab.tree)
        # NP labels come before CS devices that have no outline association.
        roots = tab.tree.get_children()
        cs = next(row for row in roots if tab.tree.item(row, 'text').startswith('CS-QA1 '))
        assert roots.index(cs) >= 2
        if any(tab.tree.item(row, 'text') == 'Equipment unassigned / review' for row in roots):
            assert tab.tree.item(roots[-1], 'text') == 'Equipment unassigned / review'
    finally:
        root.destroy()
