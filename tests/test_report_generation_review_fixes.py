from comparison.material_bom import _candidate_score
from comparison.all_parts import _report_page_evidence
from input.pdf_search import related_mounting_pages
import pymupdf


def test_split_engraving_requires_both_fields():
    material = dict(device='CS-QA1', manufacturer_info='ELECTROSWITCH - 24PD52D', description='ENGRAVING CODE 124C-3B33')
    bom = dict(location='CS-QA1', manufacturer_info='ELECTROSWITCH - 24PD52D/124C-3B33', description='CONTROL SWITCH')
    assert _candidate_score(material, bom)[1]
    assert not _candidate_score(dict(material, description='ENGRAVING CODE 9999'), bom)[1]
    assert not _candidate_score(dict(material, manufacturer_info='ELECTROSWITCH - 24PB52D'), bom)[1]


def test_family_dimensions_exclude_other_series():
    pages = ['E10 Series, Toggle Switches\nE10T106AS', 'E29 Series, Dimensions\n17 mm', 'E10 Series, Accessories\nDimensions 25 mm']
    assert related_mounting_pages(pages, [1]) == [3]


def test_scanned_pages_and_manual_selection(tmp_path):
    path = tmp_path / 'scan.pdf'
    with pymupdf.open() as doc:
        for _ in range(6):
            doc.new_page()
        doc.save(path)
    candidate = dict(path=str(path), pages_hint=[2], comparison_eligible=False)
    result = _report_page_evidence(candidate)
    assert result['pages_hint'] == [1, 2, 3, 4, 5, 6]
    assert not result['comparison_eligible']
    assert candidate['pages_hint'] == [2]
    assert _report_page_evidence(dict(candidate, manual=True))['pages_hint'] == [2]


def test_unitless_cutout_is_retained_for_review(tmp_path):
    path = tmp_path / 'cutout.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30, 30), 'Panel Mount (5.55H x 9.76W Cut-Out)')
        doc.save(path)
    result = _report_page_evidence(dict(path=str(path), pages_hint=[1], comparison_eligible=False))
    assert result['dimension_evidence'][0]['text'] == 'Panel Mount (5.55H x 9.76W Cut-Out)'
    assert 'confirm units' in result['dimension_evidence'][0]['status']
    assert not result['comparison_eligible']


def test_scope_keeps_counter_components_and_rejects_light_pushbutton(monkeypatch):
    from comparison.all_parts import scope_outline_parts
    import comparison.bom_outline
    counter = dict(location='H1L', description='COUNTER', manufacturer_info='H - 1')
    frame = dict(location='H1L', description='FRAME', manufacturer_info='H - 2')
    box = dict(location='H1L', description='CONNECTION BOX', manufacturer_info='H - 3')
    button = dict(location='S67', description='PUSHBUTTON', manufacturer_info='S - 4')
    rows = [counter, frame, box, button]
    tree = dict(outline=dict(path='outline.pdf', sha256='hash'), nodes=[
        dict(kind='nameplate', tag='NP4', nameplate=dict(text='H1L (OPERATION COUNTER)')),
        dict(kind='nameplate', tag='NP24', nameplate=dict(text='S67 INDICATION LIGHT')),
    ])
    project = dict(outline_organization=dict(tree=tree))
    monkeypatch.setattr(comparison.bom_outline, 'outline_pdf_targets', lambda project: [('NP4', {'bom': frame}), ('NP24', {'bom': button})])
    result = dict(sources=[], records=[dict(id=str(i), origin='BOM', bom=row, candidates=[]) for i,row in enumerate(rows)])
    scope_outline_parts(result, project)
    assert {r['bom']['description'] for r in result['records'] if r['origin']=='BOM'} == {'COUNTER','FRAME','CONNECTION BOX'}
    assert next(r for r in result['records'] if r['id']=='outline:NP24')['bom']['description'] == 'S67 INDICATION LIGHT'


