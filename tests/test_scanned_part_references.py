"""Scanned internal drawings are reviewable references, never model approval."""

from pathlib import Path
from unittest.mock import Mock
import pymupdf
import pytest

from comparison.all_parts import find_all_parts, inspect_references, reference_choices, review_status, export_parts_bundle, import_parts_pdf
from comparison.pdf_choices import recommended_pdf, part_reference
from input.pdf_dimensions import file_digest
from input.pdf_model_ocr import model_field_text
from test_bom_pdf_inventory import make_bom, make_pdf
from test_pdf_accuracy_memory import scanned_pdf


@pytest.fixture
def library(tmp_path, monkeypatch):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    root = tmp_path / 'Master File'
    nested = root / '73-253-XXX DRAWINGS' / 'another level'
    nested.mkdir(parents=True)
    pdf = nested / 'W-100 Rev 02 control switch.pdf'
    scanned_pdf(pdf)
    recognize = Mock(
        return_value=[
            {'text': 'DRAWING NO: W-100\nABB CL-100R', 'confidence': 0.99}
        ]
    )
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr('ocr.engine.run_ocr', recognize)
    return (
        bom,
        root,
        pdf,
        recognize,
        dict(cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index'),
    )


def test_nested_master_scan_is_available_in_review_and_repeat_avoids_ocr(
    library, tmp_path
):
    bom, root, pdf, recognize, options = library
    result = find_all_parts(bom, [root], **options)
    record = result['records'][0]
    candidate = reference_choices(record)[0]
    assert candidate['path'] == str(pdf)
    assert candidate['evidence'] == 'OCR model field'
    assert candidate['identity_in_content'] is False
    assert candidate['comparison_eligible'] is False
    assert part_reference(candidate, record['bom'])
    assert not recommended_pdf(candidate)
    assert review_status(record) == 'Needs review'
    assert recognize.call_count == 2
    recognize.reset_mock()
    repeated = find_all_parts(bom, [root], **options)
    assert repeated['reused_lookups'] == 1
    assert reference_choices(repeated['records'][0])
    recognize.assert_not_called()
    target = tmp_path / 'linked.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        assert document.embfile_names() == ['PEC All Parts.json']
        assert any(page.get_links() for page in document)
    imported = import_parts_pdf(target, tmp_path / 'import')
    assert len(imported['records']) == len(result['records'])
    restored = imported['records'][0]
    assert reference_choices(restored)[0]['path'] == str(pdf)
    assert restored['candidates'][0]['dimension_review_required']
    assert restored['candidates'][0]['comparison_eligible'] is False
    assert review_status(restored) == 'Needs review'
    assert restored['report_skip_reason'] == ''
    assert reference_choices(record) == [candidate]


@pytest.mark.parametrize(
    'text',
    [
        'ABB CL-999X',
        'INVENTORY\nW-100 ABB CL-100R',
        'ASSEMBLY\nMODEL: ASM-200\nPARTS LIST\nW-100 ABB CL-100R',
    ],
)
def test_wrong_models_and_project_scans_remain_unresolved(library, text):
    bom, root, _, recognize, options = library
    recognize.return_value = [{'text': text, 'confidence': 0.99}]
    result = find_all_parts(bom, [root], **options)
    assert not reference_choices(result['records'][0])
    assert not any(
        c.get('comparison_eligible') for c in result['records'][0]['candidates']
    )


def test_changed_pdf_cannot_reuse_previous_ocr_identity(library):
    bom, root, pdf, recognize, options = library
    assert reference_choices(
        find_all_parts(bom, [root], **options)['records'][0]
    )
    with pdf.open('ab') as stream:
        stream.write(b'new revision')
    recognize.return_value = [
        {'text': 'Different component CL-999X', 'confidence': 0.99}
    ]
    result = find_all_parts(bom, [root], **options)
    assert not reference_choices(result['records'][0])
    assert recognize.call_count == 4


def test_ocr_failure_keeps_native_results_and_is_reported(library):
    bom, root, _, recognize, options = library
    make_bom(bom, [('W-100', 'ABB - CL-100R'), ('W-200', 'ABB - CL-200G')])
    make_pdf(root / 'W-200.pdf', ['ABB CL-200G'])
    recognize.side_effect = RuntimeError('OCR engine unavailable')
    result = find_all_parts(bom, [root], **options)
    assert not reference_choices(result['records'][0])
    assert reference_choices(result['records'][1])
    assert any('Selective model OCR unavailable' in e for e in result['errors'])


def test_readable_native_pdf_does_not_start_ocr(library):
    bom, root, pdf, recognize, options = library
    pdf.unlink()
    make_pdf(pdf, ['W-100 ABB CL-100R'])
    result = find_all_parts(bom, [root], **options)
    assert reference_choices(result['records'][0])
    recognize.assert_not_called()


def test_ocr_is_limited_to_two_exact_filename_matches(library, monkeypatch):
    bom, root, pdf, _, options = library
    paths = [
        pdf,
        root / 'W-100 rev03.pdf',
        root / 'W-100 rev04.pdf',
        root / 'W-1000.pdf',
    ]
    for path in paths[1:]:
        scanned_pdf(path)
    read = Mock(
        return_value=[
            dict(page=1, region=[0, 0, 100, 100], text='W-100 ABB CL-100R')
        ]
    )
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', read)
    record = dict(
        bom=dict(part_number='W-100', manufacturer_info='ABB - CL-100R'),
        candidates=[dict(path=str(p), score=100) for p in paths],
    )
    assert not inspect_references([record], options['cache_path'])
    assert read.call_count == 2
    assert all(
        call.args[0].name != 'W-1000.pdf' for call in read.call_args_list
    )
    assert len(reference_choices(record)) == 2


def test_each_row_needs_its_own_ocr_identifier(library):
    _, _, pdf, _, options = library
    rows = [
        dict(
            bom=dict(part_number=f'W-{n}', manufacturer_info=f'ABB - CL-{n}R'),
            candidates=[dict(path=str(pdf), score=100)],
        )
        for n in [100, 200]
    ]
    assert not inspect_references(rows, options['cache_path'])
    assert reference_choices(rows[0])
    assert not reference_choices(rows[1])


def test_sideways_title_strip_retries_rotation_and_reuses_cache(
    tmp_path, monkeypatch
):
    pdf = tmp_path / 'sideways.pdf'
    with pymupdf.open() as drawing:
        page = drawing.new_page(width=1000, height=700)
        page.insert_text((950, 500), 'DRAWING W-100', rotate=90)
        pix = page.get_pixmap()
        with pymupdf.open() as scan:
            scan.new_page(width=1000, height=700).insert_image(
                pix.irect, pixmap=pix
            )
            scan.save(pdf)

    def recognize(_, pixels, **kwargs):
        return [
            dict(
                text='W-100 ABB CL-100R'
                if pixels.shape[1] > pixels.shape[0]
                else 'unreadable',
                confidence=0.99,
            )
        ]

    read = Mock(side_effect=recognize)
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr('ocr.engine.run_ocr', read)
    digest = file_digest(pdf)
    fields = model_field_text(pdf, [''], digest, tmp_path / 'ocr', [])
    assert 'W-100' in fields[0]['text']
    assert fields[0]['region'][1] == 0
    assert read.call_count == 4
    assert model_field_text(pdf, [''], digest, tmp_path / 'ocr', []) == fields
    assert read.call_count == 4


def test_pdf_page_rotation_does_not_hide_the_title_crop(tmp_path, monkeypatch):
    pdf = tmp_path / 'rotated-page.pdf'
    with pymupdf.open() as drawing:
        page = drawing.new_page(width=600, height=1000)
        page.insert_text((550, 500), 'W-100', rotate=90)
        pix = page.get_pixmap()
        with pymupdf.open() as scan:
            page = scan.new_page(width=600, height=1000)
            page.insert_image(page.rect, pixmap=pix)
            page.set_rotation(90)
            scan.save(pdf)
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    read = Mock(return_value=[dict(text='W-100 ABB CL-100R', confidence=0.99)])
    monkeypatch.setattr('ocr.engine.run_ocr', read)
    fields = model_field_text(pdf, [''], file_digest(pdf), tmp_path / 'ocr', [])
    assert len(fields) == 2
    assert fields[0]['region'] == [650.0, 0, 1000.0, 600.0]
    assert read.call_count == 4


@pytest.mark.parametrize(
    'model', ['74201E ENGRAVING CODE: 011B-2X9', '74201E 011B-2X9']
)
@pytest.mark.parametrize(
    'code,expected', [('011B-2X9', True), ('011B-2X8', False), ('', False)]
)
def test_scanned_model_and_engraving_fields_must_both_match(
    library, model, code, expected
):
    _, _, pdf, recognize, options = library
    recognize.return_value = [
        dict(
            text='MODEL NUMBER: 74201E\nELECTROSWITCH\nENGRAVING CODE: ' + code,
            confidence=0.99,
        )
    ]
    row = dict(
        bom=dict(
            part_number='W-100', manufacturer_info='ELECTROSWITCH - ' + model
        ),
        candidates=[dict(path=str(pdf), score=110)],
    )
    assert not inspect_references([row], options['cache_path'])
    assert bool(reference_choices(row)) is expected
    if expected:
        assert review_status(row) == 'Needs review'
