"""Reviews survive discovery; changed revisions and source conflicts stay reviewable."""

from copy import deepcopy
import json
import shutil
import sqlite3
import threading
import tkinter as tk
from unittest.mock import Mock

import pymupdf
import pytest

from comparison.bom_pdf_inventory import build_bom_inventory, confirm_bom_pdf, add_pdf_candidate, validate_inventory
from comparison.bom_source_checks import check_bom_sources
from comparison.pdf_match_memory import read_reviews, reject_bom_pdf, restore_pdf_reviews, review_identity, propagate_review
from comparison.pdf_choices import visible_pdf_choices, discovery_status, pdf_display_name
from comparison.bom_auto_compare import available_source
from comparison.bom_measurement_checks import comparison_sources
from input.bom_sources import prepare_bom
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from input.pdf_search import search_pdf_text
from input.pdf_model_ocr import model_field_text
from test_bom_pdf_inventory import make_bom, make_pdf
from test_bom_workflow import workflow, connected_project


@pytest.fixture
def inventory(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    root = tmp_path / 'library'
    root.mkdir()
    pdf = root / 'reference.pdf'
    make_pdf(pdf, ['ABB CL-100R', 'Revision A mounting dimensions'])
    index = tmp_path / 'settings' / 'folder-index'
    store = index.parent / 'reviewed-pdfs.sqlite'
    project = build_bom_inventory(
        bom, [root], automatic_text=False, folder_index_directory=index
    )
    add_pdf_candidate(project['items'][0], pdf)
    return project, pdf, root, index, store


def test_approval_survives_fresh_search_without_project_snapshot(inventory):
    project, pdf, root, index, store = inventory
    item = project['items'][0]
    confirm_bom_pdf(
        item,
        pdf,
        '2',
        'Checked name and revision on page 2',
        model='CL-100R',
        revision='A',
        project_key=project['bom']['sha256'],
        store=store,
    )
    fresh = build_bom_inventory(
        project['bom']['path'],
        [root],
        automatic_text=False,
        folder_index_directory=index,
    )
    saved = fresh['items'][0]['confirmed_pdf']
    assert (
        saved['model'],
        saved['revision'],
        saved['pages'],
        saved['sha256'],
    ) == ('CL-100R', 'A', [2], file_digest(pdf))
    assert fresh['items'][0]['pdf_reviews'][0]['status'] == 'approved'
    assert 'outline_organization' not in fresh
    validate_inventory(json.loads(json.dumps(fresh)))


def test_rejection_survives_refresh_and_can_be_approved_again(inventory):
    project, pdf, root, index, store = inventory
    item = project['items'][0]
    confirm_bom_pdf(
        item,
        pdf,
        '1',
        'Initial review',
        project_key=project['bom']['sha256'],
        store=store,
    )
    item['measurement_comparison'] = {'status': 'PASS'}
    reject_bom_pdf(
        item,
        pdf,
        'Wrong physical variant',
        project_key=project['bom']['sha256'],
        store=store,
    )
    assert (
        not item.get('confirmed_pdf') and 'measurement_comparison' not in item
    )
    fresh = build_bom_inventory(
        project['bom']['path'],
        [root],
        automatic_text=False,
        folder_index_directory=index,
        refresh_folders=True,
    )
    item = fresh['items'][0]
    assert item['candidates'][0]['rejected']
    assert visible_pdf_choices(item['candidates']) == []
    assert len(visible_pdf_choices(item['candidates'], show_more=True)) == 1
    assert comparison_sources(item)[0] == []
    confirm_bom_pdf(
        item,
        pdf,
        '2',
        'Correct variant after checking source',
        model='CL-100R',
        revision='A',
        project_key=project['bom']['sha256'],
        store=store,
    )
    assert not item['candidates'][0]['rejected']
    assert (
        read_reviews(store)[
            review_identity(item['bom'], project['bom']['sha256'])
        ][0]['status']
        == 'approved'
    )


@pytest.mark.parametrize('status', ['approved', 'rejected'])
def test_changed_bytes_do_not_reuse_a_review(inventory, status):
    project, pdf, root, index, store = inventory
    item = project['items'][0]
    if status == 'approved':
        confirm_bom_pdf(
            item,
            pdf,
            '1',
            'Exact identity checked',
            project_key=project['bom']['sha256'],
            store=store,
        )
    else:
        reject_bom_pdf(
            item,
            pdf,
            'Wrong model',
            project_key=project['bom']['sha256'],
            store=store,
        )
    make_pdf(pdf, ['Different revision, same filename'])
    fresh = build_bom_inventory(
        project['bom']['path'],
        [root],
        automatic_text=False,
        previous=project,
        folder_index_directory=index,
    )
    assert not fresh['items'][0].get('confirmed_pdf')
    assert not any(c.get('rejected') for c in fresh['items'][0]['candidates'])
    assert any('changed' in error for error in fresh['search_errors'])


def test_rejection_applies_to_byte_identical_copy_but_not_revision(inventory):
    project, pdf, _, _, store = inventory
    copy = pdf.with_name('copy.pdf')
    shutil.copyfile(pdf, copy)
    other = pdf.with_name('other.pdf')
    make_pdf(other, ['New revision'])
    item = project['items'][0]
    reject_bom_pdf(
        item,
        pdf,
        'Wrong model',
        project_key=project['bom']['sha256'],
        store=store,
    )
    add_pdf_candidate(item, copy)
    add_pdf_candidate(item, other)
    restore_pdf_reviews([item], project['bom']['sha256'], read_reviews(store))
    by_path = {c['path']: c for c in item['candidates']}
    assert by_path[str(copy)]['rejected']
    assert not by_path[str(other)].get('rejected')


def test_multiple_approved_revisions_require_a_choice(inventory):
    project, pdf, _, _, store = inventory
    item = project['items'][0]
    second = pdf.with_name('revision-B.pdf')
    make_pdf(second, ['ABB CL-100R revision B'])
    add_pdf_candidate(item, second)
    for path, revision in [(pdf, 'A'), (second, 'B')]:
        confirm_bom_pdf(
            item,
            path,
            '1',
            'Checked model and revision',
            model='CL-100R',
            revision=revision,
            project_key=project['bom']['sha256'],
            store=store,
        )
    item.pop('confirmed_pdf')
    restore_pdf_reviews([item], project['bom']['sha256'], read_reviews(store))
    assert not item.get('confirmed_pdf')
    assert len(visible_pdf_choices(item['candidates'], show_more=True)) == 2
    assert available_source(item)[1] == 'CHOOSE PDF'


def test_weak_identity_is_project_scoped_and_model_change_is_separate():
    row = {'part_number': 'W-100', 'manufacturer_info': '', 'location': 'NP2'}
    assert review_identity(row, 'project A') != review_identity(
        row, 'project B'
    )
    row['manufacturer_info'] = 'SEL - SEL-2411'
    assert review_identity(row, 'project A') == review_identity(
        row, 'project B'
    )
    assert review_identity(row, 'project A') != review_identity(
        dict(row, manufacturer_info='SEL - SEL-2414'), 'project A'
    )


def test_failed_review_write_leaves_item_untouched(inventory):
    project, pdf, _, _, store = inventory
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text('Not a database')
    item = project['items'][0]
    before = deepcopy(item)
    with pytest.raises(sqlite3.DatabaseError):
        confirm_bom_pdf(item, pdf, '1', 'Checked', store=store)
    assert item == before


def test_bom_preflight_detects_duplicate_tables_despite_different_pdf_bytes(
    tmp_path,
):
    first, second = tmp_path / 'electrical.pdf', tmp_path / 'mechanical.pdf'
    make_bom(first)
    make_bom(second)
    assert file_digest(first) != file_digest(second)
    bundle = prepare_bom([first, second])
    messages = []
    project = build_bom_inventory(
        bundle, [], automatic_text=False, progress=messages.append
    )
    assert len(project['items']) == 4
    issue = project['source_issues'][0]
    assert (
        issue['kind'] == 'duplicate_bom' and 'same 2 rows' in issue['message']
    )
    assert any('Duplicate BOMs' in text for text in messages)


def test_source_checks_run_before_folder_scan(tmp_path, monkeypatch):
    path = tmp_path / 'bom.pdf'
    make_bom(path)
    events = []

    def scan(*args, **kwargs):
        assert events[0].startswith('Checking BOM sources')
        return [], []

    monkeypatch.setattr('comparison.bom_pdf_inventory.index_pdfs', scan)
    build_bom_inventory(path, [], automatic_text=False, progress=events.append)


def test_conflicting_models_block_automatic_selection(inventory):
    project, _, _, _, _ = inventory
    row = project['items'][0]['bom']
    second = dict(row, manufacturer_info='ABB - CL-100G')
    issues = check_bom_sources([row, second], project['bom'])
    assert issues[0]['kind'] == 'model_conflict' and issues[0]['items'] == [
        0,
        1,
    ]
    item = project['items'][0]
    item['source_conflicts'] = [issues[0]['message']]
    item['auto_pdf'] = {'path': item['candidates'][0]['path'], 'pages': [1]}
    assert available_source(item) == (None, 'SOURCE CONFLICT')
    assert comparison_sources(item)[0] == []
    assert discovery_status(item) == 'PDF available'


def scanned_pdf(path, *, native=''):
    with pymupdf.open() as source:
        page = source.new_page()
        page.insert_text((320, 760), 'ABB CL-100R', fontsize=18)
        pixels = page.get_pixmap()
        with pymupdf.open() as scan:
            target = scan.new_page()
            target.insert_image(target.rect, pixmap=pixels)
            if native:
                target.insert_text((40, 50), native)
            scan.save(path)


def test_selective_ocr_uses_cache_and_invalidates_changed_source(
    tmp_path, monkeypatch
):
    path = tmp_path / 'ABB mounting.pdf'
    scanned_pdf(path)
    calls = Mock(return_value=[{'text': 'ABB CL-100R', 'confidence': 0.97}])
    monkeypatch.setattr('ocr.engine.run_ocr', calls)
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    report = {}
    first = model_field_text(
        path, [''], file_digest(path), tmp_path / 'ocr', [], report=report
    )
    assert first and calls.call_count == 2
    calls.reset_mock()
    assert (
        model_field_text(
            path, [''], file_digest(path), tmp_path / 'ocr', [], report=report
        )
        == first
    )
    calls.assert_not_called()
    assert report['ocr_cache_hits'] == 2
    scanned_pdf(path, native='Different source revision')
    model_field_text(
        path,
        ['Different source revision'],
        file_digest(path),
        tmp_path / 'ocr',
        [],
    )
    assert calls.call_count == 1


def test_native_identity_does_not_start_ocr_and_scanned_match_stays_review(
    tmp_path, monkeypatch
):
    path = tmp_path / 'ABB mounting.pdf'
    make_pdf(path, ['ABB CL-100R'])
    row = {
        'part_number': 'W-100',
        'manufacturer_info': 'ABB - CL-100R',
        'description': 'Pilot light',
    }
    item = {
        'bom': row,
        'candidates': [
            {'path': str(path), 'score': 60, 'reason': 'Supplier drawing lead'}
        ],
        'required': True,
    }
    engine = Mock(return_value=object())
    monkeypatch.setattr('ocr.engine.create_ocr', engine)
    monkeypatch.setattr(
        'ocr.engine.run_ocr',
        lambda *args, **kwargs: [{'text': 'ABB CL-100R', 'confidence': 0.97}],
    )
    search_pdf_text([item], [path], tmp_path / 'text.sqlite')
    engine.assert_not_called()
    assert item['candidates'][0]['evidence'] == 'native PDF text'
    scanned_pdf(path)
    item['candidates'] = [
        {'path': str(path), 'score': 60, 'reason': 'Supplier drawing lead'}
    ]
    search_pdf_text([item], [path], tmp_path / 'text.sqlite', source_digests={})
    assert item['candidates'][0]['evidence'] == 'OCR model field'
    assert discovery_status(item) == 'PDF available'
    assert comparison_sources(item)[0] == []
    assert engine.call_count == 1


def test_ocr_skips_unpromising_scans_and_is_cancellable(tmp_path, monkeypatch):
    path = tmp_path / 'unrelated.pdf'
    scanned_pdf(path)
    item = {
        'bom': {'part_number': 'W-100', 'manufacturer_info': 'ABB - CL-100R'},
        'candidates': [],
    }
    engine = Mock()
    monkeypatch.setattr('ocr.engine.create_ocr', engine)
    search_pdf_text([item], [path], tmp_path / 'text.sqlite')
    engine.assert_not_called()
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        model_field_text(
            path, [''], file_digest(path), tmp_path / 'ocr', [], cancel=cancel
        )


def test_unknown_or_distinct_hashes_do_not_merge_same_filename():
    candidates = [
        {'path': r'C:\one\part.pdf', 'score': 100},
        {'path': r'C:\two\part.pdf', 'score': 100},
    ]
    assert len(visible_pdf_choices(candidates, show_more=True)) == 2
    for candidate in candidates:
        candidate.update(
            content_path=candidate['path'], content_sha256='a' * 64
        )
    assert len(visible_pdf_choices(candidates, show_more=True)) == 1
    candidates[1]['content_sha256'] = 'b' * 64
    assert len(visible_pdf_choices(candidates, show_more=True)) == 2
    assert pdf_display_name(candidates[0], candidates) != pdf_display_name(
        candidates[1], candidates
    )


def test_review_buttons_save_metadata_and_propagate_rejection(
    workflow, tmp_path
):
    root, frame = workflow
    tab = frame.pdfs
    tab.review_store = tmp_path / 'reviews.sqlite'
    row = next(
        row for row, location in tab.locations.items() if location == (0, 0)
    )
    tab.tree.selection_set(row)
    tab._selected(None)
    tab.pages.set('1')
    tab.note.set('Reviewed exact model and revision')
    tab.review_model.set('CL-100R')
    tab.review_revision.set('B')
    tab._confirm()
    root.update()
    assert tab.project['items'][0]['confirmed_pdf']['revision'] == 'B'
    tab.tree.selection_set(row)
    tab._selected(None)
    tab.note.set('Wrong physical variant')
    tab._reject_pdf()
    root.update()
    item = tab.project['items'][0]
    assert not item.get('confirmed_pdf')
    assert item['candidates'][0]['rejected']
    tab.show_more_pdfs.set(True)
    tab._populate()
    assert tab.tree.set(row, 'status') == 'Rejected'


def test_project_nameplate_mapping_survives_save_without_global_alias(
    connected_project, tmp_path
):
    from comparison.bom_outline import bind_bom_item

    project, _, pdfs, _ = connected_project
    tag = next(
        node['tag']
        for node in project['outline_organization']['tree']['nodes']
        if node['kind'] == 'nameplate'
    )
    bind_bom_item(
        project, tag, 0, 'Manufacturer and model checked for this project'
    )
    store = tmp_path / 'reviews.sqlite'
    confirm_bom_pdf(
        project['items'][0],
        pdfs[0],
        '1',
        'Model and revision checked',
        store=store,
        project_key=project['bom']['sha256'],
    )
    saved = json.loads(json.dumps(project))
    validate_inventory(saved)
    assert (
        saved['outline_organization']['bom_bindings'][tag][0]['bom']
        == project['items'][0]['bom']
    )
    other = deepcopy(saved)
    other['outline_organization'].pop('bom_bindings')
    restore_pdf_reviews(
        other['items'], 'different project', read_reviews(store)
    )
    assert 'bom_bindings' not in other['outline_organization']
    assert all(
        'outline' not in review
        for reviews in read_reviews(store).values()
        for review in reviews
    )


@pytest.mark.parametrize(
    'confidence', [None, 0.1, float('nan'), float('inf'), 2]
)
def test_uncertain_scanned_model_is_not_used(tmp_path, monkeypatch, confidence):
    path = tmp_path / 'ABB mounting.pdf'
    scanned_pdf(path)
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr(
        'ocr.engine.run_ocr',
        lambda *args, **kwargs: [
            {'text': 'ABB CL-100R', 'confidence': confidence}
        ],
    )
    assert (
        model_field_text(path, [''], file_digest(path), tmp_path / 'ocr', [])
        == []
    )


def test_ocr_failure_retains_native_results_and_reports_problem(
    tmp_path, monkeypatch
):
    scan, native = tmp_path / 'ABB mounting.pdf', tmp_path / 'ABB datasheet.pdf'
    scanned_pdf(scan)
    make_pdf(native, ['ABB CL-100R'])
    item = {
        'bom': {'part_number': 'W-100', 'manufacturer_info': 'ABB - CL-100R'},
        'candidates': [
            {'path': str(scan), 'score': 60, 'reason': 'Supplier drawing lead'}
        ],
    }

    def unavailable():
        raise RuntimeError('OCR engine unavailable')

    monkeypatch.setattr('ocr.engine.create_ocr', unavailable)
    errors = search_pdf_text([item], [scan, native], tmp_path / 'text.sqlite')
    assert any('OCR engine unavailable' in error for error in errors)
    assert any(
        candidate.get('evidence') == 'native PDF text'
        for candidate in item['candidates']
    )


def test_drawing_model_difference_is_flagged_with_both_page_references(
    inventory,
):
    project, _, _, _, _ = inventory
    row = project['items'][0]['bom']
    report = {
        'material_list': {'path': 'drawing.pdf'},
        'results': [
            {
                'status': 'DIFFERENCE',
                'bom': row,
                'material': {
                    'device': 'H1L',
                    'manufacturer_info': 'ABB - CL-100G',
                    'source': {'page': 3},
                },
            }
        ],
    }
    issue = check_bom_sources([row], project['bom'], report)[0]
    assert issue['items'] == [0]
    assert (
        'ABB - CL-100R' in issue['message']
        and 'ABB - CL-100G' in issue['message']
    )
    assert 'page 1' in issue['message'] and 'page 3' in issue['message']


def test_rejection_clears_same_part_at_other_locations_without_touching_other_models(
    inventory,
):
    project, pdf, _, _, store = inventory
    item = project['items'][0]
    other_location = deepcopy(item)
    other_location['bom']['location'] = 'NP99'
    other_location['auto_pdf'] = {'path': str(pdf), 'pages': [1]}
    other_location['measurement_comparison'] = {'status': 'PASS'}
    other_model = deepcopy(other_location)
    other_model['bom']['manufacturer_info'] = 'ABB - CL-100G'
    project['items'].extend([other_location, other_model])
    review = reject_bom_pdf(
        item,
        pdf,
        'Wrong model',
        project_key=project['bom']['sha256'],
        store=store,
    )
    propagate_review(project, review)
    assert other_location['candidates'][0]['rejected']
    assert not other_location.get('auto_pdf') and not other_location.get(
        'measurement_comparison'
    )
    assert not other_model['candidates'][0].get('rejected')
    assert other_model['measurement_comparison']['status'] == 'PASS'


def test_unresolved_counter_candidates_still_reveal_model_conflict():
    rows = [
        {
            'item': '117',
            'part_number': 'W-626-131',
            'description': 'COUNTER, MANUAL RESET, 6 FIGURES',
            'manufacturer_info': 'HENGSTLER - 0 464 637',
            'location': 'H1L',
            'page': 2,
        },
        {
            'item': '396',
            'part_number': 'W-680-421',
            'description': 'PANEL FRAME FOR COUNTER',
            'manufacturer_info': 'HENGSTLER - 1 405 491',
            'location': 'H1L',
            'page': 3,
        },
        {
            'item': '398',
            'part_number': 'W-680-422',
            'description': 'CONNECTION BOX FOR COUNTER',
            'manufacturer_info': 'HENGSTLER - 1 405 464',
            'location': 'H1L',
            'page': 11,
        },
    ]
    material = {
        'device': 'H1L',
        'description': 'TOTALIZING COUNTER, MANUAL RESET',
        'manufacturer_info': 'HENGSTLER - 0 464 175',
        'source': {'page': 3},
    }
    report = {
        'material_list': {'path': 'drawing.pdf'},
        'results': [
            {
                'status': 'REVIEW',
                'bom': None,
                'bom_candidates': ['117', '396', '398'],
                'material': material,
            },
        ],
    }
    issues = check_bom_sources(rows, {'path': 'bom.pdf'}, report)
    assert len(issues) == 1 and issues[0]['items'] == [0]
    assert (
        '0 464 637' in issues[0]['message']
        and '0 464 175' in issues[0]['message']
    )
    assert 'Possible model conflict' in issues[0]['message']


def test_native_model_caption_does_not_hide_scanned_field(
    tmp_path, monkeypatch
):
    path = tmp_path / 'ABB model.pdf'
    scanned_pdf(path)
    updated = tmp_path / 'updated.pdf'
    with pymupdf.open(path) as document:
        document[0].insert_text((280, 720), 'MODEL manufacturer reference')
        document.save(updated)
    updated.replace(path)
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr(
        'ocr.engine.run_ocr',
        lambda *args, **kwargs: [{'text': 'ABB CL-100R', 'confidence': 0.97}],
    )
    fields = model_field_text(
        path,
        ['MODEL manufacturer reference'],
        file_digest(path),
        tmp_path / 'ocr',
        [],
    )
    assert any(field['region'][0] == 280 for field in fields)
