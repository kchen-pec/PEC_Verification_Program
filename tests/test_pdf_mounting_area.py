"""Mounting scopes constrain evidence without approving identity or placement."""

from copy import deepcopy
import json
from pathlib import Path
import threading
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
import pytest

from desktop_app import PanelPartApp
from input.pdf_dimensions import extract_pdf_dimensions, file_digest, PdfExtractionCancelled
from input.pdf_mounting import load_area, part_identity, save_area, suggest_area, validate_area
from mounting_area_ui import MountingAreaDialog
from test_dxf_regression import drawing
from test_report_verification import report, rewrite_report
from test_verification_speed import app_for, terminal

AREA = dict(page=1, bbox=[25, 35, 245, 155], unit=None)


@pytest.fixture
def mounting_pdf(tmp_path):
    path = tmp_path / 'mounting.pdf'
    with pymupdf.open() as document:
        page = document.new_page(width=400, height=300)
        page.insert_text((45, 55), 'MOUNTING DIMENSIONS', fontsize=10)
        page.insert_text((45, 80), 'ALL DIMENSIONS IN INCHES', fontsize=10)
        page.insert_text((45, 105), '2X .875 DIA.', fontsize=10)
        page.insert_text((45, 130), '1.250', fontsize=10)
        page.insert_text((270, 250), '999.000 inch', fontsize=10)
        document.new_page(width=400, height=300).insert_text(
            (30, 50), '888.000 inch'
        )
        document.save(path)
    return path


@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_native_scope_keeps_hole_counts_source_coordinates_and_omissions(
    mounting_pdf, rotation
):
    path = mounting_pdf.with_name('rotated.pdf')
    with pymupdf.open(mounting_pdf) as doc:
        doc[0].set_rotation(rotation)
        doc.save(path)
    before = file_digest(path)
    part = extract_pdf_dimensions(
        path, 'W-100', ocr_mode='never', mounting_area=AREA
    )
    values = part['unresolved_dimensions']
    assert {(v['value'], v['unit'], v['quantity']) for v in values} == {
        (0.875, 'inch', 2),
        (1.25, 'inch', 1),
    }
    assert all(not v['verified'] and v['status'] == 'REVIEW' for v in values)
    assert part['selected_pages'] == [1] and part['omitted_pages'] == [2]
    assert part['mounting_area'] == AREA and not part['coverage_confirmed']
    assert part['pages'][0]['rotation'] == rotation
    assert any(
        '999' in i['text'] for i in part['pages'][0]['excluded_native_text']
    )
    assert all(
        pymupdf.Rect(AREA['bbox']).contains(pymupdf.Rect(v['source']['bbox']))
        for v in values
    )
    assert file_digest(path) == before


@pytest.mark.parametrize(
    'area',
    [
        dict(page=True, bbox=[0, 0, 50, 50]),
        dict(page=0, bbox=[0, 0, 50, 50]),
        dict(page=1, bbox=[0, 0, float('nan'), 50]),
        dict(page=1, bbox=[0, 0, float('inf'), 50]),
        dict(page=1, bbox=[-1, 0, 50, 50]),
        dict(page=1, bbox=[0, 0, 0, 50]),
        dict(page=1, bbox=[0, 0, 100, 50], unit='metres'),
        dict(page=1, bbox=[0, 0, 401, 50]),
        dict(page=1, bbox=[0, 0, 100, 301]),
        dict(page=3, bbox=[0, 0, 100, 50]),
    ],
)
def test_invalid_or_outside_scopes_are_rejected(mounting_pdf, area):
    with pytest.raises(ValueError):
        extract_pdf_dimensions(
            mounting_pdf, 'W-100', ocr_mode='never', mounting_area=area
        )


def test_area_cannot_override_explicit_page_exclusion(mounting_pdf):
    with pytest.raises(ValueError, match='not in the selected'):
        extract_pdf_dimensions(
            mounting_pdf,
            'W-100',
            pages=[2],
            ocr_mode='never',
            mounting_area=AREA,
        )


