"""Keep display/search work bounded without weakening source checks."""

from collections import Counter
from copy import deepcopy
import gc
import threading
import tkinter as tk
from unittest.mock import patch

import pymupdf
import pytest

from comparison import drawing_part_links
from comparison.drawing_part_links import trace_drawing_parts
from comparison.pdf_choices import pdf_display_name
from comparison.pdf_shortlist import shortlist_input_key, shortlist_reason
from bom_match_ui import BomMatchPicker
from input.part_pdf_index import PartPdfIndex
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from test_drawing_part_links import camera_project
from test_bom_live_results import live_project
from test_bom_pdf_inventory import project_files
from test_pdf_check_performance import make_tab


@pytest.fixture(autouse=True)
def release_ui_cycles():
    yield
    gc.collect()


def test_keyword_pages_are_searched_once_for_many_bom_rows(camera_project):
    project = deepcopy(camera_project)
    project['items'] *= 100
    pages = {
        1: [
            {
                'text': 'CAMERA SC',
                'bbox': {'x0': 20, 'y0': 20, 'x1': 100, 'y1': 40},
            }
        ],
        2: [
            {
                'text': 'Unrelated drawing',
                'bbox': {'x0': 20, 'y0': 20, 'x1': 100, 'y1': 40},
            }
        ],
    }
    with patch.object(
        drawing_part_links,
        '_keyword_hits',
        wraps=drawing_part_links._keyword_hits,
    ) as search:
        result = drawing_part_links._matches(
            project,
            pages,
            'CAMERA',
            project['outline_organization']['tree']['outline'],
        )
    assert len(result) == 100 and search.call_count == len(pages)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        drawing_part_links._matches(project, pages, 'CAMERA', {}, cancel=cancel)


def make_index(project, tmp_path, count=100):
    path = project['items'][0]['candidates'][0]['path']
    items = [
        dict(
            bom=dict(project['items'][0]['bom'], location=f'SC{n}'),
            candidates=[dict(path=path, score=100, reason='Exact model')],
        )
        for n in range(count)
    ]
    coverage = [{'path': str(tmp_path), 'status': 'searched', 'indexed_at': 1}]
    return (
        PartPdfIndex(
            tmp_path / 'index', [tmp_path], [path], coverage, items, 'off', True
        ),
        items,
    )


def test_shared_uninspected_pdf_is_hashed_twice_per_save(
    camera_project, tmp_path
):
    index, items = make_index(camera_project, tmp_path)
    with patch('input.part_pdf_index.file_digest', wraps=file_digest) as hashes:
        index.save(items, camera_project['bom'])
    assert hashes.call_count == 2 and index.path.is_file()


def test_late_shared_pdf_change_does_not_publish_an_index(
    camera_project, tmp_path
):
    index, items = make_index(camera_project, tmp_path)
    calls = 0

    def changed(path):
        nonlocal calls
        calls += 1
        if calls == 2:
            with open(path, 'ab') as stream:
                stream.write(b'\nchanged')
        return file_digest(path)

    with patch(
        'input.part_pdf_index.file_digest', side_effect=changed
    ), pytest.raises(ValueError, match='changed'):
        index.save(items, camera_project['bom'])
    assert not index.path.exists()


def test_precomputed_names_keep_same_name_revisions_visible():
    candidates = [
        {'path': r'C:\one\Part.pdf', 'pdf_review': {'revision': '1'}},
        {'path': r'C:\two\part.pdf', 'pdf_review': {'revision': '2'}},
    ]

    class NoScan(list):

        def __iter__(self):
            raise AssertionError('Repeated full filename scan')

    for candidate in candidates:
        assert pdf_display_name(
            candidate, NoScan(candidates), name_counts=Counter({'part.pdf': 2})
        ) == pdf_display_name(candidate, candidates)


def test_batch_reason_key_rejects_a_stale_shortlist():
    item = {
        'candidates': [{'path': 'a.pdf'}],
        'pdf_shortlist': {
            'input_key': 'stale',
            'reasons': {'a.pdf': 'Incorrect old reason'},
        },
    }
    key = shortlist_input_key(item['candidates'])
    with patch(
        'comparison.pdf_shortlist.shortlist_input_key',
        side_effect=AssertionError('Repeated fingerprint'),
    ):
        assert 'Incorrect' not in shortlist_reason(item, 'a.pdf', input_key=key)


def test_switch_picker_uses_exact_device_context_without_approving(
    camera_project,
):
    project = camera_project
    project['items'][0]['bom']['location'] = 'CS-QZ6/G'
    project['items'][1]['bom']['location'] = 'CS-QZ6'
    before = deepcopy(project)
    root = tk.Tk()
    root.withdraw()
    try:
        picker = BomMatchPicker(
            root,
            project,
            'GROUND SWITCH 57-042',
            lambda *_: pytest.fail('No automatic linking'),
            tag='CS-QZ6/G',
        )
        assert picker.tree.get_children() == ('0',)
        picker.search.set('DOES NOT EXIST')
        assert not picker.tree.get_children()
        picker.search.set('')
        assert len(picker.tree.get_children()) == len(project['items'])
    finally:
        root.destroy()
    assert project == before


def test_large_pdf_view_fingerprints_each_list_per_batch(live_project):
    project, panel = live_project
    project['items'][0]['candidates'] = [
        dict(path=f'ABB CL-100R-{n}.pdf', score=100, reason='Model')
        for n in range(200)
    ]
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        with patch(
            'comparison.pdf_shortlist.shortlist_input_key',
            wraps=shortlist_input_key,
        ) as keys:
            tab._populate()
        assert keys.call_count < 16
        tab.project['items'][0]['measurement_comparison'] = {'status': 'PASS'}
        with patch(
            'comparison.pdf_shortlist.shortlist_input_key',
            wraps=shortlist_input_key,
        ) as keys:
            tab._refresh_live_checks({0})
        assert keys.call_count < 8
    finally:
        root.destroy()


@pytest.mark.parametrize('tag', ['SCA', 'SC_EXTRA', 'SC-1', 'SC/1'])
def test_device_tag_prefix_does_not_prove_a_diagram_match(
    camera_project, tmp_path, tag
):
    path = tmp_path / 'different-device.pdf'
    document = pymupdf.open()
    document.new_page().insert_text((20, 40), 'NP10 CAMERA')
    page = document.new_page()
    page.insert_text((100, 100), 'CAMERA')
    page.insert_text((100, 125), tag)
    document.save(path)
    document.close()
    camera_project['outline_organization']['tree']['outline'].update(
        path=str(path), sha256=file_digest(path)
    )
    assert not trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )['matches']
