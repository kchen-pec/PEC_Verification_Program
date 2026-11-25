"""Large scans bound UI traffic while preserving every actual result."""

import json
import queue
import threading
import tkinter as tk
from unittest.mock import Mock

from input import pdf_search
from input.pdf_search import cached_identifier_paths, search_pdf_text
from comparison.all_parts import find_all_parts
from comparison.pdf_choices import visible_pdf_choices
from input.pdf_dimensions import file_digest
from utils.worker_queue import WorkerQueue
from test_bom_workflow import workflow, connected_project
from test_bom_pdf_inventory import make_bom, make_pdf
import pytest
import pymupdf


def test_100000_progress_messages_keep_latest_snapshot_and_every_result():
    events = WorkerQueue()

    def produce():
        for number in range(100000):
            events.put(('progress', str(number)))
            if number % 10 == 0:
                events.put(('lookup_partial', {'checked': number}))
            if number % 25000 == 0:
                events.put(('partial', number))
        events.put(('done', 'search', 'complete'))

    worker = threading.Thread(target=produce)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert events.qsize() == 7
    messages = []
    while not events.empty():
        messages.append(events.get_nowait())
        events.task_done()
    assert ('progress', '99999') in messages
    assert ('lookup_partial', {'checked': 99990}) in messages
    assert [m[1] for m in messages if m[0] == 'partial'] == [
        0,
        25000,
        50000,
        75000,
    ]
    assert messages[-1] == ('done', 'search', 'complete')
    assert events.unfinished_tasks == 0


def test_polling_a_large_legacy_queue_yields_and_cancel_stays_visible(workflow):
    _, frame = workflow
    window = frame.pdfs._all_parts()
    try:
        window.events = queue.Queue()
        for number in range(100000):
            window.events.put(('progress', str(number)))
        window.running = True
        window._buttons()
        window._poll()
        assert window.events.qsize() == 100000 - 64
        window.cancel_button.invoke()
        assert window.cancel.is_set()
        assert 'Cancel requested' in window.status.get()
        window._poll()
        assert 'Cancel requested' in window.status.get()
        assert window.cancel_button.instate(['disabled'])
    finally:
        window.running = False
        window.destroy()


def test_nonmatching_files_do_not_trigger_full_result_snapshots(
    tmp_path, monkeypatch
):
    paths = [tmp_path / f'{number}.pdf' for number in range(1000)]
    monkeypatch.setattr(
        pdf_search,
        '_read_pages',
        lambda *a, **k: (['Unrelated supplier document'], True),
    )
    monkeypatch.setattr(pdf_search, 'file_digest', lambda _: 'a' * 64)
    callback = Mock()
    progress = WorkerQueue()
    items = [
        dict(
            bom=dict(part_number='W-100', manufacturer_info='ABB - CL-100R'),
            candidates=[],
        )
    ]
    report = {}
    assert not search_pdf_text(
        items,
        paths,
        tmp_path / 'cache.sqlite',
        search_scanned=True,
        allow_model_ocr=False,
        on_result=callback,
        report=report,
        progress=lambda text: progress.put(('progress', text)),
    )
    assert report['pdfs_read'] == 1000
    callback.assert_not_called()
    assert progress.qsize() == 1