def test_ocr_only_renders_the_selected_area_and_preserves_uncertainty(tmp_path):
    path = tmp_path / 'scan.pdf'
    with pymupdf.open() as doc:
        doc.new_page(width=500, height=700)
        doc.save(path)
    recognize = Mock(
        return_value=[
            dict(
                text='22.0 mm',
                confidence=0.4,
                bbox=dict(x0=10, y0=10, x1=70, y1=30),
            )
        ]
    )
    full = Mock(return_value=[])
    extract_pdf_dimensions(path, 'W-100', ocr_mode='always', recognize=full)
    area = dict(page=1, bbox=[300, 450, 450, 600])
    part = extract_pdf_dimensions(
        path,
        'W-100',
        ocr_mode='always',
        recognize=recognize,
        mounting_area=area,
    )
    assert full.call_count == 12 and recognize.call_count == 3
    assert (
        max(max(call.args[0].shape[:2]) for call in recognize.call_args_list)
        <= 626
    )
    assert part['unresolved_dimensions'] and not part['measurements']
    assert all(
        'Low OCR confidence' in v['review_reasons']
        for v in part['unresolved_dimensions']
    )
    assert all(
        pymupdf.Rect(area['bbox']).contains(pymupdf.Rect(v['source']['bbox']))
        for v in part['unresolved_dimensions']
    )


def test_crop_cache_is_separate_from_full_page_and_other_crops(
    tmp_path, monkeypatch
):
    path = tmp_path / 'scan.pdf'
    with pymupdf.open() as doc:
        doc.new_page(width=400, height=300)
        doc.save(path)
    calls = []

    def tiles(page, recognize, dpi, **options):
        box = options.get('region', page.rect)
        calls.append(list(box))
        yield dict(
            text='22.0 mm',
            confidence=0.99,
            method='ocr_0',
            bbox=[box[0] + 5, box[1] + 5, box[0] + 65, box[1] + 20],
        )

    monkeypatch.setattr('input.pdf_dimensions._ocr_tiles', tiles)
    monkeypatch.setattr(
        'comparison.bom_check_cache.rules_fingerprint', lambda _: 'test-rules'
    )
    cache = tmp_path / 'cache'
    extract_pdf_dimensions(path, 'W-100', cache_dir=cache)
    first = extract_pdf_dimensions(
        path, 'W-100', cache_dir=cache, mounting_area=AREA
    )
    second = extract_pdf_dimensions(
        path, 'W-100', cache_dir=cache, ocr_mode='cached', mounting_area=AREA
    )
    assert len(calls) == 2
    assert second['pages'][0]['cache_hit']
    assert first['unresolved_dimensions'] == second['unresolved_dimensions']
    changed = dict(AREA, bbox=[30, 40, 250, 160])
    extract_pdf_dimensions(
        path, 'W-100', cache_dir=cache, mounting_area=changed
    )
    assert len(calls) == 3 and calls[-1] == changed['bbox']
    # Unit decisions and extraction rules are part of the scope cache key.
    extract_pdf_dimensions(
        path, 'W-100', cache_dir=cache, mounting_area=dict(AREA, unit='inch')
    )
    assert len(calls) == 4
    monkeypatch.setattr(
        'comparison.bom_check_cache.rules_fingerprint', lambda _: 'new-rules'
    )
    extract_pdf_dimensions(path, 'W-100', cache_dir=cache, mounting_area=AREA)
    assert len(calls) == 5


def test_selected_units_survive_cache_but_do_not_override_explicit_units(
    mounting_pdf, tmp_path
):
    area = dict(page=1, bbox=[25, 110, 245, 145], unit='mm')
    first = extract_pdf_dimensions(
        mounting_pdf,
        'W-100',
        ocr_mode='never',
        cache_dir=tmp_path / 'cache',
        mounting_area=area,
    )
    second = extract_pdf_dimensions(
        mounting_pdf,
        'W-100',
        ocr_mode='never',
        cache_dir=tmp_path / 'cache',
        mounting_area=area,
    )
    assert first['unresolved_dimensions'][0]['unit'] == 'mm'
    assert second['unresolved_dimensions'] == first['unresolved_dimensions']
    explicit = extract_pdf_dimensions(
        mounting_pdf,
        'W-100',
        ocr_mode='never',
        mounting_area=dict(page=1, bbox=[260, 230, 399, 270], unit='mm'),
    )
    assert explicit['unresolved_dimensions'][0]['unit'] == 'inch'


