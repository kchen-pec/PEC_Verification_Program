"""Native tag evidence, conservative placement and batch part-DXF checks."""

from copy import deepcopy
from unittest.mock import patch
import json
import tkinter as tk

import ezdxf
import pytest

from comparison.bom_outline import attach_outline_tree, set_outline_group
from comparison.switch_links import confirm_switch_link, location_tags
from comparison.component_cross_reference import cross_reference_components, tag_evidence
from test_bom_outline import pompano
from component_cross_reference_ui import ComponentCrossReferenceWindow
from test_drawing_part_links import camera_project


def panel_file(tmp_path):
    path = tmp_path / 'panel.dxf'
    doc = ezdxf.new()
    doc.units = 1
    doc.modelspace().add_text('01D1 / 01D10')
    block = doc.blocks.new('SWITCH')
    block.add_text('01G1')  # A definition alone is not a placement.
    insert = doc.modelspace().add_blockref('SWITCH', (10, 10))
    insert.add_attrib('DEVICE', '01D2', (10, 10))
    doc.saveas(path)
    return path


def test_batch_preserves_every_location_and_does_not_guess_outline(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    before = deepcopy(project)
    report = cross_reference_components(project, panel_file(tmp_path))
    first = next(r for r in report['rows'] if r['device_tag'] == '01D1')
    second = next(r for r in report['rows'] if r['device_tag'] == '01D2')
    assert first['dxf_tag_status'] == second['dxf_tag_status'] == 'TAG FOUND'
    assert len(first['dxf_tag_evidence']) == 1
    assert second['dxf_tag_evidence'][0]['source']['attribute_handle']
    assert first['identity_status'] == 'REVIEW'
    assert first['cutout_status'] == 'PLACEMENT REVIEW'
    assert first['dimension_status'] == 'PART DXF NEEDED'
    assert all(r['dxf_tag_status'] == 'TAG NOT FOUND' for r in report['rows'] if r['device_tag'] == '01G1')
    assert report['unresolved_outline_components']
    assert project == before


def test_reviewed_outline_link_does_not_confirm_cutout(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    confirm_switch_link(project, 'NP5', '01D1', 'Checked drawing label')
    report = cross_reference_components(project, panel_file(tmp_path))
    row = next(r for r in report['rows'] if r['device_tag'] == '01D1')
    assert row['identity_status'] == 'LINKED'
    assert row['outline_links'][0]['np_tag'] == 'NP5'
    assert row['cutout_status'] == 'PLACEMENT REVIEW'


def test_individual_part_dimensions_are_checked_once_per_part(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    number = next(i['bom']['part_number'] for i in project['items'] if 'CONTROL SWITCH' in i['bom']['description'])
    part_path = panel_file(tmp_path)
    measurement = {'category': 'linear', 'value': 1, 'unit': 'inch', 'verified': True, 'source': {'handle': 'D1'}}
    panel = {'details': {'DETAIL A': {'measurements': [measurement], 'thread_callouts': [], 'unresolved_dimensions': [], 'invalid_measurements': [], 'unverified_measurements': [], 'hole_callouts': []}}}
    part = {'purpose': 'part_measurements', 'part_number': number, 'measurements': [measurement], 'thread_callouts': [], 'unresolved_dimensions': []}
    with patch('comparison.component_cross_reference.extract_detail_measurements', return_value=panel), patch('comparison.component_cross_reference.extract_part', return_value=part) as extract:
        report = cross_reference_components(project, part_path, {number: part_path})
    rows = [r for r in report['rows'] if r['bom']['part_number'] == number]
    assert rows and all(r['dimension_status'] == 'PASS' for r in rows)
    assert all(r['cutout_status'] == 'PLACEMENT REVIEW' for r in rows)
    assert extract.call_count == 1


def test_missing_part_drawing_remains_review_and_unknown_part_is_rejected(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    path = panel_file(tmp_path)
    number = next(i['bom']['part_number'] for i in project['items'] if 'CONTROL SWITCH' in i['bom']['description'])
    report = cross_reference_components(project, path, {number: tmp_path / 'missing.dxf'})
    assert any(r['error'] and r['dimension_status'] == 'REVIEW' for r in report['rows'])
    with pytest.raises(ValueError, match='absent'):
        cross_reference_components(project, path, {'UNKNOWN': path})


def test_whole_tags_no_substring_matches():
    cad = {'layouts': [{'texts': [{'text': '01D10', 'source': {'handle': '1'}}], 'block_references': []}]}
    assert tag_evidence(cad, ['01D1']) == {'01D1': []}


def test_camera_drawing_evidence_reaches_component_cross_reference(camera_project, tmp_path):
    from comparison.drawing_part_links import trace_drawing_parts

    tree = camera_project['outline_organization']['tree']
    node = next(n for n in tree['nodes'] if n['tag'] == 'NP10')
    node['drawing_search'] = trace_drawing_parts(camera_project, 'NP10', cache_dir=tmp_path)
    before = deepcopy(camera_project)
    report = cross_reference_components(camera_project, panel_file(tmp_path))
    row = next(r for r in report['rows'] if r['bom']['item'] == '381')
    assert [link['np_tag'] for link in row['outline_links']] == ['NP10']
    assert any(entry['page'] == 2 for entry in row['outline_links'][0]['drawing_evidence'])
    assert row['cutout_status'] == 'PLACEMENT REVIEW'
    assert not node['part_link_confirmed'] and not node['layout_verified']
    assert camera_project == before


def test_changed_outline_is_rejected(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    from pathlib import Path

    Path(tree['outline']['path']).write_bytes(b'changed')
    with pytest.raises(ValueError, match='changed'):
        cross_reference_components(project, panel_file(tmp_path))


def test_reviewed_cutout_cannot_pass_using_another_matching_detail(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    confirm_switch_link(project, 'NP5', '01D1', 'Checked outline')
    item = next(i for i in project['items'] if '01D1' in location_tags(i['bom'].get('location', '')) and 'CONTROL SWITCH' in i['bom']['description'])
    node = next(n for n in project['outline_organization']['tree']['nodes'] if n['tag'] == 'NP5')
    candidate = deepcopy(node['candidates'][0])
    candidate.update(bom=item['bom'], result_index=1000)
    node.update(part_link_confirmed=True, detail='DETAIL B', selected_result_index=1000,
                candidates=[candidate])
    value = {'category': 'linear', 'value': 1, 'unit': 'inch', 'verified': True, 'source': {'handle': 'D1'}}
    detail = {'measurements': [value], 'thread_callouts': [], 'unresolved_dimensions': [], 'invalid_measurements': [], 'unverified_measurements': [], 'hole_callouts': []}
    other = deepcopy(detail)
    other['measurements'][0]['value'] = 2
    panel = {'details': {'DETAIL A': detail, 'DETAIL B': other}}
    part = {'purpose': 'part_measurements', 'part_number': item['bom']['part_number'], 'measurements': [value], 'thread_callouts': [], 'unresolved_dimensions': []}
    path = panel_file(tmp_path)
    with patch('comparison.component_cross_reference.extract_detail_measurements', return_value=panel), patch('comparison.component_cross_reference.extract_part', return_value=part):
        report = cross_reference_components(project, path, {part['part_number']: path})
    row = next(r for r in report['rows'] if r['bom'] == item['bom'] and r['device_tag'] == '01D1')
    assert row['cutout_status'] == 'REVIEWED DETAIL'
    assert row['dimension_status'] == 'FAIL'
    assert set(row['comparison']['results']) == {'DETAIL B'}


def test_table_filter_and_full_evidence_export(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    path = panel_file(tmp_path)
    root = tk.Tk()
    root.withdraw()
    window = ComponentCrossReferenceWindow(root, project, str(path))
    try:
        window.report = cross_reference_components(project, path)
        window._populate()
        assert len(window.table.get_children()) == len(window.report['rows'])
        window.search.set('01D1')
        assert window.table.get_children()
        assert all(window.table.item(row, 'values')[2] == '01D1' for row in window.table.get_children())
        export = tmp_path / 'report.json'
        with patch('component_cross_reference_ui.filedialog.asksaveasfilename', return_value=str(export)):
            window._export()
        saved = json.loads(export.read_text(encoding='utf-8-sig'))
        assert len(saved['rows']) == len(window.report['rows'])
        assert saved['rows'][0]['bom']
        assert saved['unresolved_outline_components']
    finally:
        window.destroy()
        root.destroy()


def test_unlabeled_rows_are_omitted_without_changing_bom(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    extra = deepcopy(project['items'][0])
    extra['id'] = 'hardware-without-location'
    extra['bom'].update(item='999', part_number='HARDWARE-1', description='MOUNTING BRACKET', location='')
    extra['required'] = False
    project['items'].append(extra)
    before = deepcopy(project)
    report = cross_reference_components(project, panel_file(tmp_path))
    assert not any(row['bom']['part_number'] == 'HARDWARE-1' for row in report['rows'])
    assert all(row['device_tag'] for row in report['rows'])
    assert project == before

    extra['bom']['location'] = 'HW1'
    report = cross_reference_components(project, panel_file(tmp_path))
    row = next(r for r in report['rows'] if r['bom']['part_number'] == 'HARDWARE-1')
    assert row['device_tag'] == 'HW1'
    assert row['scope_status'] == 'EXCLUDED FROM AUTOMATIC COMPARISON'


def test_reviewed_non_switch_group_is_used_for_identity(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    extra = deepcopy(project['items'][0])
    extra['id'] = 'bracket'
    extra['bom'].update(item='999', part_number='BRACKET-1', description='MOUNTING BRACKET', location='BR1')
    project['items'].append(extra)
    index = len(project['items']) - 1
    set_outline_group(project, index, 'NP5', 'Checked bracket mounting location')
    report = cross_reference_components(project, panel_file(tmp_path))
    row = next(r for r in report['rows'] if r['bom_index'] == index)
    assert row['identity_status'] == 'LINKED'
    assert row['outline_links'][0]['np_tag'] == 'NP5'
    assert row['cutout_status'] == 'PLACEMENT REVIEW'


def test_non_switch_individual_dxf_is_accepted(pompano, tmp_path):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    extra = deepcopy(project['items'][0])
    extra['bom'].update(item='999', part_number='BRACKET-1', description='MOUNTING BRACKET', location='BR1')
    project['items'].append(extra)
    path = panel_file(tmp_path)
    report = cross_reference_components(project, path, {'BRACKET-1': path})
    row = next(r for r in report['rows'] if r['bom']['part_number'] == 'BRACKET-1')
    assert row['part_dxf']['sha256']
    assert row['dimension_status'] == 'REVIEW'  # This test DXF has no dimensioned details.
    assert row['error'] is None
