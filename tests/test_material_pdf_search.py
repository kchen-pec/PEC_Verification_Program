"""Drawing BOM references supplement supplier searches without approving placement."""

from copy import deepcopy
import json
from pathlib import Path
import threading
import tkinter as tk
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import pytest

from comparison.bom_pdf_inventory import build_bom_inventory, validate_inventory
from comparison.bom_outline import attach_outline_tree
from comparison.bom_workflow import connect_tree
from comparison.material_bom import compare_rows
from comparison.online_pdf import equipment_search_rows
from comparison.part_discovery import build_part_tree
from comparison.parts_view import bom_match_indexes
from input.bom_lookup import read_bom_rows
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from project_samples import write_bom
from test_bom_outline import make_tab
from test_bom_pdf_inventory import make_pdf
from test_bom_workflow import connected_project, workflow


@pytest.fixture
def source_tables(tmp_path):
    bom = tmp_path / 'Electrical BOM.pdf'
    write_bom(bom, [{'item': '381', 'quantity': '1', 'description': 'MONITOR, 10 INCH',
                    'part_number': 'X-001-097', 'location': 'SC',
                    'manufacturer_info': 'BEETRONICS - 10VG7M'}])
    drawing = tmp_path / 'Drawing.pdf'
    make_pdf(drawing, ['Page 1', 'Page 2', 'Material table'])
    materials = [
        {'device': 'SC', 'description': 'SCREEN CAMERAS, MONITOR 10"',
         'manufacturer_info': 'BEETRONICS - 10VG7M', 'confidence': .99,
         'source': {'page': 3, 'bbox': {}}},
        {'device': 'CAM1', 'description': 'CAMERA',
         'manufacturer_info': 'AXIS - P3265-LVE', 'confidence': .99,
         'source': {'page': 3, 'bbox': {}}}]
    rows = read_bom_rows(bom)
    report = {'schema_version': 1,
              'material_list': {'path': str(drawing), 'sha256': file_digest(drawing), 'pages': [3], 'rows': materials},
              'actual_bom': {'path': str(bom), 'sha256': file_digest(bom), 'rows': rows},
              'results': compare_rows(materials, rows)}
    report['counts'] = {s: sum(r['status'] == s for r in report['results']) for s in ('MATCH', 'DIFFERENCE', 'NOT FOUND', 'REVIEW')}
    library = tmp_path / 'Library'
    library.mkdir()
    for name, text in [('BEETRONICS 10VG7M mounting.pdf', 'BEETRONICS 10VG7M\nALL DIMENSIONS IN MM\n12.5 DIA.'),
                       ('AXIS P3265-LVE datasheet.pdf', 'AXIS P3265-LVE\nCamera reference')]:
        make_pdf(library / name, [text])
    return bom, drawing, library, report


def test_table_references_find_pdfs_without_creating_or_confirming_bom_rows(source_tables, tmp_path):
    bom, drawing, library, report = source_tables
    original = deepcopy(report)
    project = build_bom_inventory(bom, [library], material_report=report, pdf_discovery_only=True,
                                  cache_path=tmp_path / 'search.sqlite')
    assert report == original and len(project['items']) == 1
    assert [r['material']['device'] for r in project['material_report']['results']] == ['SC', 'CAM1']
    sc, camera = project['material_report']['results']
    assert sc['status'] == 'MATCH' and camera['bom'] is None
    assert sc['pdf_candidates'][0]['material_source']['page'] == 3
    assert project['items'][0]['candidates'][0]['material_source']['path'] == str(drawing)
    assert camera['pdf_candidates'][0]['path'].endswith('AXIS P3265-LVE datasheet.pdf')
    assert not project['items'][0]['confirmed_pdf']
    assert validate_inventory(json.loads(json.dumps(project)))
    tree = build_part_tree(dict(project['material_report']['material_list'], page=3,
        plates=[{'tag': 'NP10', 'text': 'CAMERA', 'source': {'page': 3, 'bbox': {}}}]), project['material_report'])
    project = attach_outline_tree(project, tree)
    connect_tree(project, project['outline_organization']['tree'])
    unlinked = next(n['candidates'][0] for n in project['outline_organization']['tree']['nodes']
                    if n['kind'] == 'device_part' and n['candidates'][0]['bom'] is None)
    unlinked['pdf_candidates'][0].update(manual=True, reason='Checked supplier reference')
    connect_tree(project, project['outline_organization']['tree'])
    assert unlinked['pdf_candidates'][0]['manual'] and unlinked['pdf_candidates'][0]['reason'] == 'Checked supplier reference'
    node = next(n for n in tree['nodes'] if n['kind'] == 'nameplate')
    assert len(node['candidates']) == 2 and not node['part_link_confirmed'] and not node['layout_verified']
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        tab.pdf_discovery_only = True
        tab._populate()
        refs = [row for row, context in tab.group_locations.items() if context['kind'] == 'material_pdf']
        assert refs
        tab.tree.selection_set(refs[0])
        with patch('bom_pdf_ui.open_pdf') as opened:
            assert tab._open()
        assert opened.call_args.args[0].endswith('AXIS P3265-LVE datasheet.pdf')
    finally:
        root.destroy()