def test_cancelled_scope_does_not_create_completed_page_cache(
    mounting_pdf, tmp_path
):
    cancel = threading.Event()
    cancel.set()
    cache = tmp_path / 'cache'
    with pytest.raises(PdfExtractionCancelled):
        extract_pdf_dimensions(
            mounting_pdf,
            'W-100',
            cache_dir=cache,
            cancel_event=cancel,
            mounting_area=AREA,
        )
    assert not list(cache.rglob('page-*.json'))


def test_saved_scope_requires_same_pdf_and_exact_part_identity(
    mounting_pdf, tmp_path
):
    digest = file_digest(mounting_pdf)
    identity = dict(part_number='W-100', manufacturer_info='ABB - CL-100G')
    directory = tmp_path / 'scopes'
    save_area(digest, identity, AREA, directory)
    assert load_area(digest, identity, directory) == AREA
    assert load_area('a' * 64, identity, directory) is None
    assert (
        load_area(
            digest, dict(identity, manufacturer_info='ABB - CL-100R'), directory
        )
        is None
    )
    assert (
        load_area(digest, dict(identity, part_number='W-101'), directory)
        is None
    )
    path = next(directory.glob('*.json'))
    saved = json.loads(path.read_text())
    path.write_text(json.dumps(dict(saved, sha256='b' * 64)))
    assert load_area(digest, identity, directory) is None
    path.write_text('{broken')
    assert load_area(digest, identity, directory) is None
    save_area(digest, identity, None, directory)
    assert load_area(digest, identity, directory) is None


def test_suggestion_is_bounded_and_refuses_multiple_model_diagrams():
    label = dict(text='PANEL CUTOUT', bbox=[20, 20, 100, 40])
    box = suggest_area([label, label], 400, 300)
    assert box and box[0] == box[1] == 0 and box[2] <= 400 and box[3] <= 300
    assert (
        suggest_area(
            [label, dict(text='DRILLING PLAN', bbox=[250, 150, 350, 170])],
            400,
            300,
        )
        is None
    )
    assert (
        suggest_area(
            [dict(text='ALL DIMENSIONS IN MM', bbox=[20, 20, 100, 40])],
            400,
            300,
        )
        is None
    )


def test_report_worker_keeps_shared_references_and_crop_scope_separate(
    report, tmp_path, monkeypatch
):
    from comparison.report_verification import report_result_status

    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, report[2])
    app.verification_report_path = report[0]
    row = report[3]['records'][0]
    area = dict(page=1, bbox=[0, 0, 300, 160], unit=None)
    save_area(file_digest(report[2]), part_identity(row), area)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done', done
    result, peer = done[3][0], done[3][4]
    assert result['part']['mounting_area'] == area
    assert 'mounting_area' not in peer['part']
    assert result['comparison']['mounting_area'] == area
    assert result['comparison']['page_selection'] == 'reviewed mounting area'
    assert result['report_row']['reference_review_required']
    assert report_result_status(result) == 'VALUES MATCH / REVIEW'
    assert not any(
        c.get('geometry_verified')
        for c in result['comparison']['results'].values()
    )
    assert len(done[3]) == 5 and done[3][2]['error']


def test_editor_selection_tracks_zoom_pan_reverse_drag_and_cancel(mounting_pdf):
    root = tk.Tk()
    part = extract_pdf_dimensions(mounting_pdf, 'W-100', ocr_mode='never')
    result = dict(path=str(mounting_pdf), part=part)
    apply = Mock()
    dialog = MountingAreaDialog(root, result, None, apply)
    try:
        root.update()
        assert dialog.box is not None
        view = dialog.preview
        view.zoom_by(3)
        view.canvas.xview_moveto(0.1)
        view.canvas.yview_moveto(0.1)
        a, b = SimpleNamespace(x=70, y=60), SimpleNamespace(x=170, y=140)
        ax, ay = dialog._point(a)
        bx, by = dialog._point(b)
        dialog._select_start(b)
        dialog._select_drag(a)
        dialog._select_end(a)
        assert dialog.box == pytest.approx(
            [ax * 400, ay * 300, bx * 400, by * 300]
        )
        dialog.unit.set('mm')
        dialog._save()
        assert apply.call_args.args[0]['bbox'] == pytest.approx(dialog.box)
        assert apply.call_args.args[0]['unit'] == 'mm'
        apply.reset_mock()
        cancelled = MountingAreaDialog(root, result, AREA, apply)
        cancelled.destroy()
        apply.assert_not_called()
    finally:
        if dialog.winfo_exists():
            dialog.destroy()
        root.destroy()


