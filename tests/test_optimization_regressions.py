"""Measured optimizations retain exact identities, source evidence and geometry."""

from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from unittest.mock import patch

import ezdxf
from ezdxf import bbox
import pytest

from comparison.bom_outline import attach_outline_tree, outline_groups
from comparison.bom_pdf_inventory import validate_inventory
from comparison.project_layout import apply_tag_detail_map, validate_tag_detail_map
from input.bom_lookup import candidate_matches
from input.dxf import _preview_bounds
from input.pdf_catalogue import PdfCatalogue
from input.pdf_dimensions import file_digest
from test_bom_outline import make_tab
from test_bom_pdf_inventory import make_pdf
from test_cs_tree_level import cs_project
from test_bom_workflow import connected_project, workflow


@pytest.mark.parametrize('part,model,description', [
    ('W-100-200', 'ABB - CL-100R', 'PILOT LIGHT'),
    ('73-151-146-001', 'ELECTROSWITCH - 74202D-3G 010B-2X9', 'CONTROL SWITCH'),
    ('X-001-070', 'SEL - 2411A1A3 W/ ENGRAVING', 'ANNUNCIATOR'),
    ('HMI', '', 'HUMAN MACHINE INTERFACE'),
    ('', '', ''),
])
def test_filename_prefilter_returns_identical_candidates_to_full_regex_pass(tmp_path, part, model, description):
    names = [
        'ABB CL-100R dimensions.pdf', 'ABB CL 100R.pdf', 'ABB CL-100R-A.pdf',
        'control_switch_74202D-3G 010B-2X9.pdf', '73-151-146-001.pdf',
        '73 151 146 001-A.pdf', '73-151-146-002.pdf', 'SEL 2411A1A3.pdf',
        'SEL 2411A1A3 with engraving.pdf', 'SEL 2411A1A3A4.pdf',
        'HMI mounting.pdf', 'Unrelated dimensions.pdf',
    ]
    paths = [tmp_path / name for name in names]
    paths += [tmp_path / 'W-100-200' / 'unidentified.pdf',
              tmp_path / '73-151-146-001' / 'catalog.pdf']
    row = {'part_number': part, 'manufacturer_info': model, 'description': description}
    fast, full = PdfCatalogue(paths), PdfCatalogue(paths)
    with patch.object(full, 'matching_records', return_value=full.records):
        assert candidate_matches(row, fast, include_excluded=True) == candidate_matches(row, full, include_excluded=True)


@pytest.mark.parametrize('start,end,thickness', [
    ((1, 2), (8, -5), 0), ((8, -5, 12), (1, 2, -4), 0),
    ((0, 0), (0, 0), 0), ((1, 2), (8, -5), 2),
])
def test_line_bounds_match_ezdxf_including_thick_lines(start, end, thickness):
    doc = ezdxf.new()
    line = doc.modelspace().add_line(start, end, dxfattribs={'thickness': thickness})
    expected = bbox.extents([line])
    result = _preview_bounds(line)
    assert result == {'x0': expected.extmin.x, 'y0': expected.extmin.y,
                      'x1': expected.extmax.x, 'y1': expected.extmax.y}
    with patch('ezdxf.bbox.extents', wraps=bbox.extents) as calculate:
        _preview_bounds(line)
        assert calculate.call_count == bool(thickness)


def test_following_material_selection_clears_issue_filter(workflow):
    root, frame = workflow
    frame.navigate(frame.material)
    root.update()
    frame.pdfs.issue_filter.set('Failed measurements')
    assert not frame.pdfs.locations
    original = deepcopy(frame.pdfs.project)
    frame.set_selection(item=0, material=0)
    frame.navigate(frame.parts)
    root.update()
    assert frame.pdfs.issue_filter.get() == 'All'
    selected = frame.pdfs.tree.selection()
    assert selected and frame.pdfs.locations[selected[0]][0] == 0
    for key in ('items', 'bom', 'outline_organization'):
        assert frame.pdfs.project[key] == original[key]


def test_navigation_with_default_filters_populates_parts_once(workflow):
    root, frame = workflow
    frame.navigate(frame.material)
    root.update()
    frame.set_selection(item=0, material=0)
    with patch.object(frame.pdfs, '_populate', wraps=frame.pdfs._populate) as populate:
        frame.navigate(frame.pdfs)
        assert populate.call_count == 1


