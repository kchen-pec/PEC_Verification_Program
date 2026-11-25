"""Evidence previews load only visible tabs and reuse source-validated results."""

import time
import tkinter as tk
from unittest.mock import patch

import pymupdf

from drawing_evidence_ui import DrawingEvidencePane, render_evidence
from input.pdf_dimensions import file_digest
from comparison.outline_locations import find_outline_locations


def wait_for(root, condition):
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        root.update()
        time.sleep(.01)
    assert condition()


def source_entry(tmp_path):
    path = tmp_path / 'outline.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((100, 150), 'SC')
        doc.save(path)
    return {'path': str(path), 'sha256': file_digest(path), 'page': 1,
            'bbox': [95, 130, 145, 155], 'label': 'SC', 'coordinate_space': 'display'}


def test_hidden_preview_is_deferred_and_repeated_image_is_reused(tmp_path):
    entry = source_entry(tmp_path)
    root = tk.Tk()
    root.withdraw()
    try:
        pane = DrawingEvidencePane(root)
        root.update()
        evidence = {'Outline': {'entries': [entry], 'message': ''},
                    'Material list': {'entries': [dict(entry, label='material row')], 'message': ''}}
        outline, material = pane.panes['Outline'], pane.panes['Material list']
        with patch('drawing_evidence_ui.render_evidence', wraps=render_evidence) as render:
            pane.show_evidence(evidence)
            wait_for(root, lambda: outline['preview'].source_image is not None)
            assert render.call_count == 1
            assert material['preview'].source_image is None
            pane._request('Outline')
            wait_for(root, lambda: outline['preview'].source_image is not None)
            assert render.call_count == 1
            pane.notebook.select(1)
            wait_for(root, lambda: material['preview'].source_image is not None)
            assert render.call_count == 2
            pane.notebook.select(0)
            wait_for(root, lambda: outline['preview'].source_image is not None)
            assert render.call_count == 2
            with open(entry['path'], 'ab') as stream:
                stream.write(b'\n')
            pane._request('Outline')
            wait_for(root, lambda: 'changed' in outline['status'].get())
            assert outline['preview'].source_image is None
    finally:
        root.destroy()


def test_unresolved_lookup_is_cached_but_cancelled_lookup_is_not(tmp_path):
    entry = source_entry(tmp_path)
    entry.update(search_tags=['MISSING'])
    root = tk.Tk()
    root.withdraw()
    try:
        pane = DrawingEvidencePane(root)
        root.update()
        evidence = {'Outline': {'entries': [entry], 'message': ''}}
        with patch('comparison.outline_locations.find_outline_locations', return_value=[]) as lookup:
            for _ in range(2):
                pane.show_evidence(evidence)
                wait_for(root, lambda: 'No reliable' in pane.panes['Outline']['status'].get())
            assert lookup.call_count == 1
        def cancel_search(*args, **kwargs):
            pane.generation['version'] += 1
            return []
        other = {'Outline': {'entries': [dict(entry, search_tags=['OTHER'])], 'message': ''}}
        with patch('comparison.outline_locations.find_outline_locations', side_effect=cancel_search) as cancelled:
            pane.show_evidence(other)
            wait_for(root, lambda: cancelled.called)
        with patch('comparison.outline_locations.find_outline_locations', return_value=[]) as retry:
            pane.show_evidence(other)
            wait_for(root, lambda: 'No reliable' in pane.panes['Outline']['status'].get())
            assert retry.called
    finally:
        root.destroy()


def test_table_detection_is_reused_and_invalidates_after_source_change(tmp_path, monkeypatch):
    entry = source_entry(tmp_path)
    entry['search_tags'] = ['SC']
    original = pymupdf.Page.find_tables
    calls = []
    def counted(page, *args, **kwargs):
        calls.append(page.number)
        return original(page, *args, **kwargs)
    monkeypatch.setattr(pymupdf.Page, 'find_tables', counted)
    assert find_outline_locations(entry)
    assert find_outline_locations(entry)
    assert len(calls) == 1
    with open(entry['path'], 'ab') as stream:
        stream.write(b'\n')
    entry['sha256'] = file_digest(entry['path'])
    assert find_outline_locations(entry)
    assert len(calls) == 2
