"""Online links stay review placeholders outside the local PDF comparison path."""

from copy import deepcopy
import threading
import tkinter as tk
from unittest.mock import patch

import pymupdf
import pytest

from comparison.online_pdf import find_online_reference, attach_online_reference, browser_search_reference, valid_web_url
from comparison.bom_pdf_inventory import validate_inventory, build_bom_inventory
from input.pdf_dimensions import PdfExtractionCancelled
from test_bom_pdf_inventory import project_files
from test_bom_workflow import workflow, connected_project
from comparison.bom_auto_compare import available_source


ROW = {'part_number': 'W-654-852', 'manufacturer_info': 'C3CONTROLS - MRL125DLA-MPLLAR'}


def pdf_bytes(text):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((50, 50), text)
        return doc.tobytes()


def test_exact_model_pdf_becomes_unverified_url_reference():
    url = 'https://manufacturer.example/datasheet.pdf'
    result = find_online_reference(ROW, url,
                                   fetch=lambda u: (u, pdf_bytes('c3controls MRL125DLA-MPLLAR')))
    assert result['url'] == url and result['kind'] == 'pdf'
    assert result['verified'] is False
    assert result['matched_identifier'] == 'MRL125DLA-MPLLAR'
    assert 'MRL125DLA-MPLLAR' in browser_search_reference(ROW)['url']
    assert len(result['sha256']) == 64


@pytest.mark.parametrize('text', ['c3controls MRL125DLA-MPLLAR-X', 'OTHER MRL125DLA-MPLLAR', 'c3controls MRL125DLR-MPLLRD'])
def test_near_models_or_wrong_brand_never_become_placeholders(text):
    assert find_online_reference(ROW, 'https://maker.example/wrong.pdf',
                                 fetch=lambda u: (u, pdf_bytes(text))) is None


def test_exact_product_page_can_link_to_pdf_or_remain_labeled_page():
    page = 'https://maker.example/product'
    url = 'https://maker.example/datasheet.pdf'
    html = b'<p>c3controls MRL125DLA-MPLLAR</p><a href="/datasheet.pdf">Datasheet</a>'
    bodies = {page: html, url: pdf_bytes('c3controls MRL125DLA-MPLLAR')}
    result = find_online_reference(ROW, page, fetch=lambda u: (u, bodies[u]))
    assert result['url'] == url and result['kind'] == 'pdf'
    result = find_online_reference(ROW, page, fetch=lambda u: (u, html if u == page else b'not a matching document'))
    assert result['url'] == page and result['kind'] == 'product_page'


@pytest.mark.parametrize('url', [None, 'file:///C:/secret.pdf', 'http://example.com/a.pdf', 'https://127.0.0.1/a', 'https://192.168.1.1/a', 'https://user:password@example.com/a', 'https://example.com:8080/a'])
def test_only_public_https_urls_are_accepted(url):
    assert not valid_web_url(url)


def test_attachment_preserves_candidates_and_validates_saved_url(project_files, tmp_path):
    bom, root, _, _ = project_files
    project = build_bom_inventory(bom, [root], cache_path=tmp_path / 'text.sqlite', pdf_discovery_only=True)
    item = project['items'][0]
    with pytest.raises(ValueError, match='already has'):
        attach_online_reference(project, item['id'], 'https://maker.example/data.pdf')
    item['candidates'] = []
    item.pop('pdf_shortlist', None)
    before = deepcopy(project)
    result = attach_online_reference(project, item['id'], 'https://maker.example/data.pdf',
        fetch=lambda u: (u, pdf_bytes(item['bom']['part_number'])))
    assert project == before
    assert result['items'][0]['candidates'] == []
    assert result['items'][0]['online_reference']['verified'] is False
    validate_inventory(result)
    result['items'][0]['online_reference']['url'] = 'file:///C:/bad.pdf'
    with pytest.raises(ValueError, match='online'):
        validate_inventory(result)


