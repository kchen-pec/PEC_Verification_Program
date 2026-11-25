"""Generic BOM device tags retain useful mounting links without model approval."""

from unittest.mock import Mock
import pymupdf
import pytest
from comparison.all_parts import find_all_parts, reference_choices, inspect_references, review_status, export_parts_bundle, import_parts_pdf
from comparison.pdf_choices import recommended_pdf, part_reference, pdf_choice_label
from test_bom_pdf_inventory import make_bom, make_pdf


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / 'Phil PDFs'
    root.mkdir()
    pdf = root / 'ABB MSM HMI Power Panel Mounting Information.pdf'
    make_pdf(
        pdf, ['Power Panel T30 User Manual\nPANEL CUTOUT 130.8 mm x 86.8 mm']
    )
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('HMI', '')])
    no_ocr = Mock(
        side_effect=AssertionError(
            'Readable mounting information must not start OCR'
        )
    )
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', no_ocr)
    return (
        bom,
        root,
        pdf,
        dict(cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index'),
    )


def test_generic_hmi_mounting_pdf_is_available_in_review_and_reused(
    library, tmp_path
):
    bom, root, pdf, options = library
    result = find_all_parts(bom, [root], **options)
    row = result['records'][0]
    candidate = reference_choices(row)[0]
    assert candidate['path'] == str(pdf)
    assert candidate['lookup_kind'] == 'type_reference'
    assert candidate['identity_in_content'] is False
    assert candidate['comparison_eligible'] is False
    assert candidate['reference_only'] is True
    assert not recommended_pdf(candidate)
    assert part_reference(candidate, row['bom'])
    assert review_status(row) == 'Needs review'
    assert 'exact manufacturer/model needs review' in pdf_choice_label(
        candidate
    )
    repeated = find_all_parts(bom, [root], **options)
    assert repeated['reused_lookups'] == 1
    assert reference_choices(repeated['records'][0])
    report = tmp_path / 'all-parts.pdf'
    export_parts_bundle(result, report)
    with pymupdf.open(report) as doc:
        assert doc.embfile_names() == ['PEC All Parts.json']
        assert any(p.get_links() for p in doc)
    imported = import_parts_pdf(report, tmp_path / 'import')
    candidate = reference_choices(imported['records'][0])[0]
    assert candidate['verified'] is False
    assert candidate['comparison_eligible'] is False


@pytest.mark.parametrize(
    'text',
    [
        'INVENTORY\nHMI\nPANEL CUTOUT 130 mm x 86 mm',
        'ASSEMBLY DRAWING\nMODEL: ASM-200\nHMI\nPANEL CUTOUT 130 mm x 86 mm',
        'An HMI is mentioned without mounting information',
    ],
)
def test_generic_label_does_not_accept_project_assembly_or_unqualified_pdf(
    library, text
):
    bom, root, pdf, options = library
    pdf.unlink()
    make_pdf(pdf, [text])
    assert not reference_choices(
        find_all_parts(bom, [root], **options)['records'][0]
    )


def test_specific_model_cannot_fall_back_to_generic_hmi_reference(library):
    _, _, pdf, options = library
    row = dict(
        bom=dict(
            part_number='HMI',
            manufacturer_info='B&R - WRONG-999',
            description='HMI display',
        ),
        candidates=[dict(path=str(pdf), score=30)],
    )
    assert not inspect_references([row], options['cache_path'])
    assert not reference_choices(row)


def test_changed_source_clears_previous_generic_reference_marker(library):
    bom, root, pdf, options = library
    row = find_all_parts(bom, [root], **options)['records'][0]
    assert reference_choices(row)
    pdf.unlink()
    make_pdf(pdf, ['ASSEMBLY DRAWING\nHMI\nPANEL CUTOUT 130 mm x 86 mm'])
    assert not inspect_references([row], options['cache_path'])
    assert not reference_choices(row)
    assert row['candidates'][0].get('lookup_kind') != 'type_reference'


def test_no_generic_tag_match_from_a_parent_folder(tmp_path):
    root = tmp_path / 'HMI'
    root.mkdir()
    pdf = root / 'PLC Mounting.pdf'
    make_pdf(pdf, ['PANEL CUTOUT 130 mm x 86 mm'])
    row = dict(
        bom=dict(
            part_number='HMI', manufacturer_info='', description='Display'
        ),
        candidates=[dict(path=str(pdf), score=30)],
    )
    assert not inspect_references([row], tmp_path / 'text.sqlite')
    assert not reference_choices(row)


@pytest.mark.parametrize('tag', ['HMI', 'PLC', 'RTU', 'MSM', 'QXZ'])
def test_discovery_uses_bom_tag_in_any_project_and_folder(tmp_path, tag):
    root = tmp_path / 'Another project' / 'Vendor documents'
    root.mkdir(parents=True)
    pdf = root / f'Other vendor {tag.lower()} Mounting.pdf'
    make_pdf(pdf, ['Installation instructions\nPANEL CUTOUT 130 mm x 86 mm'])
    bom = tmp_path / 'another-bom.pdf'
    make_bom(bom, [(tag, '')])
    result = find_all_parts(
        bom, [root], cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index'
    )
    record = result['records'][0]
    assert reference_choices(record)[0]['path'] == str(pdf)
    assert review_status(record) == 'Needs review'
    assert reference_choices(record)[0]['comparison_eligible'] is False
