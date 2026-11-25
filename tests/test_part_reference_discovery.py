"""An accessory's exact datasheet remains available without a cutout drawing."""

from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from comparison.bom_pdf_inventory import build_bom_inventory
from comparison.pdf_choices import discovery_status, part_reference, pdf_choice_label, visible_pdf_choices
from input.pdf_search import inspect_part_drawings
from test_bom_pdf_inventory import make_bom, make_pdf
from test_bom_workflow import connected_project, workflow, wait_ui


BULB = {'item': '134', 'quantity': '19', 'part_number': 'W-654-944',
        'description': 'LED BULB, 130V, FOR CL-100 PILOT LIGHTS',
        'manufacturer_info': 'ABB - BA9S130', 'location': 'R1-1', 'page': 1}


@pytest.mark.parametrize('name,pages,evidence,terms,expected', [
    ('ABB BA9S130 Datasheet.pdf', ['ABB BA9S130\nLED bulb, 130 V'], None, [], True),
    ('ABB catalogue.pdf', ['ABB BA9S130\nLED bulb, 130 V'], 'native PDF text', ['BA9S130'], True),
    ('ABB BA9S130 Project BOM.pdf', ['ABB BA9S130'], None, [], False),
    ('ABB BA9S130.pdf', ['ENGINEERING BILL OF MATERIALS\nABB BA9S130'], None, [], False),
    ('ABB BA9S130.pdf', ['PANEL LAYOUT\nABB BA9S130'], None, [], False),
    ('ABB BA9S1300 Datasheet.pdf', ['LED bulb'], None, [], False),
    ('ABB BA9S13 Datasheet.pdf', ['LED bulb'], None, [], False),
    ('generic.pdf', ['ABB BA9S130'], 'native type/model text', ['BA9S130'], True),
    ('W-654-944 datasheet.pdf', ['LED bulb'], None, [], False),
])
def test_exact_part_reference_requires_successful_screening_and_whole_identity(
    tmp_path, name, pages, evidence, terms, expected
):
    path = tmp_path / name
    make_pdf(path, pages)
    candidate = {'path': str(path), 'score': 100, 'reason': 'Model match',
                 'evidence': evidence, 'matched_terms': terms}
    item = {'bom': deepcopy(BULB), 'candidates': [candidate]}
    assert not inspect_part_drawings([item], tmp_path / 'cache.sqlite')
    assert not candidate['dimensional_pdf']
    assert part_reference(candidate, BULB) == expected
    choices = visible_pdf_choices(item['candidates'], part_drawings_only=True, bom=BULB)
    assert bool(choices) == expected
    assert discovery_status(item) == 'PDF available'
    if expected:
        assert pdf_choice_label(candidate) == 'Part reference; no readable cutout dimensions'
        assert candidate['dimension_pages'] == [] and candidate['dimension_sha256']


@pytest.mark.parametrize('fault', ['missing', 'unreadable'])
def test_exact_filename_does_not_expose_missing_or_unreadable_reference(tmp_path, fault):
    path = tmp_path / 'ABB BA9S130 Datasheet.pdf'
    if fault == 'unreadable':
        path.write_bytes(b'broken PDF')
    item = {'bom': BULB, 'candidates': [{'path': str(path), 'score': 100, 'reason': 'Model match'}]}
    assert inspect_part_drawings([item], tmp_path / 'cache.sqlite')
    assert not visible_pdf_choices(item['candidates'], part_drawings_only=True, bom=BULB)


def test_generic_hmi_reference_without_specific_model_still_needs_cutout_evidence(tmp_path):
    path = tmp_path / 'HMI manual.pdf'
    make_pdf(path, ['HMI 4.3 inch screen\nSee separate cutout drawing'])
    item = {'bom': {'part_number': 'HMI', 'description': 'HMI'},
            'candidates': [{'path': str(path), 'score': 30, 'reason': 'Keyword: HMI'}]}
    inspect_part_drawings([item], tmp_path / 'cache.sqlite')
    assert item['candidates'][0]['part_document']
    assert not visible_pdf_choices(item['candidates'], part_drawings_only=True, bom=item['bom'])


