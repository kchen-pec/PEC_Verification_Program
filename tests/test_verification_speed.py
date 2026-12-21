"""Verification reuses OCR work and reports slow stages without losing evidence."""

from copy import deepcopy
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from desktop_app import PanelPartApp
from input.pdf_dimensions import PdfExtractionCancelled, extract_pdf_dimensions
from test_bom_pdf_inventory import make_pdf, project_files


def app_for(panel, part):
    app = object.__new__(PanelPartApp)
    app.panel_path = panel
    app.part_paths = [part]
    app.pdf_review_sources = {}
    app.comparison_mode = 'displayed_values'
    app.worker_messages = queue.Queue()
    app.pdf_cancel_event = threading.Event()
    return app


def ocr_model(*texts, score=0.99):
    """A stand-in PaddleOCR whose predict calls can be counted."""
    page = {
        'rec_texts': list(texts),
        'rec_scores': [score] * len(texts),
        'rec_polys': [[[1, 1], [30, 1], [30, 20], [1, 20]]] * len(texts),
    }
    return Mock(predict=Mock(side_effect=lambda image: [dict(page)]))


def terminal(app):
    events = []
    while not app.worker_messages.empty():
        events.append(app.worker_messages.get_nowait())
    return events[-1], events


def panel_data():
    return {
        'details': {
            'DETAIL A': {
                'region': {'x0': 0, 'y0': 0, 'x1': 10, 'y1': 10},
                'measurements': [
                    {
                        'category': 'diameter',
                        'value': 1,
                        'unit': 'inch',
                        'verified': True,
                        'source': {'handle': 'D1'},
                    }
                ],
            }
        }
    }


def test_verification_reuses_completed_pdf_pages(tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    panel = tmp_path / 'panel.dxf'
    panel.write_bytes(b'panel')
    pdf = tmp_path / 'part.pdf'
    make_pdf(
        pdf,
        [
            'ALL DIMENSIONS IN INCHES\n1.00 DIA.\n'
            + '\n'.join(['NOTES ' * 8] * 12)
        ],
    )
    app = app_for(panel, pdf)
    data = panel_data()
    with patch('desktop_app.extract_dxf', return_value={}), patch(
        'desktop_app.extract_detail_measurements', return_value=data
    ), patch('desktop_app.render_drawing_png', return_value=b'PNG'):
        app._run_comparison()
        first, events = terminal(app)
        assert first[0] == 'done' and first[3][0]['error'] is None
        assert any(e[0] == 'progress' and 'part.pdf' in e[1] for e in events)
        with patch(
            'input.pdf_dimensions._native',
            side_effect=AssertionError('Cached PDF must not be parsed again'),
        ):
            app._run_comparison()
        second, _ = terminal(app)
    assert second[0] == 'done' and second[3][0]['error'] is None
    assert second[3][0]['part']['pages'][0]['cache_hit']
    assert first[3][0]['comparison'] == second[3][0]['comparison']


def test_valid_manual_pdf_snapshot_skips_extraction(tmp_path):
    from input.pdf_dimensions import file_digest

    panel = tmp_path / 'panel.dxf'
    panel.write_bytes(b'panel')
    pdf = tmp_path / 'part.pdf'
    pdf.write_bytes(b'pdf')
    app = app_for(panel, pdf)
    part = {
        'schema_version': 1,
        'purpose': 'part_measurements',
        'part_number': 'reviewed',
        'measurements': [],
    }
    app._manual_snapshots = {
        'parts': {
            str(pdf): {'sha256': file_digest(pdf), 'data': deepcopy(part)}
        }
    }
    with patch('desktop_app.extract_dxf', return_value={}), patch(
        'desktop_app.extract_detail_measurements', return_value=panel_data()
    ), patch('desktop_app.render_drawing_png', return_value=b'PNG'), patch(
        'desktop_app.extract_part',
        side_effect=AssertionError(
            'Reviewed snapshot must be reused before OCR'
        ),
    ):
        app._run_comparison()
    done, _ = terminal(app)
    assert done[3][0]['error'] is None, done[3][0]
    assert done[0] == 'done' and done[3][0]['part'] == part
    assert done[3][0]['error'] is None


def test_cancelled_verification_does_not_publish_partial_results(tmp_path):
    app = app_for(tmp_path / 'panel.dxf', tmp_path / 'part.pdf')
    app.pdf_cancel_event.set()
    with patch('desktop_app.extract_dxf') as read:
        app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'cancelled'
    read.assert_not_called()


def test_pdf_ocr_reuses_identical_tiles_and_resumes_after_cancel(
    tmp_path, monkeypatch
):
    import numpy as np
    from input import pdf_dimensions

    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['scan'])
    image = np.zeros((40, 50, 3), dtype=np.uint8)
    image[0] = 255
    cancel = threading.Event()
    calls = []

    def tiles(page, recognize, dpi, **options):
        items = recognize(image)
        calls.append(items)
        if len(calls) == 1:
            cancel.set()
            raise PdfExtractionCancelled()
        assert recognize(image.copy()) == items
        return iter([])

    model = ocr_model('1.00 inch')
    monkeypatch.setattr(pdf_dimensions, '_ocr_tiles', tiles)
    monkeypatch.setattr('ocr.engine.create_ocr', Mock(return_value=model))
    with pytest.raises(PdfExtractionCancelled):
        extract_pdf_dimensions(
            pdf,
            'part',
            ocr_mode='always',
            cache_dir=tmp_path / 'cache',
            cancel_event=cancel,
        )
    cancel.clear()
    extract_pdf_dimensions(
        pdf,
        'part',
        ocr_mode='always',
        cache_dir=tmp_path / 'cache',
        cancel_event=cancel,
    )
    assert model.predict.call_count == 1
    assert calls[1][0]['text'] == '1.00 inch'