def test_cancel_and_offline_attachment_are_safe():
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        find_online_reference(ROW, 'https://maker.example/data.pdf', cancel=cancel)
    project = {'items': [{'id': 'part', 'bom': ROW, 'required': True, 'candidates': []}]}
    before = deepcopy(project)
    def offline(*args, **kwargs):
        raise OSError('offline')
    with pytest.raises(OSError, match='offline'):
        attach_online_reference(project, 'part', 'https://maker.example/data.pdf', fetch=offline)
    assert project == before


def test_web_placeholder_opens_browser_survives_save_and_yields_to_local_pdf(workflow):
    import json
    _, frame = workflow
    tab = frame.pdfs
    item = tab.project['items'][0]
    local = deepcopy(item['candidates'])
    item['candidates'] = []
    item.pop('pdf_shortlist', None)
    item['online_reference'] = find_online_reference(
        item['bom'], 'https://maker.example/reference.pdf',
        fetch=lambda u: (u, pdf_bytes(item['bom']['part_number'])))
    assert item['online_reference']
    tab._populate()
    row = next(row for row in tab.online_rows if tab.locations[row][0] == 0)
    assert tab.tree.set(row, 'status') == 'No PDF found'
    assert 'review required' in tab.tree.item(row, 'text').lower()
    tab.tree.selection_set(row)
    with patch('webbrowser.open') as opened:
        assert tab._open()
    opened.assert_called_once_with(item['online_reference']['url'])
    assert available_source(item)[0] is None
    assert not item.get('confirmed_pdf')
    validate_inventory(json.loads(json.dumps(tab.project)))
    item['candidates'] = local
    tab._populate()
    assert not any(tab.locations[row][0] == 0 for row in tab.online_rows)


def test_browser_search_creates_missing_placeholders_and_opens_one_tab(workflow):
    _, frame = workflow
    tab = frame.pdfs
    for item in tab.project['items']:
        item['candidates'] = []
        item.pop('pdf_shortlist', None)
    tab._populate()
    row = next(row for row, location in tab.locations.items() if location == (0, None))
    tab.tree.selection_set(row)
    with patch('webbrowser.open') as opened:
        tab._find_online()
    opened.assert_called_once()
    missing = [item for item in tab.project['items'] if item['required']]
    assert missing and all(item['online_reference']['kind'] == 'search' for item in missing)
    assert all(not item.get('confirmed_pdf') for item in missing)
    validate_inventory(tab.project)


def test_redirect_validation_rejects_private_dns_addresses():
    from comparison.online_pdf import _public_url
    addresses = [(2, 1, 6, '', ('127.0.0.1', 443))]
    with patch('comparison.online_pdf.socket.getaddrinfo', return_value=addresses):
        with pytest.raises(ValueError, match='non-public'):
            _public_url('https://manufacturer.example/data.pdf')


@pytest.mark.parametrize('manufacturer,description,expected', [
    ('C3CONTROLS - CLAR', 'RED PILOT LIGHT LENS', '"CLAR" C3CONTROLS RED PILOT LIGHT LENS datasheet PDF'),
    ('C3CONTROLS - MRL125DLA- MPLLAR', 'PILOT LIGHT', '"MRL125DLA-MPLLAR" C3CONTROLS PILOT LIGHT datasheet PDF'),
    ('', 'PILOT LIGHT', 'PILOT LIGHT datasheet PDF'),
    ('ABB', 'PILOT LIGHT', 'ABB PILOT LIGHT datasheet PDF'),
    ('C3CONTROLS - W-654-852', 'PILOT LIGHT', 'C3CONTROLS PILOT LIGHT datasheet PDF'),
    ('PEC - 73-151-146-001', 'I/O PROCESSOR', 'PEC I/O PROCESSOR datasheet PDF'),
])
def test_browser_query_uses_public_identity_without_internal_part_numbers(manufacturer, description, expected):
    from urllib.parse import parse_qs, urlsplit
    reference = browser_search_reference(dict(ROW, manufacturer_info=manufacturer, description=description))
    assert parse_qs(urlsplit(reference['url']).query)['q'] == [expected]


def test_no_selection_does_not_search_first_missing_item(workflow):
    _, frame = workflow
    tab = frame.pdfs
    tab.tree.selection_remove(*tab.tree.selection())
    with patch('webbrowser.open') as opened:
        tab._find_online()
    opened.assert_not_called()
    assert 'Select' in tab.status.get()


