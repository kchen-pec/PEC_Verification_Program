"""Source captions and catalogue plans must not depend on fixed detail letters."""

from copy import deepcopy
import json

import pymupdf
import pytest

from comparison.all_parts import collect_parts, export_parts_bundle
from comparison.part_discovery import parse_component_callouts
from comparison.report_verification import _model_pages, compare_report_part, report_jobs
from comparison.detail_matches import related_to_detail
from input.pdf_dimensions import file_digest
from input.pdf_search import related_mounting_pages, inspect_part_drawings
from test_bom_pdf_inventory import make_bom, make_pdf
from test_report_verification import report
from test_report_detail_scope import dimension, part


def test_model_page_follows_its_printed_family_to_the_drilling_plan():
    pages = [
        'Slim series\nCL-900R\nProduct dimensions',
        'Wide series\nDrilling plan\n22.3 mm',
        'Slim series\nOrdering details\nDrilling plan 19',
        'Slim series\nMounting tools\n12 mm',
        'Slim series\nDrilling plan\n22.3 mm (0.88 inch)',
    ]
    assert related_mounting_pages(pages, [1]) == [5]
    assert _model_pages(
        {'pages_hint': [1], 'mounting_pages': [5]}, 'catalogue.pdf'
    ) == [1, 5]
    assert _model_pages(
        {'pages_hint': [1], 'mounting_pages': [5], 'manual': True},
        'catalogue.pdf',
    ) == [1]
    assert _model_pages(
        {'pages_hint': [1], 'mounting_pages': 'bad'}, 'catalogue.pdf'
    ) == [1]


def test_two_line_latch_caption_survives_outside_the_material_table(tmp_path):
    bom, outline = tmp_path / 'bom.pdf', tmp_path / 'outline.pdf'
    make_bom(bom)
    make_pdf(outline, ['Outline drawing'])
    items = [
        dict(text='1/4 TURN LATCHES', bbox=dict(x0=80, y0=34, x1=200, y1=48)),
        dict(text='"T" HANDLE', bbox=dict(x0=100, y0=15, x1=180, y1=29)),
        dict(text='LATCHING RELAY', bbox=dict(x0=500, y0=15, x1=680, y1=29)),
    ]
    original = deepcopy(items)
    captions = parse_component_callouts(items, page_number=7, scale=1)
    latch = [c for c in captions if c['kind'] == 'latch']
    assert len(latch) == 1 and '1/4 TURN LATCHES' in latch[0]['description']
    result = collect_parts(
        bom,
        outline=dict(
            path=str(outline),
            sha256=file_digest(outline),
            component_callouts=captions,
        ),
    )
    rows = [
        r
        for r in result['records']
        if r['origin'] == 'Outline component callout'
    ]
    assert any(
        r['bom'].get('component_type') == 'latch' and r['bom']['page'] == 7
        for r in rows
    )
    assert items == original


def test_old_outline_hash_does_not_publish_component_captions(tmp_path):
    bom, outline = tmp_path / 'bom.pdf', tmp_path / 'outline.pdf'
    make_bom(bom)
    make_pdf(outline, ['T HANDLE'])
    with pytest.raises(ValueError, match='Outline PDF changed'):
        collect_parts(
            bom,
            outline=dict(
                path=str(outline), sha256='a' * 64, component_callouts=[{}]
            ),
        )


@pytest.mark.parametrize('name', ['DETAIL Z', 'DETAIL BB'])
def test_latch_caption_can_suggest_a_detail_with_an_arbitrary_letter(name):
    panel = dict(
        details={
            name: dict(
                measurements=[
                    dimension(1, 'length', category='linear'),
                    dimension(0.5, 'width', category='linear'),
                    dimension(0.38, 'shaft'),
                ]
            )
        }
    )
    device = part([])
    device['source'] = {'format': 'PDF'}
    row = {
        'bom': {
            'description': 'T HANDLE 1/4 TURN LATCHES',
            'component_type': 'latch',
        }
    }
    comparison = compare_report_part(panel, device, row)
    check = comparison['results'][name]
    assert check['association_status'] == 'TYPE_CANDIDATE'
    assert (
        not check['requirements_satisfied'] and not check['geometry_verified']
    )
    assert related_to_detail(
        dict(report_row=row, comparison=comparison, error='PDF missing'), name
    )


def test_exact_unreadable_part_reference_reaches_verification_for_ocr(
    report, tmp_path
):
    _, _, pdf, result = report
    row = result['records'][3]
    row['candidates'][0].update(
        part_document=True,
        identity_in_content=True,
        content_identifiers=['W-400'],
    )
    output = tmp_path / 'source-reference.pdf'
    export_parts_bundle(result, output)
    with pymupdf.open(output) as doc:
        saved = json.loads(doc.embfile_get('PEC All Parts.json'))
    candidate = saved['records'][3]['candidates'][0]
    assert candidate['dimension_review_required'] and not candidate.get(
        'dimensional_pdf'
    )
    jobs = report_jobs(output, tmp_path / 'imported', read_scanned=True)
    assert not jobs[3].get('error') and jobs[3]['path'] == str(pdf)


def test_family_drawing_is_readable_for_review_without_claiming_the_ordered_variant(
    tmp_path,
):
    from comparison.all_parts import reference_candidates

    source = tmp_path / 'Norda NX-5500 dimensional drawing.pdf'
    make_pdf(source, ['NORDA NX-5500 series\nPANEL CUTOUT 10.5 mm x 20.5 mm'])
    row = dict(
        bom=dict(
            part_number='AC-002',
            manufacturer_info='NORDA - NX5500A10',
            description='ANNUNCIATOR',
        ),
        candidates=[
            dict(
                path=str(source),
                lookup_kind='model_family',
                matched_terms=['NX5500'],
            )
        ],
    )
    inspect_part_drawings([row], tmp_path / 'native.sqlite')
    candidate = row['candidates'][0]
    assert candidate['family_reference'] and candidate['reference_only']
    assert candidate['comparison_eligible'] is False
    assert reference_candidates(row) == [candidate]
    assert _model_pages(candidate, str(source)) is None
    row['bom']['manufacturer_info'] = 'OTHER - NX5500A10'
    inspect_part_drawings([row], tmp_path / 'native.sqlite')
    assert not row['candidates'][0].get('family_reference')


def test_family_manual_follows_the_dimensions_bookmark(tmp_path):
    source = tmp_path / 'family.pdf'
    make_pdf(source, ['Model information', 'Specifications', 'Dimensions', 'Dimensions continued', 'Ordering codes'])
    with pymupdf.open(source) as document:
        document.set_toc([[1, 'Specifications', 2], [1, 'Dimensions', 3], [1, 'Ordering codes', 5]])
        document.saveIncr()
    assert _model_pages({'family_reference': True}, str(source)) == [3, 4]
    assert _model_pages({'family_reference': True, 'pages_hint': [1], 'manual': True}, str(source)) == [1]