def test_apply_area_preserves_other_page_reviews_and_rejects_stale_sources(
    mounting_pdf,
):
    part = extract_pdf_dimensions(mounting_pdf, 'W-100', ocr_mode='never')
    row = dict(
        id='1', bom=dict(part_number='W-100', manufacturer_info='MODEL A')
    )
    result = dict(
        path=str(mounting_pdf),
        part=part,
        report_row=row,
        report_sha256='report',
    )
    app = object.__new__(PanelPartApp)
    app.results = [result]
    app.start_comparison = Mock()
    app.read_scanned_pdfs = Mock()
    key = ('report', '1', str(mounting_pdf), part['source']['sha256'])
    app._pdf_page_selections = {key: [1, 2], ('other',): [2]}
    app._apply_mounting_area(result, AREA)
    assert load_area(part['source']['sha256'], part_identity(row)) == AREA
    assert app._pdf_page_selections == {('other',): [2]}
    app.start_comparison.assert_called_once()
    app.read_scanned_pdfs.set.assert_called_once_with(True)
    app._apply_mounting_area(result, None)
    assert load_area(part['source']['sha256'], part_identity(row)) is None
    with mounting_pdf.open('ab') as stream:
        stream.write(b'changed')
    with pytest.raises(ValueError, match='PDF changed'):
        app._apply_mounting_area(result, AREA)


def test_below_diagram_label_suggests_nearby_dimensions_without_title_block():
    items = [
        dict(text='PANEL DRILLING', bbox=[400, 900, 500, 910]),
        dict(text='1.09', bbox=[410, 800, 430, 810]),
        dict(text='0.88', bbox=[470, 840, 490, 850]),
        dict(text='DWG 999999', bbox=[610, 950, 700, 970]),
    ]
    box = suggest_area(items, 800, 1200)
    assert box and pymupdf.Rect(box).contains(pymupdf.Rect(items[1]['bbox']))
    assert not pymupdf.Rect(box).intersects(pymupdf.Rect(items[-1]['bbox']))


@pytest.mark.parametrize('excluded', [False, True])
def test_mounting_area_never_resolves_model_or_source_conflicts(
    report, tmp_path, monkeypatch, excluded
):
    from comparison.report_verification import report_result_status

    def conflict(manifest):
        row = manifest['records'][0]
        row['candidates'][0].update(
            identity_in_content=False, lookup_kind='type_reference'
        )
        if excluded:
            row['verification_excluded_reason'] = (
                'Issued source specifies a different model.'
            )

    source = rewrite_report(report[0], tmp_path / 'conflict.pdf', conflict)
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, report[2])
    app.verification_report_path = source
    save_area(
        file_digest(report[2]),
        part_identity(report[3]['records'][0]),
        dict(page=1, bbox=[0, 0, 300, 160]),
    )
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done'
    assert report_result_status(done[3][0]).startswith(
        'SOURCE CONFLICT' if excluded else 'MODEL REVIEW'
    )
    assert not any(
        c.get('geometry_verified')
        for c in done[3][0]['comparison']['results'].values()
    )


def test_dialog_opens_on_the_page_with_the_mounting_label(tmp_path):
    from mounting_area_ui import _labelled_page

    path = tmp_path / 'catalogue.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), 'Pilot lights product photo 29 1.14')
        page = doc.new_page()
        page.insert_text((72, 72), 'Drilling plan')
        page.insert_text((72, 120), '22.3 mm')
        doc.save(path)
    result = {'path': str(path), 'part': {'selected_pages': [1, 2]}}
    assert _labelled_page(result) == 2
    assert _labelled_page(dict(result, path=str(tmp_path / 'missing.pdf'))) == 1


def test_dialog_page_defaults_when_no_pages_are_selected(tmp_path):
    from mounting_area_ui import _labelled_page

    assert _labelled_page({'path': str(tmp_path / 'x.pdf'), 'part': {}}) == 1