def test_worker_progress_is_bounded_and_cancel_restores_controls(tmp_path):
    app = app_for(tmp_path / 'panel.dxf', tmp_path / 'part.pdf')
    for name in (
        'status_label',
        'progress',
        'pdf_button',
        'abort_pdf_button',
        'compare_button',
        'assign_button',
        'after',
    ):
        setattr(app, name, Mock())
    app.comparison_running = True
    for index in range(80):
        app.worker_messages.put(('progress', f'page {index}'))
    app.worker_messages.put(('cancelled',))
    app._poll_worker()
    assert app.worker_messages.qsize() == 17
    assert app.comparison_running
    app.status_label.configure.assert_called_with(text='page 63')
    app._poll_worker()
    assert not app.comparison_running and app.pdf_cancel_event is None
    app.abort_pdf_button.configure.assert_called_with(
        state='disabled', text='Abort PDF extraction'
    )
    assert 'canceled' in app.status_label.configure.call_args.kwargs['text']


def test_tile_cache_rejects_corruption_and_distinguishes_pixels(
    tmp_path, monkeypatch
):
    import numpy as np

    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['scan'])
    image = np.zeros((40, 50, 3), dtype=np.uint8)
    image[0] = 255
    cache = tmp_path / 'cache'
    model = ocr_model()

    def tiles(page, callback, dpi, **options):
        callback(image)
        return iter([])

    monkeypatch.setattr('input.pdf_dimensions._ocr_tiles', tiles)
    monkeypatch.setattr('ocr.engine.create_ocr', Mock(return_value=model))
    extract_pdf_dimensions(pdf, 'part', cache_dir=cache)
    target = next((cache / 'ocr-raw-v1').glob('*.json'))
    target.write_text('{broken')
    for page in cache.glob('*/page-*.json'):
        page.unlink()
    extract_pdf_dimensions(pdf, 'part', cache_dir=cache)
    assert model.predict.call_count == 2
    image[1] = 128
    for page in cache.glob('*/page-*.json'):
        page.unlink()
    extract_pdf_dimensions(pdf, 'part', cache_dir=cache)
    assert model.predict.call_count == 3


