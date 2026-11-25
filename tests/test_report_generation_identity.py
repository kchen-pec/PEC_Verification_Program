"""Regenerate reports from source data and project references, without patching PDFs."""

from copy import deepcopy
import csv
import json

import pymupdf
import pytest

from comparison.all_parts import availability, collect_parts, export_parts_bundle, find_all_parts
from comparison.drawing_catalogue import import_drawing_list
from comparison.material_bom import compare_rows
from input.pdf_dimensions import file_digest
from test_bom_pdf_inventory import make_bom, make_bom_headers, make_pdf
from test_material_bom import _bom, _material


@pytest.mark.parametrize(
    'device, location, matched',
    [
        ('30-T018P8', '30 (PROVIDED BY HITACHI)', True),
        ('K12-PANEL4', 'K12', True),
        ('30-T018P8', '130', False),
        ('30-2', '30', False),
        ('30-T018P8', '30-T018P9', False),
    ],
)
def test_project_suffix_requires_exact_device_stem_and_model(
    device, location, matched
):
    result = compare_rows(
        [_material(device, 'SEL-2411A1', 'ANNUNCIATOR, 125 VDC')],
        [
            _bom(
                '77',
                location,
                'SEL - 2411A1',
                'PROGRAMMABLE AUTOMATION CONTROLLER, 125VDC',
            )
        ],
    )[0]
    assert (result['status'] == 'MATCH') is matched


def test_project_suffix_never_resolves_a_different_configured_model():
    result = compare_rows(
        [_material('30-T018P8', 'SEL-2411A2', 'ANNUNCIATOR')],
        [
            _bom(
                '77', '30', 'SEL - 2411A1', 'PROGRAMMABLE AUTOMATION CONTROLLER'
            )
        ],
    )[0]
    assert result['status'] != 'MATCH'


def sources(tmp_path):
    bom, material, drawing = (
        tmp_path / name
        for name in ('bom.pdf', 'material.pdf', 'Annuciator.pdf')
    )
    with pymupdf.open() as document:
        page = document.new_page(width=1000, height=600)
        page.insert_text((310, 70), 'ENGINEERING BILL OF MATERIAL')
        make_bom_headers(page)
        for x, text in [
            (55, '77'),
            (108, '1'),
            (156, 'SEL 2411, PROGRAMMABLE'),
            (360, 'X-001-070'),
            (459, '30'),
            (561, 'SEL - 2411A1'),
        ]:
            page.insert_text((x, 172), text, fontsize=8)
        page.insert_text(
            (156, 182), 'AUTOMATION CONTROLLER, 125VDC', fontsize=8
        )
        document.save(bom)
    make_pdf(material, ['Material list source'])
    make_pdf(
        drawing,
        ['SEL-2411 Data Sheet\nDimensions\nPANEL CUTOUT\n5.47 inch\n7.36 inch'],
    )
    project = dict(
        bom=dict(path=str(bom), sha256=file_digest(bom)),
        items=collect_parts(bom)['records'],
    )
    project['items'][0]['candidates'] = [
        dict(
            path=str(drawing),
            manual=True,
            score=0,
            reason='User-supplied dimensional drawing',
        )
    ]
    report = dict(
        actual_bom=dict(sha256=file_digest(bom)),
        material_list=dict(path=str(material), sha256=file_digest(material)),
        results=[
            dict(
                status='REVIEW',
                material=_material(
                    '30-T018P8', 'SEL-2411A1', 'ANNUNCIATOR, 125 VDC'
                ),
                bom=deepcopy(project['items'][0]['bom']),
            )
        ],
    )
    library = tmp_path / 'empty-library'
    library.mkdir()
    options = dict(
        material_report=report,
        cache_path=tmp_path / 'state/text.sqlite',
        directory=tmp_path / 'state/folder-index',
    )
    return bom, drawing, project, library, options


@pytest.mark.parametrize('in_database', [False, True])
def test_fresh_report_rechecks_cached_tags_and_keeps_user_supplied_pdf(
    tmp_path,
    in_database,
):
    bom, drawing, project, library, options = sources(tmp_path)
    if in_database:
        drawing = drawing.replace(library / drawing.name)
        project['items'][0]['candidates'][0]['path'] = str(drawing)
    before, cached_report = deepcopy(project), deepcopy(
        options['material_report']
    )
    result = find_all_parts(bom, [library], project=project, **options)
    assert project == before and options['material_report'] == cached_report
    material = result['records'][1]
    assert material['bom_comparison'] == 'MATCH'
    assert material['bom']['part_number'] == 'X-001-070'
    assert material['bom']['description'] == 'ANNUNCIATOR, 125 VDC'
    assert 'PROGRAMMABLE' in material['linked_bom']['description']
    for row in result['records']:
        assert availability(row) == 'PDF available'
        assert row['candidates'][0]['path'] == str(drawing)
        assert row['candidates'][0]['manual']
    exported = tmp_path / 'fresh-report.pdf'
    export_parts_bundle(result, exported)
    assert len(result['records']) == 2
    with pymupdf.open(exported) as document:
        saved = json.loads(document.embfile_get('PEC All Parts.json'))
        assert len(saved['records']) == 1
        assert saved['records'][0]['origin'] == 'BOM'
        if in_database:
            assert all(len(r['candidates']) == 1 for r in saved['records'])
            assert all(
                r['candidates'][0]['path'] == str(drawing)
                for r in saved['records']
            )
            assert all(
                not r['candidates'][0].get('verified') for r in saved['records']
            )
        else:
            assert all(r['candidates'] == [] for r in saved['records'])
            assert all(
                'database folders' in r['report_skip_reason']
                for r in saved['records']
            )
        assert material['linked_bom']['location'] == '30'