def test_cache_prefilter_preserves_matches_and_avoids_unrelated_json(
    tmp_path, monkeypatch
):
    path = tmp_path / 'text.sqlite'
    cache, errors = pdf_search._open_text_cache(path)
    assert not errors
    entries = [['Unrelated product 2468']] * 100
    entries += [
        ['ABB CL-100R'],
        ['ABB CL 100R'],
        ['ABB CL-100RX'],
        ['ENGINEERING BILL OF MATERIALS\nABB CL-100R'],
        ['ABB CL-100R'],
    ]
    paths = [tmp_path / f'{i}.pdf' for i in range(len(entries))]
    for i, (pdf, pages) in enumerate(zip(paths, entries)):
        raw = json.dumps(dict(version=2, pages=pages))
        if i == len(entries) - 1:
            raw = raw.replace('CL', r'\u0043\u004c')
        cache.execute(
            'INSERT INTO pdf_text VALUES (?,?,?,?,?)',
            (str(pdf), 1, 1, raw, 'a' * 64),
        )
    cache.commit()
    cache.close()
    items = [
        dict(
            bom=dict(part_number='W-100', manufacturer_info='ABB - CL-100R'),
            candidates=[],
        )
    ]
    expected = cached_identifier_paths(items, paths, path, cached_files={})
    original = json.loads
    reads = []

    def read(raw):
        reads.append(raw)
        return original(raw)

    monkeypatch.setattr(pdf_search.json, 'loads', read)
    report = {}
    assert (
        cached_identifier_paths(items, paths, path, report=report) == expected
    )
    assert expected == [paths[100], paths[101], paths[104]]
    assert len(reads) == 5
    assert report['cached_documents_checked'] == len(paths)


@pytest.mark.parametrize('escaped', [False, True])
def test_cache_prefilter_preserves_unicode_case_expansion_and_legacy_pages(
    tmp_path, escaped
):
    path, source = tmp_path / 'text.sqlite', tmp_path / 'part.pdf'
    cache, errors = pdf_search._open_text_cache(path)
    assert not errors
    raw = json.dumps(['ABB M\ufb01R-101'], ensure_ascii=escaped)
    cache.execute(
        'INSERT INTO pdf_text VALUES (?,?,?,?,?)',
        (str(source), 1, 1, raw, 'a' * 64),
    )
    cache.commit()
    cache.close()
    item = dict(
        bom=dict(part_number='W-1234', manufacturer_info='ABB - MFIR-101'),
        candidates=[],
    )
    assert cached_identifier_paths([item], [source], path) == [source]


def test_deep_scan_reuses_native_pass_hashes_and_revalidates_ocr_sources(
    tmp_path, monkeypatch
):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    library.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    native, other = library / 'ABB CL-100R.pdf', library / 'other.pdf'
    make_pdf(native, ['ABB CL-100R\nPANEL CUTOUT 22 mm'])
    make_pdf(other, ['Unrelated supplier document'])
    for path in (native, other):
        with pymupdf.open(path) as document:
            image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
            image.clear_with(255)
            document[0].insert_image(pymupdf.Rect(200, 200, 300, 300), pixmap=image)
            document.saveIncr()
    reads = []

    def digest(path):
        reads.append(path)
        return file_digest(path)

    monkeypatch.setattr(pdf_search, 'file_digest', digest)
    ocr_digests = []

    def cached_ocr(path, pages, sha256, *args, **options):
        assert sha256 == file_digest(path)
        ocr_digests.append(sha256)
        return []

    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', cached_ocr)
    result = find_all_parts(
        bom,
        [library],
        cache_path=tmp_path / 'cache.sqlite',
        directory=tmp_path / 'index',
        deep_scan=True,
    )
    assert not result['errors']
    assert sum(str(path) == str(other) for path in reads) == 1
    assert len(ocr_digests) == 2


def test_display_batch_cache_respects_changed_model_context():
    candidates = [
        dict(path=f'ABB CL-{number}R.pdf', part_document=True)
        for number in (100, 200)
    ]
    bom = dict(part_number='W-1234', manufacturer_info='ABB - CL-100R')
    batch = {}
    first = visible_pdf_choices(
        candidates, bom=bom, part_drawings_only=True, batch_cache=batch
    )
    assert first == [(0, candidates[0])]
    assert (
        visible_pdf_choices(
            candidates, bom=bom, part_drawings_only=True, batch_cache=batch
        )
        is first
    )
    bom['manufacturer_info'] = 'ABB - CL-200R'
    assert visible_pdf_choices(
        candidates, bom=bom, part_drawings_only=True, batch_cache=batch
    ) == [(1, candidates[1])]