def test_live_verification_reports_pdf_page_and_cancels_cleanly(
    project_files, tmp_path, monkeypatch
):
    from test_dxf_regression import drawing

    drawing(project_files[3], ['CUTOUT', '.875 DIA.'])
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'state'))
    entered, release = threading.Event(), threading.Event()

    def slow_ocr(*args, **kwargs):
        entered.set()
        assert release.wait(30)
        return []

    monkeypatch.setattr('ocr.engine.create_ocr', Mock())
    monkeypatch.setattr('ocr.engine.run_ocr', slow_ocr)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', Mock(return_value=b'PNG')
    )
    app = PanelPartApp()
    app.withdraw()
    errors = []
    monkeypatch.setattr(
        'desktop_app.messagebox.showerror',
        lambda *args, **kwargs: errors.append(args),
    )
    app.report_callback_exception = lambda *error: errors.append(error)
    try:
        app.panel_path = project_files[3]
        app.part_paths = [project_files[2]]
        app.read_scanned_pdfs.set(True)
        app.start_comparison()
        event = app.pdf_cancel_event
        app.start_comparison()
        assert app.pdf_cancel_event is event
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            app.update()
            # OCR progress arrives after 'Reading PDF'; wait for it so a
            # slow runner does not read the label too early.
            if entered.is_set() and 'OCR section 1/' in app.status_label.cget(
                'text'
            ):
                break
            time.sleep(0.01)
        assert entered.is_set()
        assert 'page 1/' in app.status_label.cget('text')
        assert 'OCR section 1/' in app.status_label.cget('text')
        assert app.abort_pdf_button.cget('text') == 'Cancel verification'
        app.abort_pdf_extraction()
        release.set()
        deadline = time.monotonic() + 30
        while app.comparison_running and time.monotonic() < deadline:
            app.update()
            time.sleep(0.01)
        assert not app.comparison_running
        assert 'canceled' in app.status_label.cget('text')
        assert not app.results and not errors
        assert str(app.compare_button.cget('state')) == 'normal'
    finally:
        release.set()
        app.destroy()


@pytest.fixture
def native_part_extraction(monkeypatch):
    from input.part import extract_part

    def extract(path, number, **options):
        options['ocr_mode'] = 'never'
        return extract_part(path, number, **options)

    monkeypatch.setattr('desktop_app.extract_part', extract)


def test_unchanged_panel_reuses_preparation_and_rendering(
    tmp_path, monkeypatch, native_part_extraction
):
    panel = tmp_path / 'panel.dxf'
    panel.write_bytes(b'panel')
    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['ALL DIMENSIONS IN INCHES\n1.00 DIA.'])
    app = app_for(panel, pdf)
    read = Mock(return_value={})
    render = Mock(return_value=b'PNG')
    monkeypatch.setattr('desktop_app.extract_dxf', read)
    monkeypatch.setattr(
        'desktop_app.extract_detail_measurements', lambda *_: panel_data()
    )
    monkeypatch.setattr('desktop_app.render_drawing_png', render)
    app._run_comparison()
    first, _ = terminal(app)
    assert first[0] == 'done'
    read.side_effect = AssertionError(
        'Unchanged panel must not be parsed again'
    )
    render.reset_mock()
    app._run_comparison()
    second, events = terminal(app)
    assert second[0] == 'done'
    assert read.call_count == 1
    assert not any(
        Path(c.args[0]).suffix == '.dxf' for c in render.call_args_list
    )
    assert first[1] == second[1]
    assert first[3][0]['comparison'] == second[3][0]['comparison']
    assert any('Using prepared panel' in str(e) for e in events)


