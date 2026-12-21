"""Selected-part highlights locate exact labels and retain multiple occurrences."""

import time
import tkinter as tk

import pymupdf
import pytest
from unittest.mock import patch

from test_bom_workflow import workflow, connected_project

from comparison.outline_locations import find_outline_locations, part_tags
from drawing_evidence_ui import DrawingEvidencePane
from input.pdf_dimensions import file_digest


def drawing(tmp_path, rotation=0):
    path = tmp_path / 'outline.pdf'
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((100, 80), 'BILL OF MATERIAL')
    page.insert_text((100, 150), 'SC')
    page = doc.new_page()
    page.insert_text((100, 80), 'PANEL LAYOUT')
    page.insert_text((100, 150), 'SC')
    page.insert_text((300, 150), '-SC')
    page.insert_text((100, 200), 'SC10')
    page.set_rotation(rotation)
    doc.save(path)
    doc.close()
    return {'path': str(path), 'sha256': file_digest(path), 'page': 1,
            'search_tags': ['SC'], 'label': 'Locating SC'}


@pytest.mark.parametrize('rotation', [0, 90, 270])
def test_exact_native_tags_skip_material_table_and_keep_display_coordinates(tmp_path, rotation):
    entry = drawing(tmp_path, rotation)
    matches = find_outline_locations(entry)
    assert len(matches) == 2
    assert all(m['page'] == 2 and m['coordinate_space'] == 'display' for m in matches)
    with pymupdf.open(entry['path']) as doc:
        expected = doc[1].search_for('SC')[0] * doc[1].rotation_matrix
    assert matches[0]['bbox'] == pytest.approx(list(expected))


def test_ocr_boxes_scale_and_cache_and_never_match_longer_tag(tmp_path):
    entry = drawing(tmp_path)
    entry['search_tags'] = ['PB_1']
    calls = []
    def recognize(image):
        calls.append(image.shape)
        return [{'text': text, 'confidence': confidence,
                 'bbox': {'x0': 150, 'y0': y, 'x1': 210, 'y1': y + 30}}
                for text, y, confidence in [('PB_10', 120, .99), ('PB_1', 150, .99), ('PB_1', 180, .5)]]
    matches = find_outline_locations(entry, recognize=recognize, cache_dir=tmp_path / 'cache')
    assert len(matches) == 1
    assert matches[0]['bbox'] == [100, 100, 140, 120]
    assert matches[0]['coordinate_space'] == 'display'
    assert find_outline_locations(entry, recognize=recognize, cache_dir=tmp_path / 'cache') == matches
    assert len(calls) == 1
    assert find_outline_locations(entry, cancelled=lambda: True) == []
    assert part_tags('PB_1, QZ1/CAM, A1') == ['A1', 'PB_1', 'QZ1/CAM']


def test_changed_source_rejects_old_coordinates(tmp_path):
    entry = drawing(tmp_path)
    with open(entry['path'], 'ab') as stream:
        stream.write(b'\n')
    with pytest.raises(ValueError, match='changed'):
        find_outline_locations(entry)


def test_reference_table_is_labeled_and_ranked_after_drawing_tags(tmp_path):
    entry = drawing(tmp_path)
    with pymupdf.open(entry['path']) as doc:
        page = doc.new_page()
        page.insert_text((50, 50), 'PANEL LAYOUT')
        for x in (100, 200, 300):
            page.draw_line((x, 100), (x, 250))
        for y in (100, 150, 200, 250):
            page.draw_line((100, y), (300, y))
        page.insert_text((110, 130), 'SC')
        path = tmp_path / 'with-reference.pdf'
        doc.save(path)
    entry.update(path=str(path), sha256=file_digest(path))
    matches = find_outline_locations(entry)
    assert matches[0]['location_kind'] == 'printed_tag'
    assert matches[-1]['location_kind'] == 'reference_table'
    assert 'physical component location unresolved' in matches[-1]['label']


def test_real_preview_resolves_selected_part_without_outline_tree(tmp_path):
    entry = drawing(tmp_path)
    root = tk.Tk()
    root.withdraw()
    try:
        pane = DrawingEvidencePane(root)
        pane.show_evidence({'Outline': {'entries': [entry], 'message': ''}})
        outline = pane.panes['Outline']
        deadline = time.monotonic() + 5
        while outline['preview'].source_image is None and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        assert outline['preview'].source_image is not None
        assert len(outline['entries']) == 2
        assert 'printed tag' in outline['status'].get()
        assert 'Page 2' in outline['status'].get()
    finally:
        root.destroy()


def test_each_bom_part_has_its_own_highlight_request_without_nameplate_tree(workflow):
    _, frame = workflow
    tab = frame.pdfs
    tab.project.pop('outline_organization', None)
    tab._populate()
    for index, item in enumerate(tab.project['items']):
        row = next(row for row, location in tab.locations.items() if location[0] == index)
        with patch.object(tab.evidence, 'show_evidence') as show:
            tab._show_outline_evidence(row)
        evidence = show.call_args.args[0]
        entry = evidence['Outline']['entries'][0]
        material = next(r['material'] for r in tab.project['material_report']['results']
                        if r.get('bom') == item['bom'])
        assert entry['search_tags'] == part_tags(material['device'])
        assert evidence['Material list']['entries']


def test_ocr_items_without_box_or_score_are_skipped_not_fatal(tmp_path):
    entry = drawing(tmp_path)
    entry['search_tags'] = ['PB_1']
    def recognize(image):
        return [{'text': 'PB_1', 'confidence': .99},
                {'text': 'PB_1', 'confidence': None,
                 'bbox': {'x0': 150, 'y0': 150, 'x1': 210, 'y1': 180}}]
    matches = find_outline_locations(entry, recognize=recognize, cache_dir=tmp_path / 'cache')
    assert [m['bbox'] for m in matches] == [[100, 100, 140, 120]]


def test_unwritable_cache_folder_does_not_discard_the_ocr_result(tmp_path):
    entry = drawing(tmp_path)
    entry['search_tags'] = ['PB_1']
    blocker = tmp_path / 'blocker'
    blocker.write_text('a file, so the cache folder cannot be created')
    def recognize(image):
        return [{'text': 'PB_1', 'confidence': .99,
                 'bbox': {'x0': 150, 'y0': 150, 'x1': 210, 'y1': 180}}]
    matches = find_outline_locations(entry, recognize=recognize, cache_dir=blocker / 'cache')
    assert len(matches) == 1
