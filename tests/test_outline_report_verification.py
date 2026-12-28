"""Verification preserves the selected outline report and its review boundaries."""

from pathlib import Path
from unittest.mock import Mock
import tkinter as tk  # Use the shared Tcl lifecycle in tests/conftest.py.

import pymupdf
import pytest

from comparison.all_parts import collect_parts, export_parts_bundle
from comparison.report_verification import _model_pages, report_jobs, report_result_status
from desktop_app import PanelPartApp
from input.pdf_dimensions import file_digest
from test_bom_pdf_inventory import make_bom, make_pdf
from test_dxf_regression import drawing
from test_report_verification import report, rewrite_report
from test_verification_speed import app_for, terminal
from input.part import extract_part


@pytest.mark.parametrize('manual', [False, True])
def test_dimension_pages_are_kept_without_overriding_manual_scope(
    tmp_path, manual
):
    pdf = tmp_path / 'mounting.pdf'
    make_pdf(pdf, ['Cover', 'Model identity', 'PANEL CUTOUT 12 mm'])
    candidate = dict(pages_hint=[2], dimension_pages=[3], manual=manual)
    assert _model_pages(candidate, pdf) == ([2] if manual else [2, 3])


def test_jobs_preserve_np_tags_and_known_nondimensional_reference_paths(
    report, tmp_path
):
    path, _, pdf, _ = report

    def tags(manifest):
        manifest['records'][0]['outline_tags'] = ['NP5', 'NP8']
        manifest['records'][0]['candidates'][0][
            'dimension_review_required'
        ] = True

    source = rewrite_report(path, tmp_path / 'np-report.pdf', tags)
    jobs = report_jobs(source, tmp_path / 'imported')
    assert jobs[0]['report_row']['outline_tags'] == ['NP5', 'NP8']
    assert jobs[0]['path'] == str(pdf)
    assert jobs[0]['report_status'] == 'NO DIMENSIONED PDF'
    scanned = report_jobs(source, tmp_path / 'scanned', read_scanned=True)
    assert not scanned[0].get('error')
    assert scanned[0]['report_row']['reference_review_required']


def test_invalid_np_tags_are_rejected(report, tmp_path):
    source = rewrite_report(
        report[0],
        tmp_path / 'invalid.pdf',
        lambda m: m['records'][0].update(outline_tags='NP8'),
    )
    with pytest.raises(ValueError, match='outline tags'):
        report_jobs(source, tmp_path / 'imported')


@pytest.mark.parametrize('outline_only', [False, True])
def test_outline_scope_does_not_claim_intentional_source_omissions_are_errors(
    report, tmp_path, outline_only
):
    def scope(manifest):
        manifest['sources'].append(
            dict(manifest['sources'][0], path='outline.pdf', sha256='a' * 64)
        )
        if outline_only:
            manifest['search_scope'] = dict(kind='outline')

    source = rewrite_report(report[0], tmp_path / 'scope.pdf', scope)
    jobs = report_jobs(source, tmp_path / 'imported')
    assert len(jobs) == 5
    assert (
        bool(jobs[0]['report_row'].get('unrepresented_sources')) != outline_only
    )


