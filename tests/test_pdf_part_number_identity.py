"""Printed part numbers resolve identity while PDFs without them keep fallbacks."""

from copy import deepcopy

import pymupdf
import pytest

from comparison.drawing_part_links import trace_drawing_parts
from comparison.bom_pdf_inventory import build_bom_inventory
from comparison.pdf_choices import part_reference, visible_pdf_choices
from comparison.pdf_shortlist import component_mismatch
from input.pdf_dimensions import file_digest
from test_drawing_part_links import camera_project
from test_bom_pdf_inventory import make_bom, make_pdf


def drawing(project, tmp_path, lines):
    path = tmp_path / 'identity.pdf'
    with pymupdf.open() as document:
        document.new_page().insert_text((20, 30), 'Nameplate legend')
        page = document.new_page()
        for index, text in enumerate(lines):
            page.insert_text((100, 100 + index * 20), text)
        document.save(path)
    project['outline_organization']['tree']['outline'].update(
        path=str(path), sha256=file_digest(path)
    )


@pytest.mark.parametrize(
    'numbers,expected',
    [
        (['X-001-097'], ['381']),
        ([], ['381', '999']),
        (['X-001-097', 'X-001-098'], ['381', '999']),
        (['X-001-0970'], ['381', '999']),
        (['X-001-097-A'], ['381', '999']),
    ],
)
def test_printed_number_wins_but_missing_or_variant_numbers_keep_model_fallback(
    camera_project, tmp_path, numbers, expected
):
    other = deepcopy(camera_project['items'][0])
    other['id'] = 'other-camera'
    other['bom'].update(item='999', part_number='X-001-098')
    camera_project['items'].append(other)
    drawing(camera_project, tmp_path, ['CAMERA', '10VG7M', *numbers])
    result = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )
    assert [match['bom']['item'] for match in result['matches']] == expected
    assert not result['verified']


def test_exact_printed_part_number_needs_no_repeated_description(
    camera_project, tmp_path
):
    drawing(camera_project, tmp_path, ['PART NUMBER: X-001-097'])
    result = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )
    assert [match['bom']['item'] for match in result['matches']] == ['381']
    assert result['matches'][0]['matched_part_number'] == 'X-001-097'


def test_exact_number_beats_a_conflicting_device_tag_and_model(
    camera_project, tmp_path
):
    other = camera_project['items'][1]['bom']
    other.update(
        part_number='OTHER-100',
        manufacturer_info='MAKER - XYZ9000',
        description='CAMERA',
        location='ALT1',
    )
    node = next(
        node
        for node in camera_project['outline_organization']['tree']['nodes']
        if node['tag'] == 'NP10'
    )
    node['nameplate']['text'] = 'ALT1 CAMERA'
    drawing(camera_project, tmp_path, ['ALT1 CAMERA', 'X-001-097', 'XYZ9000'])
    result = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )
    assert [match['bom']['item'] for match in result['matches']] == ['381']


def test_an_unrelated_number_elsewhere_does_not_override_the_component(
    camera_project, tmp_path
):
    other = camera_project['items'][1]['bom']
    other.update(
        part_number='OTHER-100', description='UNRELATED TERMINAL BLOCK'
    )
    path = tmp_path / 'identity.pdf'
    with pymupdf.open() as document:
        document.new_page().insert_text((20, 30), 'Nameplate legend')
        page = document.new_page()
        page.insert_text((100, 100), 'CAMERA 10VG7M')
        page.insert_text((350, 650), 'OTHER-100')
        document.save(path)
    camera_project['outline_organization']['tree']['outline'].update(
        path=str(path), sha256=file_digest(path)
    )
    result = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )
    assert [match['bom']['item'] for match in result['matches']] == ['381']