@pytest.mark.parametrize('tag,label', [
    ('NP1', 'PUMPHREY #110525 (LR2)'),
    ('NP2', 'I/O PROCESSOR'),
    ('NP3', 'S67 (CB MOTOR OVERRUN RESET)'),
    ('NP4', 'H1L (OPERATION COUNTER)'),
    ('NP6', 'TO LCC 05 (-Q02-2)'),
    ('NP7', 'TO FUTURE LCC 01 (-Q01-1)'),
    ('NP8', 'TO LCC 07 (-Q03-1)'),
    ('NP9', 'VOLTAGE TRANSFORMER -BA9'),
    ('NP10', 'CAMERA'),
    ('NP11', 'CAMERA SELECTOR'),
    ('NP12', 'CAMERA ON/OFF'),
])
def test_unlinked_equipment_without_context_does_not_open_broad_search(workflow, tag, label):
    _, frame = workflow
    tab = frame.pdfs
    row = tab.tree.insert('', 'end', iid='unlinked-selection', text=f'{tag}: {label}')
    tab.group_locations[row] = {'kind': 'equipment', 'indexes': set(),
        'group': {'tag': tag, 'label': label}}
    tab.tree.selection_set(row)
    before = deepcopy(tab.project)
    with patch('webbrowser.open') as opened:
        tab._find_online()
    opened.assert_not_called()
    assert tab.project == before
    assert 'manufacturer/remarks' in tab.status.get()


def test_selected_second_bom_part_does_not_search_first(workflow):
    from urllib.parse import parse_qs, urlsplit
    _, frame = workflow
    tab = frame.pdfs
    other = deepcopy(tab.project['items'][0])
    other['id'] = 'second-part'
    other['bom'] = dict(other['bom'], part_number='W-999-111', manufacturer_info='FOXBORO - FBM201', description='I/O PROCESSOR')
    tab.project['items'].append(other)
    for item in tab.project['items']:
        item['candidates'] = []
        item.pop('pdf_shortlist', None)
    tab._populate()
    row = next(row for row, location in tab.locations.items() if location == (1, None))
    tab.tree.selection_set(row)
    with patch('webbrowser.open') as opened:
        tab._find_online()
    query = parse_qs(urlsplit(opened.call_args.args[0]).query)['q'][0]
    expected = parse_qs(urlsplit(browser_search_reference(tab.project['items'][1]['bom'])['url']).query)['q'][0]
    assert query == expected
    assert query != parse_qs(urlsplit(browser_search_reference(tab.project['items'][0]['bom'])['url']).query)['q'][0]


def test_internal_number_alone_is_not_a_public_search():
    with pytest.raises(ValueError, match='public'):
        browser_search_reference({'part_number': 'W-654-852', 'description': '', 'manufacturer_info': ''})


def test_saved_search_placeholder_rebuilds_old_internal_query(workflow):
    from urllib.parse import parse_qs, urlsplit
    _, frame = workflow
    tab = frame.pdfs
    item = tab.project['items'][0]
    item['candidates'] = []
    item.pop('pdf_shortlist', None)
    item['online_reference'] = browser_search_reference(item['bom'])
    item['online_reference']['url'] = 'https://www.google.com/search?q=W-654-852'
    tab._populate()
    row = next(row for row in tab.online_rows if tab.locations[row][0] == 0)
    tab.tree.selection_set(row)
    with patch('webbrowser.open') as opened:
        assert tab._open()
    query = parse_qs(urlsplit(opened.call_args.args[0]).query)['q'][0]
    assert 'W-654-852' not in query and item['bom']['part_number'] not in query
    assert opened.call_args.args[0] == item['online_reference']['url']