def test_contents_pages_are_not_dimension_pages():
    contents = 'E10 Series\nContents\nDescription Page\nProduct Description . . . . . . . 47-2\nDimensions . . . . . . . . 47-5\nAccessories . . . . . . . 47-5'
    pages = [contents, 'E10 Series, Toggle Switches\nE10T106AS', 'E10 Series, Accessories\nDimensions 25 mm']
    assert related_mounting_pages(pages, [2]) == [3]


def test_same_device_rows_resolve_by_item_noun():
    from comparison.material_bom import compare_rows
    bom = [
        dict(item='117', location='H1L', description='COUNTER, 6 FIGURES, MANUAL RESET', manufacturer_info='HENGSTLER - 0 464 637'),
        dict(item='396', location='H1L', description='PANEL FRAME FOR COUNTER, BLACK', manufacturer_info='HENGSTLER - 1 405 491'),
        dict(item='398', location='H1L', description='CONNECTION BOX FOR COUNTER', manufacturer_info='HENGSTLER - 1 405 464'),
    ]
    material = dict(device='H1L', description='TOTALIZING COUNTER 0 464 110#125V DC 6 DIGITS', manufacturer_info='HENGSTLER - 0 464 175', confidence=1.0, source=dict(page=1))
    result = compare_rows([material], bom)[0]
    assert result['status'] == 'DIFFERENCE'
    assert result['bom']['item'] == '117'


def test_indication_light_links_suffixed_light_tag(monkeypatch):
    from comparison.all_parts import scope_outline_parts
    import comparison.bom_outline
    button = dict(location='S67', description='PUSHBUTTON, MOMENTARY, RED BUTTON', manufacturer_info='S - 1')
    lamp = dict(location='QZ1/CAM, S67/O', description='LED LAMP, INDICATING, BLUE', manufacturer_info='C3 - 2')
    tree = dict(outline=dict(path='outline.pdf', sha256='hash'), nodes=[
        dict(kind='nameplate', tag='NP3', nameplate=dict(text='S67 (CB MOTOR OVERRUN RESET)')),
        dict(kind='nameplate', tag='NP24', nameplate=dict(text='S67 (CB MOTOR OVERRUN RESET) INDICATION LIGHT')),
    ])
    monkeypatch.setattr(comparison.bom_outline, 'outline_pdf_targets', lambda project: [])
    result = dict(sources=[], records=[dict(id=str(i), origin='BOM', bom=row, candidates=[]) for i, row in enumerate([button, lamp])])
    scope_outline_parts(result, dict(outline_organization=dict(tree=tree)))
    tags = {r['bom']['description']: r['outline_tags'] for r in result['records']}
    assert tags == {'PUSHBUTTON, MOMENTARY, RED BUTTON': ['NP3'], 'LED LAMP, INDICATING, BLUE': ['NP24']}


def test_scanned_pages_use_cached_readings(tmp_path, monkeypatch):
    import json
    import comparison.all_parts as all_parts
    from input.pdf_dimensions import file_digest
    path = tmp_path / 'scan.pdf'
    with pymupdf.open() as doc:
        for _ in range(4):
            doc.new_page()
        doc.save(path)
    monkeypatch.setattr('input.pdf_folder_index.default_index_directory', lambda: tmp_path / 'state' / 'folder-index')
    folder = tmp_path / 'state' / 'pdf-cache' / (file_digest(path) + '-v7-auto-300')
    folder.mkdir(parents=True)
    texts = {1: 'Model 10VG7M', 2: 'Mounting Wall Mount VESA 75x75mm', 3: 'Connectivity', 4: '189 252.8'}
    for number, text in texts.items():
        count = 90 if number == 4 else 8
        folder.joinpath(f'page-{number}.json').write_text(json.dumps(dict(
            page=dict(text=[dict(text=text)], ocr_attempted=True), candidates=[{}] * count)))
    result = all_parts._report_page_evidence(dict(path=str(path), pages_hint=[1]))
    assert result['pages_hint'] == [1, 2, 4]
    assert result['dimension_pages'] == [4] and result['mounting_pages'] == [2]
    assert result['dimension_review_required']


