"""Repeat searches use JSON references without rescanning the supplier library."""

from copy import deepcopy
import json
import os
from pathlib import Path
import threading
import tkinter as tk
from unittest.mock import patch

import pymupdf
import pytest

from comparison.bom_check_cache import cache_key
from comparison.bom_pdf_inventory import build_bom_inventory, add_pdf_candidate
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from test_bom_pdf_inventory import project_files, make_pdf
from test_bom_workflow import workflow, connected_project
from test_material_pdf_search import source_tables


def options(tmp_path, **changes):
    return dict(
        folder_index_directory=tmp_path / 'index',
        cache_path=tmp_path / 'text.sqlite',
        pdf_discovery_only=True,
        search_text=True,
        **changes
    )


def index_file(project):
    return Path(project['part_pdf_index']['path'])


def test_repeat_uses_json_without_walk_catalogue_filename_or_text_search(
    project_files, tmp_path
):
    bom, root, catalog, _ = project_files
    first = build_bom_inventory(bom, [root], **options(tmp_path))
    saved = json.loads(index_file(first).read_text())
    assert first['part_pdf_index']['hits'] == 0
    assert len(saved['parts']) == 2
    for entry in saved['parts'].values():
        assert (
            entry['part_number']
            and entry['part_name']
            and entry['manufacturer_info']
            and entry['remarks']
        )
        assert entry['bom_source']['path'] == str(bom)
        assert entry['pdfs'][0]['file_path'] == str(catalog)
        assert entry['pdfs'][0]['name'] == catalog.name
        assert not {'confirmed_pdf', 'manual', 'dimensional_pdf'} & entry.keys()
        assert not {'manual', 'dimensional_pdf'} & entry['pdfs'][0].keys()
    with patch(
        'input.bom_lookup.os.walk', side_effect=AssertionError('NAS walk')
    ), patch(
        'comparison.bom_pdf_inventory.PdfCatalogue',
        side_effect=AssertionError('Catalogue rebuilt'),
    ), patch(
        'comparison.bom_pdf_inventory.candidate_matches',
        side_effect=AssertionError('Filename scan'),
    ), patch(
        'comparison.bom_pdf_inventory.relevant_text_paths',
        side_effect=AssertionError('Supplier scan'),
    ), patch(
        'comparison.bom_pdf_inventory.search_pdf_text',
        side_effect=AssertionError('PDF text scan'),
    ), patch(
        'pymupdf.open', wraps=pymupdf.open
    ) as opened, patch(
        'input.pdf_search.file_digest', wraps=file_digest
    ) as screened:
        second = build_bom_inventory(bom, [root], **options(tmp_path))
    assert (
        opened.call_count == 1
    )  # Only the BOM; matched PDF hashes are still checked.
    assert (
        screened.call_count == 1
    )  # Reuse the initial hash; still check the final contents.
    assert second['items'] == first['items']
    assert (
        second['part_pdf_index']['hits']
        == second['part_pdf_index']['lookups']
        == 2
    )
    assert all(not item['confirmed_pdf'] for item in second['items'])