@pytest.mark.parametrize('label,manufacturer,remarks', [
    ('I/O PROCESSOR', 'SEL - 241101A3A3A3A2X1030', 'SEL-2411'),
    ('CAMERA', 'AXIS - P3265-LVE', 'CAM1'),
])
def test_unlinked_search_uses_bom_manufacturer_and_remarks(workflow, label, manufacturer, remarks):
    from urllib.parse import parse_qs, urlsplit
    _, frame = workflow
    tab = frame.pdfs
    candidate = deepcopy(tab.project['items'][0])
    candidate['id'] = 'context-row'
    candidate['bom'] = dict(candidate['bom'], description=label, manufacturer_info=manufacturer, location=remarks)
    tab.project['items'].append(candidate)
    row = tab.tree.insert('', 'end', iid='context-selection', text=label)
    tab.group_locations[row] = {'kind': 'equipment', 'indexes': set(), 'group': {'tag': 'NP2', 'label': label}}
    tab.tree.selection_set(row)
    before = deepcopy(tab.project)
    with patch('webbrowser.open') as opened:
        tab._find_online()
    query = parse_qs(urlsplit(opened.call_args.args[0]).query)['q'][0]
    assert manufacturer.split(' - ')[0] in query and manufacturer.split(' - ')[1] in query
    assert remarks in query and label in query
    assert candidate['bom']['part_number'] not in query
    assert tab.project == before


def test_context_resolution_uses_remarks_and_preserves_ambiguity():
    from comparison.online_pdf import equipment_search_rows
    row = dict(ROW, description='SEL-2411#J4HG, I/O PROCESSOR', location='SEL-2411', manufacturer_info='SEL - 241101A3A3A3A2X1030')
    project = {'items': [{'bom': row}], 'material_report': {'results': []}}
    assert equipment_search_rows(project, 'I/O PROCESSOR') == [row]
    assert equipment_search_rows(project, 'SEL-2411') == [row]
    a = dict(ROW, description='CAMERA', manufacturer_info='AXIS - P3265-LVE', location='CAM1')
    b = dict(a, manufacturer_info='BOSCH - NDE-5702', location='CAM2')
    project['items'] = [{'bom': a}, {'bom': b}]
    assert equipment_search_rows(project, 'CAMERA') == [a, b]
    assert equipment_search_rows(project, 'CAMERA CAM1') == [a]
    assert equipment_search_rows(project, 'CAMERA SELECTOR') == []
    project['items'] = []
    project['material_report']['results'] = [{'material': dict(a, device='CAM1')}]
    assert equipment_search_rows(project, 'CAMERA')[0]['manufacturer_info'] == a['manufacturer_info']


def test_internal_ids_in_remarks_stay_out_of_web_queries():
    from urllib.parse import parse_qs, urlsplit
    reference = browser_search_reference(dict(ROW, description='PILOT LIGHT W-654-852', remarks='W-654-852 CAM1'))
    query = parse_qs(urlsplit(reference['url']).query)['q'][0]
    assert 'W-654-852' not in query and 'CAM1' in query


def test_incomplete_material_search_context_reports_review_without_callback_error(workflow):
    _, frame = workflow
    tab = frame.pdfs
    row = tab.tree.insert('', 'end', iid='incomplete-material', text='CAMERA')
    tab.group_locations[row] = {'kind': 'material', 'group': {'tag': 'NP10', 'label': 'CAMERA'},
        'material': {'description': 'W-654-852', 'manufacturer_info': 'PEC - W-654-852', 'device': 'CAM1'}}
    tab.tree.selection_set(row)
    with patch('webbrowser.open') as opened:
        tab._find_online()
    opened.assert_not_called()
    assert 'public manufacturer model or description' in tab.status.get()


def test_fetch_connects_only_to_the_address_it_checked():
    from comparison.online_pdf import _connect_public

    private = [(2, 1, 6, '', ('10.0.0.5', 443))]
    with patch('comparison.online_pdf.socket.getaddrinfo', return_value=private):
        with pytest.raises(ValueError):
            _connect_public(('rebind.example', 443), 1)
    public = [(2, 1, 6, '', ('93.184.216.34', 443))]
    with patch('comparison.online_pdf.socket.getaddrinfo', return_value=public), \
         patch('comparison.online_pdf.socket.create_connection') as connect:
        _connect_public(('manufacturer.example', 443), 1)
    assert connect.call_args.args[0] == ('93.184.216.34', 443)
