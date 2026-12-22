"""Saved folder indexes avoid NAS walks until an explicit refresh."""

import json
import os
import threading
import time
import tkinter as tk
from unittest.mock import patch

import pytest

from input.pdf_folder_index import indexed_pdfs
from input.pdf_dimensions import PdfExtractionCancelled
from test_bom_workflow import workflow, connected_project
from test_bom_pdf_inventory import project_files, make_pdf


def library(tmp_path):
    root = tmp_path / 'Parts'
    (root / 'sub').mkdir(parents=True)
    pdf = root / 'sub' / 'part.pdf'
    pdf.write_bytes(b'fixture')
    return root, pdf, tmp_path / 'index'


def test_repeat_skips_walk_and_refresh_finds_new_or_deleted_files(tmp_path):
    root, pdf, cache = library(tmp_path)
    assert indexed_pdfs([root], cache) == ([pdf], [])
    added = root / 'new.pdf'
    added.write_bytes(b'fixture')
    reports = []
    with patch('input.bom_lookup.os.walk', side_effect=AssertionError('Unexpected NAS traversal')):
        assert indexed_pdfs([root], cache, root_reports=reports)[0] == [pdf]
    assert reports[0]['status'] == 'cached'
    assert set(indexed_pdfs([root], cache, refresh=True)[0]) == {pdf, added}
    pdf.unlink()
    assert indexed_pdfs([root], cache, refresh=True)[0] == [added]


def test_saved_coverage_with_a_trailing_separator_reuses_the_inventory(tmp_path):
    root, pdf, cache = library(tmp_path)
    indexed_pdfs([root], cache)
    snapshot = next(cache.glob('*.json'))
    saved = json.loads(snapshot.read_text())
    saved['coverage'][0]['path'] = str(root) + os.sep
    snapshot.write_text(json.dumps(saved))
    with patch('input.pdf_folder_index.index_pdfs', side_effect=AssertionError('Unexpected NAS traversal')):
        reports = []
        assert indexed_pdfs([root], cache, root_reports=reports)[0] == [pdf]
    assert reports[0]['status'] == 'cached'


@pytest.mark.parametrize('age', [2 * 3600, 30 * 86400])
def test_old_index_is_reused_until_refresh(tmp_path, age):
    root, pdf, cache = library(tmp_path)
    indexed_pdfs([root], cache)
    saved = json.loads(next(cache.glob('*.json')).read_text())
    added = root / 'new.pdf'
    added.write_bytes(b'fixture')
    reports, messages = [], []
    with patch('input.pdf_folder_index.time.time', return_value=saved['created'] + age):
        with patch('input.pdf_folder_index.index_pdfs', side_effect=AssertionError('Unexpected NAS traversal')):
            assert indexed_pdfs([root], cache, root_reports=reports,
                                progress=lambda count, message: messages.append(message))[0] == [pdf]
        assert reports[0]['cache_age_seconds'] == age
        assert 'Refresh folders for new PDFs' in messages[0]
        assert set(indexed_pdfs([root], cache, refresh=True)[0]) == {pdf, added}


@pytest.mark.parametrize('change', ['corrupt', 'outside', 'prefix', 'traversal', 'relative', 'other_drive', 'future', 'infinite', 'nan', 'oversized'])
def test_invalid_snapshot_is_rebuilt(tmp_path, change):
    root, pdf, cache = library(tmp_path)
    indexed_pdfs([root], cache)
    path = next(cache.glob('*.json'))
    saved = json.loads(path.read_text())
    if change == 'future':
        saved['created'] += 60
    elif change == 'outside':
        saved['paths'] = [str(tmp_path / 'private.pdf')]
    elif change == 'prefix':
        saved['paths'] = [str(tmp_path / 'Parts-other' / 'private.pdf')]
    elif change == 'traversal':
        saved['paths'] = [str(root / '..' / 'private.pdf')]
    elif change == 'relative':
        saved['paths'] = ['part.pdf']
    elif change == 'other_drive':
        saved['paths'] = ['Z:\\private.pdf']
    elif change == 'infinite':
        saved['created'] = float('-inf')
    elif change == 'nan':
        saved['created'] = float('nan')
    elif change == 'oversized':
        saved['created'] = 10 ** 500
    path.write_text('broken JSON' if change == 'corrupt' else json.dumps(saved))
    from input.bom_lookup import index_pdfs
    with patch('input.pdf_folder_index.index_pdfs', wraps=index_pdfs) as scan:
        assert indexed_pdfs([root], cache)[0] == [pdf]
    scan.assert_called_once()