def test_missing_table_source_or_wrong_bom_is_not_silently_used(source_tables, tmp_path):
    bom, drawing, library, report = source_tables
    report['actual_bom']['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='different BOM'):
        build_bom_inventory(bom, [library], material_report=report, automatic_text=False)
    report['actual_bom']['sha256'] = file_digest(bom)
    drawing.write_bytes(drawing.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='material list changed'):
        build_bom_inventory(bom, [library], material_report=report, automatic_text=False)


def test_table_model_conflict_never_replaces_the_canonical_bom_model(source_tables, tmp_path):
    bom, drawing, library, report = source_tables
    report['results'][0]['status'] = 'DIFFERENCE'
    report['results'][0]['material']['manufacturer_info'] = 'AXIS - P3265-LVE'
    report['counts'] = {s: sum(r['status'] == s for r in report['results']) for s in report['counts']}
    project = build_bom_inventory(bom, [library], material_report=report, automatic_text=False)
    assert project['items'][0]['bom']['manufacturer_info'] == 'BEETRONICS - 10VG7M'
    assert all('AXIS' not in Path(c['path']).name for c in project['items'][0]['candidates'])
    assert project['material_report']['results'][0]['pdf_candidates']


def test_source_change_during_pdf_search_discards_results(source_tables, tmp_path):
    bom, drawing, library, report = source_tables
    changed = False
    def progress(message):
        nonlocal changed
        if not changed and message.startswith('Searching PDF contents'):
            drawing.write_bytes(drawing.read_bytes() + b'changed')
            changed = True
    with pytest.raises(ValueError, match='material list changed during'):
        build_bom_inventory(bom, [library], material_report=report, search_text=True,
                            progress=progress, cache_path=tmp_path / 'search.sqlite')


@pytest.mark.parametrize('bad', [None, [{'path': 10, 'reason': 'invalid'}], [{}]])
def test_bad_saved_drawing_references_are_rejected(source_tables, bad):
    bom, _, library, report = source_tables
    report['results'][0]['pdf_candidates'] = bad
    with pytest.raises(ValueError, match='drawing material PDF references'):
        build_bom_inventory(bom, [library], material_report=report, automatic_text=False)


def test_camera_search_uses_screen_camera_reference_and_keeps_other_models_ambiguous(source_tables):
    _, _, _, report = source_tables
    project = {'items': [{'bom': report['actual_bom']['rows'][0]}], 'material_report': report}
    matches = equipment_search_rows(project, 'CAMERA')
    assert len(matches) == 1 and matches[0]['manufacturer_info'] == 'AXIS - P3265-LVE'  # Exact camera description ranks first.
    report['results'].pop()
    matches = equipment_search_rows(project, 'CAMERA')
    assert len(matches) == 1 and matches[0]['manufacturer_info'] == 'BEETRONICS - 10VG7M'
    assert bom_match_indexes(project, 'CAMERA') == [0]
    assert equipment_search_rows(project, 'CAMERA SELECTOR') == []
    assert equipment_search_rows(project, 'CAMERA ON/OFF') == []


def test_find_passes_current_table_and_discards_search_after_page_change(workflow):
    root, frame = workflow
    tab = frame.pdfs
    with patch.object(tab, '_start') as start:
        tab._find()
    assert start.call_args.args[1]['material_report'] == frame.material.report
    old = tab.project
    tab.running = True
    tab._job_kind = 'search'
    tab.events.put(('done', 'search', deepcopy(old)))
    frame.material.pages.set('2')
    with patch('bom_pdf_ui.messagebox.showerror'):
        tab._poll()
    assert tab.project is old
    assert 'inputs changed' in tab.status.get().lower()