@pytest.fixture
def engineering_copy(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    pdf = tmp_path / 'engineering-copy.pdf'
    make_pdf(pdf, ['ALL DIMENSIONS IN INCHES\n.875 DIA.'])
    result = collect_parts(bom)
    database = tmp_path / 'database'
    database.mkdir()
    result['report_roots'] = [str(database)]
    row = result['records'][0]
    row['candidates'] = [
        dict(
            path=str(pdf),
            pages_hint=[1],
            manual=True,
            content_sha256=file_digest(pdf),
            identity_in_content=True,
            part_document=True,
            reference_only=True,
            catalogue_link=dict(
                path=str(pdf),
                part_number=row['bom']['part_number'],
                manufacturer_info=row['bom']['manufacturer_info'],
                review_note='Engineering copy; model and mounting still require review.',
            ),
        )
    ]
    source = tmp_path / 'report.pdf'
    export_parts_bundle(result, source)
    return source, pdf


def test_verification_accepts_the_same_explicit_engineering_copy_as_export(
    engineering_copy, tmp_path
):
    source, pdf = engineering_copy
    job = report_jobs(
        source, tmp_path / 'imported', model_pages=True, read_scanned=True
    )[0]
    assert not job.get('error')
    assert job['path'] == str(pdf)
    assert job['spec']['pages'] == [1]
    assert job['spec']['sha256'] == file_digest(pdf)
    assert job['report_row']['reference_review_required']


@pytest.mark.parametrize('invalid', ['model', 'changed', 'downloads'])
def test_engineering_copy_still_requires_identity_path_and_hash_validation(
    engineering_copy, tmp_path, invalid
):
    source, pdf = engineering_copy

    def change(manifest):
        candidate = manifest['records'][0]['candidates'][0]
        if invalid == 'model':
            candidate['catalogue_link'][
                'manufacturer_info'
            ] = 'Wrong vendor - XX999'
        elif invalid == 'downloads':
            download = tmp_path / 'Downloads' / 'drawing.pdf'
            download.parent.mkdir()
            download.write_bytes(pdf.read_bytes())
            candidate.update(path=str(download), content_path=str(download))
            candidate['catalogue_link']['path'] = str(download)

    if invalid == 'changed':
        with pdf.open('ab') as stream:
            stream.write(b'changed')
    source = rewrite_report(source, tmp_path / 'invalid.pdf', change)
    job = report_jobs(source, tmp_path / 'imported', read_scanned=True)[0]
    assert job.get('error')


@pytest.mark.parametrize(
    'detail, expected',
    [
        ({}, 'VALUES MATCH'),
        ({'pending_review': {'measurements': [1]}}, 'VALUES MATCH / REVIEW'),
        ({'extra_in_part': {'measurements': [1]}}, 'VALUES MATCH / REVIEW'),
        ({'uncompared_sizes': [1]}, 'VALUES MATCH / REVIEW'),
    ],
)
def test_unconfirmed_reference_asks_for_review_only_with_something_to_see(
    detail, expected
):
    result = dict(
        error=None,
        report_row=dict(reference_review_required=True),
        part=dict(measurements=[dict(value=0.875)]),
        comparison=dict(
            results={'DETAIL A': dict(requirements_satisfied=True, **detail)}
        ),
    )
    assert report_result_status(result, 'DETAIL A') == expected


def test_excluded_bom_model_is_a_source_conflict_not_missing_dimensions():
    result = dict(
        error=None,
        report_row=dict(
            verification_excluded_reason='Issued material list specifies a different model.'
        ),
        part={},
        comparison={},
    )
    assert report_result_status(result) == 'SOURCE CONFLICT'


def test_unconfirmed_type_reference_keeps_native_values_without_automatic_ocr(
    report, tmp_path, monkeypatch
):
    def generic(manifest):
        manifest['records'][0]['candidates'][0].update(
            lookup_kind='type_reference', identity_in_content=False
        )

    source = rewrite_report(report[0], tmp_path / 'generic.pdf', generic)
    panel = tmp_path / 'panel.dxf'
    drawing(panel, ['.875 DIA.'])
    app = app_for(panel, report[2])
    app.verification_report_path = source
    app._verification_read_scans = True
    modes = []

    def read(path, number, **options):
        modes.append((number, options.pop('ocr_mode')))
        part = extract_part(path, number, ocr_mode='never', **options)
        part['pages'] = [dict(needs_ocr=True, ocr_attempted=False)]
        return part

    monkeypatch.setattr('desktop_app.extract_part', read)
    monkeypatch.setattr(
        'desktop_app.render_drawing_png', lambda *a, **k: b'PNG'
    )
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done'
    assert ('W-100', 'auto') not in modes
    assert report_result_status(done[3][0]).startswith('MODEL REVIEW')
    assert any(
        m.get('value') == 0.875
        for section in ('measurements', 'unresolved_dimensions')
        for m in done[3][0]['part'].get(section, [])
    )


def test_selected_report_enables_targeted_scan_reading_without_file_dialogs(
    report, tmp_path, monkeypatch
):
    panel = tmp_path / 'panel.dxf'
    drawing(panel)
    app = PanelPartApp()
    app.withdraw()
    try:
        monkeypatch.setattr(
            'desktop_app.filedialog.askopenfilename',
            Mock(
                side_effect=AssertionError(
                    'Provided paths must not reopen a dialog'
                )
            ),
        )
        monkeypatch.setattr(
            'desktop_app.filedialog.askopenfilenames',
            Mock(
                side_effect=AssertionError(
                    'Provided paths must not reopen a dialog'
                )
            ),
        )
        app.start_comparison = Mock()
        app.choose_panel([panel])
        app.import_verification_report(report[0])
        assert app.verification_report_path == report[0]
        assert app.panel_path == panel
        assert app.fast_report_pages.get() and app.read_scanned_pdfs.get()
        app.start_comparison.assert_called_once()
    finally:
        app.destroy()