def test_saved_drawing_link_is_used_by_future_report_generation(tmp_path):
    bom, drawing, _, library, options = sources(tmp_path)
    csv_path = tmp_path / 'drawing-links.csv'
    with csv_path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                'part_number',
                'manufacturer_info',
                'path',
                'pages',
                'review_note',
            ],
        )
        writer.writeheader()
        writer.writerow(
            dict(
                part_number='X-001-070',
                manufacturer_info='SEL - 2411A1',
                path=str(drawing),
                pages='1',
                review_note='User supplied; model and fit need review',
            )
        )
    store = options['directory'].parent / 'reviewed-pdfs.sqlite'
    import_drawing_list(csv_path, store, file_digest(bom))
    for _ in range(2):
        result = find_all_parts(bom, [library], **options)
        assert all(
            availability(row) == 'PDF available' for row in result['records']
        )
        assert all(
            row['candidates'][0]['comparison_eligible'] is False
            for row in result['records']
        )
        assert all(
            row['candidates'][0]['path'] == str(drawing)
            for row in result['records']
        )


def test_changed_user_pdf_is_not_reused_as_its_previous_review(tmp_path):
    bom, drawing, project, library, options = sources(tmp_path)
    project['items'][0]['candidates'][0]['content_sha256'] = file_digest(
        drawing
    )
    before = deepcopy(project)
    drawing.unlink()
    make_pdf(drawing, ['A different product'])
    result = find_all_parts(bom, [library], project=project, **options)
    assert all(availability(row) == 'No PDF found' for row in result['records'])
    assert any(
        'Previously selected PDF changed' in error for error in result['errors']
    )
    assert project == before


def test_manual_reference_does_not_cross_a_model_conflict(tmp_path):
    bom, drawing, project, library, options = sources(tmp_path)
    options['material_report']['results'][0]['material'][
        'manufacturer_info'
    ] = 'SEL-2411A2'
    result = find_all_parts(bom, [library], project=project, **options)
    assert availability(result['records'][0]) == 'PDF available'
    assert result['records'][1]['candidates'] == []


def test_stale_project_is_rejected_before_using_its_references(tmp_path):
    bom, _, project, library, options = sources(tmp_path)
    project['bom']['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='Project BOM changed'):
        find_all_parts(bom, [library], project=project, **options)


def test_model_only_material_reference_survives_without_a_stock_number(
    tmp_path,
):
    bom, drawing, _, library, options = sources(tmp_path)
    options['material_report']['results'][0]['material'][
        'manufacturer_info'
    ] = 'SEL-2411A2'
    path = tmp_path / 'model-only.csv'
    with path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=['part_number', 'manufacturer_info', 'path', 'pages'],
        )
        writer.writeheader()
        writer.writerow(
            dict(
                part_number='',
                manufacturer_info='SEL-2411A2',
                path=str(drawing),
                pages='1',
            )
        )
    import_drawing_list(
        path,
        options['directory'].parent / 'reviewed-pdfs.sqlite',
        file_digest(bom),
    )
    result = find_all_parts(bom, [library], **options)
    row = result['records'][1]
    assert row['bom']['part_number'] == ''
    assert row['bom_comparison'] != 'MATCH'
    assert availability(row) == 'PDF available'
    assert row['candidates'][0]['comparison_eligible'] is False


def test_user_reference_is_kept_for_a_stock_number_without_manufacturer(
    tmp_path,
):
    bom, drawing, _, library, options = sources(tmp_path)
    other = tmp_path / 'hardware.pdf'
    make_bom(other, [('73-150-909-001', '')])
    project = dict(
        bom={'sha256': file_digest(other)},
        items=collect_parts(other)['records'],
    )
    project['items'][0]['candidates'] = [
        dict(path=str(drawing), manual=True, score=0)
    ]
    options.pop('material_report')
    result = find_all_parts(other, [library], project=project, **options)
    assert availability(result['records'][0]) == 'PDF available'


def test_reviewed_automatic_reference_survives_regeneration(tmp_path):
    bom, drawing, project, library, options = sources(tmp_path)
    candidate = project['items'][0]['candidates'][0]
    candidate.pop('manual')
    candidate['pdf_review'] = dict(
        status='approved', sha256=file_digest(drawing)
    )
    before = deepcopy(project)
    result = find_all_parts(bom, [library], project=project, **options)
    assert all(
        availability(row) == 'PDF available' for row in result['records']
    )
    assert project == before