@pytest.mark.parametrize('source', ['filename', 'contents'])
def test_exact_part_identity_overrides_filename_component_guess(source):
    bom = {
        'part_number': '73-151-146-001',
        'description': 'ANALOG INPUT MODULE',
        'manufacturer_info': 'MAKER - ABC123',
    }
    pdf = dict(path='HMI installation guide.pdf', part_document=True, score=80)
    if source == 'filename':
        pdf['path'] = '73-151-146-001 HMI installation guide.pdf'
    else:
        pdf.update(
            evidence='native PDF text', matched_terms=[bom['part_number']]
        )
    assert not component_mismatch(pdf, bom)
    assert part_reference(pdf, bom)
    assert visible_pdf_choices([pdf], part_drawings_only=True, bom=bom) == [
        (0, pdf)
    ]


def test_pdf_without_part_number_can_still_match_its_manufacturer_model():
    bom = {
        'part_number': '73-151-146-001',
        'description': 'ANALOG INPUT MODULE',
        'manufacturer_info': 'MAKER - ABC123',
    }
    pdf = dict(path='MAKER ABC123 mounting.pdf', part_document=True, score=85)
    assert part_reference(pdf, bom)


@pytest.mark.parametrize(
    'present,expected', [(True, ['381']), (False, ['381', '2'])]
)
def test_part_number_disambiguates_a_device_tag_without_the_description(
    camera_project, tmp_path, present, expected
):
    camera_project['items'][0]['bom']['location'] = 'CAM1'
    camera_project['items'][1]['bom'].update(
        location='CAM1', manufacturer_info='MAKER - XYZ9000'
    )
    node = next(
        node
        for node in camera_project['outline_organization']['tree']['nodes']
        if node['tag'] == 'NP10'
    )
    node['nameplate']['text'] = 'CAM1 VIEWING SCREEN'
    drawing(
        camera_project,
        tmp_path,
        ['CAM1', 'XYZ9000'] + (['X-001-097'] if present else []),
    )
    result = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )
    assert [match['bom']['item'] for match in result['matches']] == expected


def test_exact_tag_part_number_survives_merging_nearby_model_evidence(
    camera_project, tmp_path
):
    other = deepcopy(camera_project['items'][0])
    other['id'] = 'other-camera'
    other['bom'].update(item='999', part_number='X-001-098')
    camera_project['items'].append(other)
    node = next(
        node
        for node in camera_project['outline_organization']['tree']['nodes']
        if node['tag'] == 'NP10'
    )
    node['nameplate']['text'] = 'SC VIEWING SCREEN'
    path = tmp_path / 'identity.pdf'
    with pymupdf.open() as document:
        document.new_page().insert_text((20, 30), 'Nameplate legend')
        page = document.new_page()
        page.insert_text((100, 100), 'SC VIEWING SCREEN 10VG7M')
        page.insert_text((350, 650), 'X-001-097')
        document.save(path)
    camera_project['outline_organization']['tree']['outline'].update(
        path=str(path), sha256=file_digest(path)
    )
    result = trace_drawing_parts(
        camera_project, 'NP10', cache_dir=tmp_path / 'cache'
    )
    assert [match['bom']['item'] for match in result['matches']] == ['381']


def test_normal_folder_search_keeps_supplier_catalog_without_internal_number(
    tmp_path,
):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-666-802', 'CUTLER HAMMER - E10T106AS')])
    library = tmp_path / 'library'
    library.mkdir()
    catalog = library / 'Cutler Hammer E10E Toggle Switches.pdf'
    make_pdf(
        catalog,
        [
            'E10E Series',
            'Cutler-Hammer toggle switches',
            'Product selection\nE10T106AS\nSPST toggle switch',
        ],
    )
    for _ in range(2):
        project = build_bom_inventory(
            bom,
            [library],
            pdf_discovery_only=True,
            folder_index_directory=tmp_path / 'folder-index',
            cache_path=tmp_path / 'text.sqlite',
        )
        item = project['items'][0]
        choices = visible_pdf_choices(
            item['candidates'], part_drawings_only=True, bom=item['bom']
        )
        assert [pdf['path'] for _, pdf in choices] == [str(catalog)]
        assert choices[0][1]['matched_terms'] == ['E10T106AS']
        assert choices[0][1]['pages_hint'] == [3]
        assert not choices[0][1].get('catalogue_link')
        assert not item.get('confirmed_pdf')
    assert project['part_pdf_index']['hits'] == 1