@pytest.mark.parametrize('description', [BULB['description'], 'INPUT MODULE'])
def test_explicit_added_part_reference_stays_available_but_project_stays_filtered(tmp_path, description):
    reference = tmp_path / 'My chosen supplier manual.pdf'
    project = tmp_path / 'My chosen Project.pdf'
    for path in (reference, project):
        make_pdf(path, ['Reference document'])
    bom = dict(BULB, description=description)
    item = {'bom': bom, 'candidates': [
        {'path': str(path), 'score': 0, 'reason': 'Manually selected', 'manual': True}
        for path in (reference, project)
    ]}
    inspect_part_drawings([item], tmp_path / 'cache.sqlite')
    assert [pdf['path'] for _, pdf in visible_pdf_choices(item['candidates'], part_drawings_only=True, bom=bom)] == [str(reference)]


def test_exact_manufacturer_reference_is_before_generic_mounting_pdf(tmp_path):
    manual = tmp_path / 'ABB BA9S130 Datasheet.pdf'
    generic = tmp_path / 'CL-100 Pilot Light Mounting.pdf'
    make_pdf(manual, ['BA9S130\nLED bulb 130 V'])
    make_pdf(generic, ['PANEL CUTOUT 22 mm'])
    item = {'bom': BULB, 'candidates': [
        {'path': str(generic), 'score': 150, 'reason': 'Pilot light keyword'},
        {'path': str(manual), 'score': 100, 'reason': 'Full manufacturer model'},
    ]}
    inspect_part_drawings([item], tmp_path / 'cache.sqlite')
    assert visible_pdf_choices(item['candidates'], part_drawings_only=True, bom=BULB)[0][0] == 1


def test_real_bulb_search_returns_datasheet_but_retains_filtered_project_inventory(tmp_path, monkeypatch):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    folder = tmp_path / 'library'
    folder.mkdir()
    manual = folder / 'ABB BA9S130 Datasheet.pdf'
    project = folder / 'Other Project BA9S130.pdf'
    make_pdf(manual, ['ABB BA9S130\nLED bulb, voltage 130 V'])
    make_pdf(project, ['BILL OF MATERIALS\nABB BA9S130'])
    monkeypatch.setattr('comparison.bom_pdf_inventory.read_bom_rows', lambda _: [deepcopy(BULB)])
    result = build_bom_inventory(bom, [folder], search_text=True, pdf_discovery_only=True,
                                 cache_path=tmp_path / 'cache.sqlite')
    item = result['items'][0]
    choices = visible_pdf_choices(item['candidates'], part_drawings_only=True, bom=BULB)
    assert [pdf['path'] for _, pdf in choices] == [str(manual)]
    assert any(pdf['path'] == str(project) for pdf in item['candidates'])
    assert not item.get('measurement_comparison') and not item.get('confirmed_pdf')


def test_both_views_display_open_and_reload_exact_reference_without_claiming_dimensions(workflow, tmp_path):
    root, frame = workflow
    item = frame.pdfs.project['items'][0]
    reference = Path(item['candidates'][0]['path'])
    # Use the existing canonical model so the saved material/tree links remain valid.
    make_pdf(reference, ['NOVA NX45700\nReplacement electrical component'])
    inspect_part_drawings(frame.pdfs.project['items'], tmp_path / 'cache.sqlite')
    assert not item['candidates'][0]['dimensional_pdf']
    frame.sync()
    root.update()
    assert discovery_status(item) == 'PDF available'
    row = next(r for r, pos in frame.pdfs.locations.items() if pos == (0, 0))
    assert frame.pdfs.tree.set(row, 'status') == 'PDF available'
    frame.pdfs.tree.selection_set(row)
    with patch('pdf_open_ui.os.startfile') as viewer:
        frame.pdfs._open()
    viewer.assert_called_once_with(str(reference))
    part_row = next(r for r, (kind, ni, ci, pi) in frame.parts.tree_items.items()
                    if kind == 'pdf' and frame.parts.tree_data['nodes'][ni]['candidates'][ci]['pdf_candidates'][pi]['path'] == str(reference))
    assert frame.parts.tree.set(part_row, 'status') == 'PDF available'
    frame.parts.tree.selection_set(part_row)
    with patch('pdf_open_ui.os.startfile') as viewer:
        frame.parts._open_pdf()
    viewer.assert_called_once_with(str(reference))
    saved = tmp_path / 'inventory.json'
    saved.write_text(json.dumps(frame.pdfs.project), encoding='utf-8')
    with patch('bom_pdf_ui.filedialog.askopenfilename', return_value=str(saved)):
        frame.load()
    assert not frame.pdfs.project['items'][0]['candidates'][0]['part_document']
    wait_ui(root, lambda: not frame.pdfs.running)
    restored = frame.pdfs.project['items'][0]['candidates'][0]
    assert restored['part_document'] and not restored['dimensional_pdf']
    assert (0, 0) in frame.pdfs.locations.values()