def test_partial_and_canceled_walks_never_publish_snapshot(tmp_path):
    root, pdf, cache = library(tmp_path)
    def partial(roots, **options):
        options['root_reports'].append({'path': str(root), 'status': 'partial', 'pdfs_seen': 1, 'new_pdfs': 1})
        return [pdf], ['Permission denied']
    with patch('input.pdf_folder_index.index_pdfs', side_effect=partial):
        assert indexed_pdfs([root], cache)[1] == ['Permission denied']
    assert not list(cache.glob('*.json'))
    cancel = threading.Event()
    def canceled(roots, **options):
        cancel.set()
        return [pdf], []
    with patch('input.pdf_folder_index.index_pdfs', side_effect=canceled):
        with pytest.raises(PdfExtractionCancelled):
            indexed_pdfs([root], cache, cancel=cancel)
    assert not list(cache.glob('*.json'))


def test_root_changes_are_isolated_and_offline_roots_do_not_reuse(tmp_path):
    root, pdf, cache = library(tmp_path)
    indexed_pdfs([root], cache)
    other = tmp_path / 'Other'
    other.mkdir()
    assert indexed_pdfs([other], cache)[0] == []
    from input.bom_lookup import index_pdfs
    with patch('input.pdf_folder_index.Path.is_dir', return_value=False), patch('input.pdf_folder_index.index_pdfs', wraps=index_pdfs) as scan:
        assert indexed_pdfs([root], cache)[1]
    scan.assert_called_once()


def test_ui_passes_refresh_flag_and_disables_refresh_while_busy(workflow):
    _, frame = workflow
    tab = frame.pdfs
    with patch.object(tab, '_start') as start:
        tab._find()
        assert start.call_args.args[1]['refresh_folders'] is False
        assert start.call_args.args[1]['folder_index_directory'].name == 'folder-index'
        tab.refresh_folders_button.invoke()
        assert start.call_args.args[1]['refresh_folders'] is True
    tab.running = True
    tab._buttons()
    assert str(tab.refresh_folders_button['state']) == 'disabled'
    tab.running = False
    tab._buttons()


def test_folder_cache_does_not_reuse_changed_pdf_content(project_files, tmp_path):
    from comparison.bom_pdf_inventory import build_bom_inventory
    from input.pdf_dimensions import file_digest
    bom, root, pdf, _ = project_files
    options = {'folder_index_directory': tmp_path / 'folders',
               'cache_path': tmp_path / 'text.sqlite', 'pdf_discovery_only': True}
    first = build_bom_inventory(bom, [root], **options)
    old_hash = first['items'][0]['candidates'][0]['dimension_sha256']
    make_pdf(pdf, ['ABB CL-100R ALL DIMENSIONS IN INCHES 1.250 DIA.'])
    with patch('input.bom_lookup.os.walk', side_effect=AssertionError('Unexpected traversal')):
        second = build_bom_inventory(bom, [root], **options)
    assert second['search_coverage'][0]['status'] == 'cached'
    candidate = second['items'][0]['candidates'][0]
    assert candidate['dimension_sha256'] == file_digest(pdf) != old_hash