def test_panel_bytes_invalidate_cache_even_when_metadata_is_unchanged(
    tmp_path, monkeypatch, native_part_extraction
):
    import os

    panel = tmp_path / 'panel.dxf'
    panel.write_bytes(b'panel-A')
    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['ALL DIMENSIONS IN INCHES\n1.00 DIA.'])
    app = app_for(panel, pdf)
    read = Mock(return_value={})
    render = Mock(return_value=b'PNG')
    monkeypatch.setattr('desktop_app.extract_dxf', read)
    monkeypatch.setattr(
        'desktop_app.extract_detail_measurements', lambda *_: panel_data()
    )
    monkeypatch.setattr('desktop_app.render_drawing_png', render)
    app._run_comparison()
    first, _ = terminal(app)
    stat = panel.stat()
    panel.write_bytes(b'panel-B')
    os.utime(panel, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    app._run_comparison()
    second, _ = terminal(app)
    assert first[0] == second[0] == 'done'
    assert read.call_count == 2
    assert (
        len(
            [
                c
                for c in render.call_args_list
                if Path(c.args[0]).suffix == '.dxf'
            ]
        )
        == 2
    )
    assert len(app._verification_panels) == 1
    assert all(
        key[1] == second[1]['sources'][0]['sha256']
        for key in app._verification_panels
    )


def test_manual_panel_edits_are_applied_after_cached_source_preparation(
    tmp_path, monkeypatch, native_part_extraction
):
    from input.pdf_dimensions import file_digest

    panel = tmp_path / 'panel.dxf'
    panel.write_bytes(b'panel')
    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['ALL DIMENSIONS IN INCHES\n1.00 DIA.'])
    app = app_for(panel, pdf)
    monkeypatch.setattr('desktop_app.extract_dxf', lambda *_: {})
    monkeypatch.setattr(
        'desktop_app.extract_detail_measurements', lambda *_: panel_data()
    )
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    first, _ = terminal(app)
    details = deepcopy(first[1]['details'])
    details['DETAIL A']['measurements'][0]['value'] = 2
    app._manual_snapshots = {
        'panel': dict(sha256=file_digest(panel), details=details),
        'parts': {},
    }
    app._run_comparison()
    second, _ = terminal(app)
    assert second[0] == 'done'
    assert second[1]['details']['DETAIL A']['measurements'][0]['value'] == 2
    assert (
        next(iter(app._verification_panels.values()))['details']['DETAIL A'][
            'measurements'
        ][0]['value']
        == 1
    )


def test_panel_changed_during_render_does_not_commit_preview_cache(
    tmp_path, monkeypatch, native_part_extraction
):
    panel = tmp_path / 'panel.dxf'
    panel.write_bytes(b'panel')
    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['ALL DIMENSIONS IN INCHES\n1.00 DIA.'])
    app = app_for(panel, pdf)
    monkeypatch.setattr('desktop_app.extract_dxf', lambda *_: {})
    monkeypatch.setattr(
        'desktop_app.extract_detail_measurements', lambda *_: panel_data()
    )

    def render(path, *args, **kwargs):
        if Path(path) == panel:
            panel.write_bytes(b'changed panel')
        return b'PNG'

    monkeypatch.setattr('desktop_app.render_drawing_png', render)
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'fatal' and 'changed' in done[1]
    assert not app.__dict__.get('_verification_previews')
    assert not app.__dict__.get('_verification_panels')


def test_difference_indexes_values_once_and_preserves_evidence():
    from collections import Counter
    from comparison.detail_part import _difference, measurement_key

    items = [
        dict(
            category='diameter',
            value=i + 1,
            unit='mm',
            display_value=f'{i + 1} mm',
        )
        for i in range(400)
    ]
    duplicate = dict(items[0], display_value='alternate display')
    invalid = dict(items[0], value=float('nan'))
    sources = [items[0], duplicate, invalid] + items[1:]
    candidates = [items[0], duplicate, invalid] + items[1:]
    counts = Counter({measurement_key(item): 1 for item in items})
    counts[measurement_key(items[0])] = 2
    with patch(
        'comparison.detail_part.measurement_key', wraps=measurement_key
    ) as key:
        rows = _difference(counts, Counter(), sources, candidates)
    assert len(rows) == 400
    assert key.call_count == len(sources) + len(candidates)
    first = next(row for row in rows if row['key'][1] == 1)
    assert first['display_value'] == '1 mm'
    assert first['count'] == 2
    assert first['candidates'] == [items[0], duplicate]
    assert first['candidates'][0] is items[0]
    with patch('comparison.detail_part.measurement_key') as key:
        assert _difference(counts, counts, sources, candidates) == []
    key.assert_not_called()