@pytest.fixture
def mapped(tmp_path):
    project, tree, _ = cs_project(tmp_path, 'CS-QZ1', False)
    project = attach_outline_tree(project, tree)
    source = tmp_path / 'enclosure.pdf'
    make_pdf(source, ['DETAIL X\nDETAIL V\nDETAIL AA\nDETAIL A', 'DETAIL X'])
    data = {'kind': 'tag_detail_map', 'schema_version': 1, 'project': 'Other project',
            'source_pdf': {'path': str(source), 'sha256': file_digest(source)},
            'entries': [{'tag': 'CS-QZ1', 'description': 'DISCONNECT SWITCH', 'detail': 'DETAIL X'},
                        {'tag': 'NP2', 'description': 'I/O PROCESSOR', 'detail': 'DETAIL V'},
                        {'tag': 'S-QZ1/G', 'description': 'GROUND SWITCH', 'detail': None},
                        {'tag': 'GFR', 'description': '', 'detail': 'DETAIL AA'},
                        {'tag': '43BA', 'description': 'CUT IN CUT OUT', 'detail': 'DETAIL A'}]}
    path = tmp_path / 'map.json'
    path.write_text(json.dumps(data))
    return project, path, data


def test_mapping_import_and_reimport_keep_sources_and_original_bom(mapped):
    project, path, _ = mapped
    original = deepcopy(project)
    result = apply_tag_detail_map(project, path)
    assert project == original and result['items'] == original['items']
    nodes = {n['tag']: n for n in result['outline_organization']['tree']['nodes']}
    assert nodes['CS-QZ1']['detail'] == 'DETAIL X'
    assert nodes['CS-QZ1']['tag_detail_source']['detail_pages'] == [1, 2]
    assert len(nodes['CS-QZ1']['tag_detail_source']['detail_entries']) == 2
    assert len(nodes['43BA']['tag_detail_source']['detail_entries']) == 1
    assert nodes['S-QZ1/G']['detail'] is None and not nodes['S-QZ1/G']['candidates']
    assert not nodes['CS-QZ1']['layout_verified'] and not nodes['CS-QZ1']['part_link_confirmed']
    assert apply_tag_detail_map(result, path) == result
    assert validate_inventory(json.loads(json.dumps(result))) == result
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, result, result['outline_organization']['tree'])
        assert 'DETAIL X' in tab.tree.item('outline:CS-QZ1', 'text')
        assert len(tab.tree.get_children('outline:CS-QZ1')) == 2
        tab.tree.selection_set('outline:CS-QZ1')
        tab._selected(None)
        assert len(tab.evidence.panes['Outline']['entries']) == 2
    finally:
        root.destroy()


def test_westport_mapping_preserves_exact_user_tags_and_unspecified_details():
    data = validate_tag_detail_map(json.loads(Path('examples/westport_tag_details.json').read_text()))
    entries = {row['tag']: row for row in data['entries']}
    assert len(entries) == 35 and sum(row['detail'] is not None for row in entries.values()) == 22
    assert entries['CS-QA1']['detail'] == 'DETAIL X'
    assert entries['NP10']['detail'] == 'DETAIL AJ'
    assert entries['NP15']['detail'] == entries['NP16']['detail'] == entries['NP17']['detail'] == 'DETAIL AH'
    assert entries['S-QZ1/G']['detail'] is None and 'CS-QZ1/G' not in entries
    assert entries['GFR']['description'] == ''


@pytest.mark.parametrize('fault', ['revision', 'missing_detail', 'duplicate', 'invalid_detail'])
def test_invalid_mapping_leaves_project_unchanged(mapped, fault):
    project, path, data = mapped
    original = deepcopy(project)
    if fault == 'revision':
        data['source_pdf']['sha256'] = '0' * 64
    elif fault == 'missing_detail':
        data['entries'][0]['detail'] = 'DETAIL ZZ'
    elif fault == 'duplicate':
        data['entries'].append(deepcopy(data['entries'][0]))
    else:
        data['entries'][0]['detail'] = 'execute a command'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        apply_tag_detail_map(project, path)
    assert project == original