def test_changed_source_with_identical_size_and_timestamp_is_searched_again(
    project_files, tmp_path
):
    bom, root, catalog, _ = project_files
    with pymupdf.open(catalog) as document:
        original = document.tobytes(expand=255)
    catalog.write_bytes(original)
    first = build_bom_inventory(bom, [root], **options(tmp_path))
    original = catalog.read_bytes()
    position = original.lower().index(
        b'434c2d31303052'
    )  # Native text CL-100R -> CL-100X.
    changed = (
        original[:position] + b'434c2d31303058' + original[position + 14 :]
    )
    before = catalog.stat()
    catalog.write_bytes(changed)
    os.utime(catalog, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert catalog.stat().st_size == before.st_size
    second = build_bom_inventory(bom, [root], **options(tmp_path))
    assert second['part_pdf_index']['hits'] == 0
    assert not second['items'][0]['candidates']
    assert (
        second['items'][1]['candidates'][0]['dimension_sha256']
        != first['items'][1]['candidates'][0]['dimension_sha256']
    )


def test_refresh_finds_new_references_and_rechecks_previous_misses(
    project_files, tmp_path
):
    bom, root, _, _ = project_files
    build_bom_inventory(bom, [root], **options(tmp_path))
    added = root / 'ABB CL-100R datasheet.pdf'
    make_pdf(added, ['ABB CL-100R new reference'])
    warm = build_bom_inventory(bom, [root], **options(tmp_path))
    assert all(c['path'] != str(added) for c in warm['items'][0]['candidates'])
    refreshed = build_bom_inventory(
        bom, [root], refresh_folders=True, **options(tmp_path)
    )
    assert refreshed['part_pdf_index']['hits'] == 0
    assert str(added) in {
        c['path'] for c in refreshed['items'][0]['candidates']
    }


@pytest.mark.parametrize(
    'fault', ['broken', 'checksum', 'outside', 'malformed', 'rules']
)
def test_invalid_index_falls_back_to_live_search(
    project_files, tmp_path, fault
):
    bom, root, _, _ = project_files
    first = build_bom_inventory(bom, [root], **options(tmp_path))
    path = index_file(first)
    data = json.loads(path.read_text())
    if fault == 'checksum':
        data['sha256'] = '0' * 64
    elif fault == 'outside':
        for entry in data['parts'].values():
            entry['pdfs'][0]['file_path'] = str(tmp_path / 'outside.pdf')
    elif fault == 'malformed':
        for entry in data['parts'].values():
            entry['pdfs'][0]['score'] = 'incorrect'
    elif fault == 'rules':
        data['rules'] = 'old-parser'
    if fault in {'outside', 'malformed'}:
        data['sha256'] = cache_key(data['parts'])
    path.write_text('invalid json' if fault == 'broken' else json.dumps(data))
    second = build_bom_inventory(bom, [root], **options(tmp_path))
    assert second['part_pdf_index']['hits'] == 0
    assert second['items'] == first['items']


def test_modes_roots_and_changed_part_metadata_have_separate_lookups(
    project_files, tmp_path
):
    bom, root, _, _ = project_files
    first = build_bom_inventory(bom, [root], **options(tmp_path))
    off = build_bom_inventory(
        bom,
        [root],
        automatic_text=False,
        folder_index_directory=tmp_path / 'index',
        pdf_discovery_only=True,
    )
    assert (
        off['part_pdf_index']['hits'] == 0 and not off['items'][0]['candidates']
    )
    other = tmp_path / 'Other'
    other.mkdir()
    isolated = build_bom_inventory(bom, [other], **options(tmp_path))
    assert (
        isolated['part_pdf_index']['hits'] == 0
        and not isolated['items'][0]['candidates']
    )
    assert len({index_file(p) for p in (first, off, isolated)}) == 3
    from input.bom_lookup import read_bom_rows

    rows = read_bom_rows(bom)
    rows[0]['manufacturer_info'] = 'ABB - CL-100X'
    with patch('comparison.bom_pdf_inventory.read_bom_rows', return_value=rows):
        changed = build_bom_inventory(bom, [root], **options(tmp_path))
    assert (
        changed['part_pdf_index']['hits'] == 0
        and not changed['items'][0]['candidates']
    )


def test_manual_pdf_and_identity_reviews_stay_in_the_project(
    project_files, tmp_path
):
    bom, root, _, _ = project_files
    prior = build_bom_inventory(bom, [root], **options(tmp_path))
    private = tmp_path / 'private custom drawing.pdf'
    make_pdf(private, ['Private manual reference'])
    add_pdf_candidate(prior['items'][0], private)
    prior['items'][0]['classification']['reason'] = 'Manual project-only note'
    original = deepcopy(prior)
    updated = build_bom_inventory(
        bom, [root], previous=prior, **options(tmp_path)
    )
    assert prior == original
    assert any(
        c['path'] == str(private) and c['manual']
        for c in updated['items'][0]['candidates']
    )
    assert (
        updated['items'][0]['classification']['reason']
        == 'Manual project-only note'
    )
    assert 'private custom drawing' not in index_file(updated).read_text()
    independent = build_bom_inventory(bom, [root], **options(tmp_path))
    assert not any(
        c['path'] == str(private) for c in independent['items'][0]['candidates']
    )
    assert (
        independent['items'][0]['classification']['reason']
        != 'Manual project-only note'
    )


def test_cancel_and_partial_search_do_not_publish_lookup_records(
    project_files, tmp_path
):
    bom, root, _, _ = project_files
    cancel = threading.Event()

    def progress(message):
        if message.startswith('Saved part lookup:'):
            cancel.set()

    with pytest.raises(PdfExtractionCancelled):
        build_bom_inventory(
            bom, [root], progress=progress, cancel=cancel, **options(tmp_path)
        )
    assert not list((tmp_path / 'index' / 'parts').glob('*.json'))
    with patch(
        'comparison.bom_pdf_inventory.search_pdf_text',
        return_value=['Offline PDF'],
    ):
        incomplete = build_bom_inventory(bom, [root], **options(tmp_path))
    assert incomplete['search_errors']
    assert not list((tmp_path / 'index' / 'parts').glob('*.json'))


def test_index_write_failure_does_not_break_search(project_files, tmp_path):
    bom, root, _, _ = project_files
    with patch(
        'input.pdf_folder_index.os.replace',
        side_effect=PermissionError('Locked JSON'),
    ):
        project = build_bom_inventory(bom, [root], **options(tmp_path))
    assert project['items'][0]['candidates'] and not project['search_errors']
    assert not index_file(project).exists()


def test_drawing_material_references_reuse_json_with_their_source_evidence(
    source_tables, tmp_path
):
    bom, drawing, root, report = source_tables
    first = build_bom_inventory(
        bom, [root], material_report=report, **options(tmp_path)
    )
    with patch(
        'comparison.bom_pdf_inventory.search_pdf_text',
        side_effect=AssertionError('Unexpected PDF search'),
    ):
        second = build_bom_inventory(
            bom, [root], material_report=report, **options(tmp_path)
        )
    assert second['items'] == first['items']
    assert second['material_report'] == first['material_report']
    assert second['part_pdf_index']['hits'] == 3
    assert second['material_report']['results'][1]['pdf_candidates'][0][
        'material_source'
    ]['path'] == str(drawing)
    entries = json.loads(index_file(second).read_text())['parts'].values()
    camera = next(
        entry
        for entry in entries
        if entry['manufacturer_info'] == 'AXIS - P3265-LVE'
    )
    assert camera['bom_source'] == {
        'path': str(drawing),
        'sha256': file_digest(drawing),
        'page': 3,
    }


@pytest.mark.parametrize('change', ['deleted', 'unreadable'])
def test_missing_or_unreadable_cached_pdf_does_not_reuse_old_matches(
    project_files, tmp_path, change
):
    from comparison.pdf_choices import discovery_status

    bom, root, catalog, _ = project_files
    build_bom_inventory(bom, [root], **options(tmp_path))
    if change == 'deleted':
        catalog.unlink()
    else:
        catalog.write_bytes(b'Not a valid PDF')
    result = build_bom_inventory(bom, [root], **options(tmp_path))
    assert result['part_pdf_index']['hits'] == 0
    assert result['search_errors']
    assert all(
        discovery_status(item) == 'No PDF found' for item in result['items']
    )


def test_refresh_detects_new_model_in_previously_unmatched_pdf_with_same_metadata(
    project_files, tmp_path
):
    bom, root, catalog, _ = project_files
    make_pdf(catalog, ['ABB CL-100X'])
    original = catalog.read_bytes()
    position = original.lower().index(b'434c2d31303058')
    first = build_bom_inventory(bom, [root], **options(tmp_path))
    assert not first['items'][0]['candidates']
    before = catalog.stat()
    catalog.write_bytes(
        original[:position] + b'434c2d31303052' + original[position + 14 :]
    )
    os.utime(catalog, ns=(before.st_atime_ns, before.st_mtime_ns))
    second = build_bom_inventory(
        bom, [root], refresh_folders=True, **options(tmp_path)
    )
    assert second['part_pdf_index']['hits'] == 0
    assert second['items'][0]['candidates'][0]['path'] == str(catalog)


def test_ui_shows_lookup_reuse_and_json_source(workflow):
    _, frame = workflow
    tab = frame.pdfs
    tab.project['part_pdf_index'] = {
        'path': r'C:\Local\parts\index.json',
        'hits': 2,
        'lookups': 2,
    }
    tab._populate()
    assert 'Saved part lookup reused 2/2 lookups' in tab.status.get()
    tab._search_issues()
    assert r'C:\Local\parts\index.json' in tab.details.get('1.0', 'end')