def test_pending_native_cache_is_fast_but_does_not_skip_requested_ocr(tmp_path, monkeypatch):
    from input import pdf_dimensions
    pdf = tmp_path / 'pending.pdf'
    make_pdf(pdf,['ALL DIMENSIONS IN INCHES\n.875 DIA.'])
    cache=tmp_path/'cache'
    first=extract_pdf_dimensions(pdf,'PART',ocr_mode='cached',cache_dir=cache)
    assert pdf_dimensions.page_needs_ocr(first['pages'][0])
    with patch('input.pdf_dimensions._native',side_effect=AssertionError('Native evidence must be reused')):
        again=extract_pdf_dimensions(pdf,'PART',ocr_mode='cached',cache_dir=cache)
    assert again['pages'][0]['cache_hit']
    assert again['unresolved_dimensions']==first['unresolved_dimensions']
    assert pdf_dimensions.page_needs_ocr(again['pages'][0])
    assert not again['coverage_confirmed']
    calls=[]
    def tiles(page,recognize,dpi,**options):
        calls.append(page.number)
        return iter([])
    monkeypatch.setattr(pdf_dimensions,'_ocr_tiles',tiles)
    upgraded=extract_pdf_dimensions(pdf,'PART',ocr_mode='auto',cache_dir=cache)
    assert calls==[0]
    assert upgraded['pages'][0]['ocr_attempted']
    assert not upgraded['coverage_confirmed']
    pdf.write_bytes(pdf.read_bytes()+b'\n% content changed\n')
    with patch('input.pdf_dimensions._native',wraps=pdf_dimensions._native) as native:
        extract_pdf_dimensions(pdf,'PART',ocr_mode='cached',cache_dir=cache)
    assert native.call_count==1


def test_code_edits_reuse_saved_ocr_and_rerun_everything_after_the_model(
    tmp_path, monkeypatch
):
    import numpy as np
    from comparison import bom_check_cache
    import ocr.engine

    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['scan'])
    image = np.zeros((40, 50, 3), dtype=np.uint8)
    model = ocr_model('1.00 inch', score=0.5)
    factory = Mock(return_value=model)
    seen = []

    def tiles(page, callback, dpi, **options):
        seen.append(callback(image))
        return iter([])

    monkeypatch.setattr('input.pdf_dimensions._ocr_tiles', tiles)
    monkeypatch.setattr('ocr.engine.create_ocr', factory)
    cache = tmp_path / 'cache'
    extract_pdf_dimensions(pdf, 'part', cache_dir=cache)
    assert seen[-1][0]['text'] == '1.00 inch'
    # Any code edit changes the page-cache fingerprint...
    monkeypatch.setattr(
        'comparison.bom_check_cache.rules_fingerprint', lambda kind: 'f' * 64
    )
    # ...including a parser edit with a visible effect,
    monkeypatch.setattr(ocr.engine, 'clean_text', str.upper)
    extract_pdf_dimensions(pdf, 'part', cache_dir=cache)
    assert len(list(cache.glob('*-v8-auto-300-*'))) == 2  # page re-read
    assert seen[-1][0]['text'] == '1.00 INCH'  # new parsing applied
    # ...and a stricter confidence floor in the OCR call.
    real = ocr.engine.run_ocr
    monkeypatch.setattr(
        ocr.engine, 'run_ocr', lambda m, i, min_confidence=0: real(m, i, 0.9)
    )
    for page in cache.glob('*/page-*.json'):
        page.unlink()
    extract_pdf_dimensions(pdf, 'part', cache_dir=cache)
    assert seen[-1] == []  # the 0.5 reading is now filtered out
    assert model.predict.call_count == 1  # OCR itself never re-ran
    assert factory.call_count == 1  # nor was the model loaded again


def test_new_ocr_model_settings_do_not_reuse_saved_ocr(tmp_path, monkeypatch):
    import numpy as np
    import ocr.cache
    import ocr.engine

    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['scan'])
    image = np.zeros((40, 50, 3), dtype=np.uint8)
    model = ocr_model('1.00 inch')

    def tiles(page, callback, dpi, **options):
        callback(image)
        return iter([])

    monkeypatch.setattr('input.pdf_dimensions._ocr_tiles', tiles)
    monkeypatch.setattr('ocr.engine.create_ocr', Mock(return_value=model))
    cache = tmp_path / 'cache'
    extract_pdf_dimensions(pdf, 'part', cache_dir=cache)
    ocr.cache.ocr_identity.cache_clear()
    monkeypatch.setattr(
        ocr.engine, 'OCR_SETTINGS', dict(ocr.engine.OCR_SETTINGS, lang='ch')
    )
    try:
        for page in cache.glob('*/page-*.json'):
            page.unlink()
        extract_pdf_dimensions(pdf, 'part', cache_dir=cache)
    finally:
        ocr.cache.ocr_identity.cache_clear()
    assert model.predict.call_count == 2