def test_migrated_index_survives_temporary_cache_cleanup(tmp_path, monkeypatch):
    from input.pdf_folder_index import default_index_directory
    root, pdf, _ = library(tmp_path)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'local'))
    monkeypatch.setattr('input.pdf_folder_index.tempfile.gettempdir', lambda: str(tmp_path / 'temporary'))
    legacy = tmp_path / 'temporary' / 'PanelPartVerification' / 'folder-index'
    first_reports = []
    indexed_pdfs([root], legacy, root_reports=first_reports)
    created = first_reports[0]['indexed_at']
    permanent = default_index_directory()
    assert not permanent.is_relative_to(tmp_path / 'temporary')
    reports = []
    with patch('input.pdf_folder_index.index_pdfs', side_effect=AssertionError('Unexpected NAS traversal')):
        assert indexed_pdfs([root], permanent, root_reports=reports)[0] == [pdf]
        assert reports[0]['indexed_at'] == created
        next(legacy.glob('*.json')).unlink()
        assert indexed_pdfs([root], permanent)[0] == [pdf]
    assert next(permanent.glob('*.json')).is_file()


def test_failed_refresh_cannot_resurrect_old_temporary_snapshot(tmp_path, monkeypatch):
    from input.pdf_folder_index import default_index_directory
    root, pdf, _ = library(tmp_path)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'local'))
    monkeypatch.setattr('input.pdf_folder_index.tempfile.gettempdir', lambda: str(tmp_path / 'temporary'))
    legacy = tmp_path / 'temporary' / 'PanelPartVerification' / 'folder-index'
    indexed_pdfs([root], legacy)
    def partial(roots, **options):
        options['root_reports'].append({'path': str(root), 'status': 'partial', 'pdfs_seen': 1, 'new_pdfs': 1})
        return [pdf], ['Permission denied']
    with patch('input.pdf_folder_index.index_pdfs', side_effect=partial):
        assert indexed_pdfs([root], default_index_directory(), refresh=True)[1]
    assert not list(legacy.glob('*.json'))
    from input.bom_lookup import index_pdfs
    with patch('input.pdf_folder_index.index_pdfs', wraps=index_pdfs) as scan:
        assert indexed_pdfs([root], default_index_directory())[0] == [pdf]
    scan.assert_called_once()


def test_cached_only_missing_or_bad_index_never_scans_or_removes_files(
    tmp_path,
):
    root, pdf, cache = library(tmp_path)
    with patch(
        'input.pdf_folder_index.index_pdfs',
        side_effect=AssertionError('Must not scan'),
    ):
        assert indexed_pdfs([root], cache, cached_only=True)[1]
    indexed_pdfs([root], cache)
    snapshot = next(cache.glob('*.json'))
    snapshot.write_text('broken')
    with patch(
        'input.pdf_folder_index.index_pdfs',
        side_effect=AssertionError('Must not scan'),
    ):
        assert indexed_pdfs([root], cache, cached_only=True)[1]
    assert snapshot.read_text() == 'broken'


def test_empty_localappdata_falls_back_to_user_appdata(monkeypatch, tmp_path):
    from input.pdf_folder_index import app_cache_root

    monkeypatch.setenv('LOCALAPPDATA', '')
    monkeypatch.setattr('input.pdf_folder_index.Path.home', lambda: tmp_path)
    assert app_cache_root() == tmp_path / 'AppData' / 'Local'


def test_empty_localappdata_never_puts_caches_in_the_working_folder(monkeypatch):
    from input.pdf_folder_index import default_index_directory, text_cache_path

    monkeypatch.setenv('LOCALAPPDATA', '')
    assert text_cache_path().is_absolute()
    assert default_index_directory().parent == text_cache_path().parent