def test_large_family_keeps_dimension_section_pages():
    pages = ['10250T Series, Selector Switch Components\n10250T101\nDimensions 1 in'] + [
        f'10250T Series, Components\nApproximate Dimensions {n} mm' for n in range(10)
    ] + ['10250T Series, Dimensions\nFigure 47-77. Approximate Dimensions 1.22 in']
    assert related_mounting_pages(pages, [1]) == [12]


def test_destination_labels_and_notes_are_not_components():
    from comparison.part_discovery import component_kind
    assert component_kind('TO LCC 05 (-Q02-2)') == 'information'
    assert component_kind('TO FUTURE LCC 01 (-Q01-1)') == 'information'
    assert component_kind('7. THE NAMEPLATES OF THE GROUND AND HIGH SPEED SWITCHES SHALL BE ON A') == 'information'
    assert component_kind('VOLTAGE TRANSFORMER -BA9') != 'information'
    # Pompano outline p. 12: an instruction that names equipment.
    assert component_kind('PRIOR TO PLACING CIRCUIT BREAKER BACK INTO SERVICE') == 'warning'
    assert component_kind('CIRCUIT BREAKER') == 'equipment:circuit_breaker'


def test_callout_repeating_a_nameplate_is_not_listed_twice(monkeypatch):
    from comparison.all_parts import scope_outline_parts
    import comparison.bom_outline
    tree = dict(outline=dict(path='outline.pdf', sha256='hash'), nodes=[
        dict(kind='nameplate', tag='CS-QZ1', nameplate=dict(text='DISCONNECT SWITCH 89-041'))])
    monkeypatch.setattr(comparison.bom_outline, 'outline_pdf_targets', lambda project: [])
    callout = lambda i, text: dict(id=str(i), origin='Outline component callout', bom=dict(description=text), candidates=[])
    result = dict(sources=[], records=[callout(1, 'DISCONNECT SWITCH 89-041'), callout(2, 'GROUND SWITCH 57-042')])
    scope_outline_parts(result, dict(outline_organization=dict(tree=tree)))
    assert [r['bom']['description'] for r in result['records'] if r['origin'] == 'Outline component callout'] == ['GROUND SWITCH 57-042']


def test_nameplate_tag_matches_bom_location_despite_separators(monkeypatch):
    # Westport: outline "143LR/52-04" (REMOTE / LOCAL SWITCH) is BOM "143LR-52-04".
    from comparison.all_parts import scope_outline_parts
    import comparison.bom_outline
    switch = dict(location='143LR-52-04', description='SERIES 24 CONTROL SWITCH, LOCAL- REMOTE',
                  manufacturer_info='ELECTROSWITCH - 24205C')
    other = dict(location='43B', description='SWITCH', manufacturer_info='E - 2')
    tree = dict(outline=dict(path='outline.pdf', sha256='hash'), nodes=[
        dict(kind='nameplate', tag='143LR/52-04', nameplate=dict(text='REMOTE / LOCAL SWITCH')),
        dict(kind='nameplate', tag='43BA', nameplate=dict(text='SELECTOR')),
    ])
    monkeypatch.setattr(comparison.bom_outline, 'outline_pdf_targets', lambda project: [])
    result = dict(sources=[], records=[dict(id=str(i), origin='BOM', bom=row, candidates=[])
                                       for i, row in enumerate([switch, other])])
    scope_outline_parts(result, dict(outline_organization=dict(tree=tree)))
    tags = {r['bom']['location']: r.get('outline_tags') for r in result['records']}
    assert tags['143LR-52-04'] == ['143LR/52-04']
    assert 'outline:143LR/52-04' not in {r['id'] for r in result['records']}