def test_prune_removes_only_cache_folders_older_code_wrote(tmp_path):
    from comparison.bom_check_cache import rules_fingerprint
    from input.pdf_folder_index import prune_stale_pdf_cache

    sha, current = 'a' * 64, rules_fingerprint('extraction')
    keep = [
        f'{sha}-v8-auto-300-{current[:12]}',
        'mounting-v1-' + 'b' * 64,  # fingerprint hidden in its key
        # Recent folders from other code, e.g. the exe beside the dev copy.
        f'{sha}-v8-auto-300-{"1" * 12}',
        f'ocr-tiles-v1/{"1" * 64}',
    ]
    stale = [
        f'{sha}-v8-auto-300-{"0" * 12}',
        f'{sha}-v8-auto-300',
        f'{sha}-v7-never-300',
        f'ocr-tiles-v1/{"0" * 64}',
        f'ocr-tiles-v1/{current}',  # replaced by ocr-raw-v1
    ]
    raw = 'ocr-raw-v1'  # saved model output is valid under any code
    for name in keep + stale + [raw]:
        (tmp_path / name).mkdir(parents=True)
        (tmp_path / name / 'page-1.json').write_text('{}')
    old = time.time() - 31 * 86400
    for name in stale + [raw]:
        os.utime(tmp_path / name, (old, old))
    keep.append(raw)
    assert prune_stale_pdf_cache(tmp_path) == len(stale)
    assert all((tmp_path / name).is_dir() for name in keep)
    assert not any((tmp_path / name).exists() for name in stale)


def test_prune_removes_month_old_saved_bom_checks(tmp_path):
    from input.pdf_folder_index import prune_stale_pdf_cache

    checks = tmp_path / 'bom-checks'
    old, new = checks / 'results' / 'old.json', checks / 'extractions' / 'new.json'
    for path in (old, new):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{}')
    month = time.time() - 31 * 86400
    os.utime(old, (month, month))
    (tmp_path / 'pdf-cache').mkdir()
    assert prune_stale_pdf_cache(tmp_path / 'pdf-cache') == 1
    assert not old.exists() and new.exists()


def test_prune_removes_month_old_raw_ocr_but_reading_keeps_it(tmp_path):
    from input.pdf_folder_index import prune_stale_pdf_cache
    from ocr.cache import CachedOcr

    raw = tmp_path / 'ocr-raw-v1'
    raw.mkdir()
    old, used = raw / ('0' * 64 + '.json'), raw / ('1' * 64 + '.json')
    for path in (old, used):
        path.write_text('{}')
    month = time.time() - 31 * 86400
    for path in (old, used):
        os.utime(path, (month, month))
    CachedOcr(raw, lambda: None)._read(used.stem, lambda value: True)  # malformed file: no touch
    assert os.path.getmtime(used) == month
    used.write_text(json.dumps({'key': used.stem, 'result': []}))
    os.utime(used, (month, month))
    CachedOcr(raw, lambda: None)._read(used.stem, lambda value: True)
    assert prune_stale_pdf_cache(tmp_path) == 1
    assert not old.exists() and used.exists()


def test_reading_a_saved_bom_check_keeps_it_from_the_prune(tmp_path):
    from comparison.bom_check_cache import BomCheckCache
    from input.pdf_folder_index import prune_stale_pdf_cache

    cache = BomCheckCache(tmp_path / 'bom-checks')
    cache.write('extractions', 'k', {'purpose': 'part_measurements', 'measurements': [],
                                     'unresolved_dimensions': [], 'pages': []})
    path = tmp_path / 'bom-checks' / 'extractions' / 'k.json'
    month = time.time() - 31 * 86400
    os.utime(path, (month, month))
    assert cache.read('extractions', 'k') is not None
    (tmp_path / 'pdf-cache').mkdir()
    assert prune_stale_pdf_cache(tmp_path / 'pdf-cache') == 0
    assert path.exists()


def test_old_folder_list_warns_that_new_pdfs_are_missing():
    from bom_pdf_ui import folder_list_age

    day = 86400
    assert '\u26a0' not in folder_list_age(100 * day, now=114 * day)
    old = folder_list_age(100 * day, now=155 * day)
    assert '55 days old' in old and 'Refresh folders' in old
