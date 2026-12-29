import pymupdf
import pytest

from input.bom_tables import extract_bom_rows

COLUMNS = {'item': 40, 'qty': 90, 'pn': 140, 'desc': 260, 'loc': 460}


def page_with(lines):
    document = pymupdf.open()
    page = document.new_page()
    y = 60
    headings = [('item', 'ITEM'), ('qty', 'QTY'), ('pn', 'PART NUMBER'),
                ('desc', 'DESCRIPTION'), ('loc', 'LOCATION')]
    for key, text in headings:
        page.insert_text((COLUMNS[key], y), text, fontsize=9)
    for row in lines:
        y += 16
        for key, text in row.items():
            page.insert_text((COLUMNS[key], y), text, fontsize=9)
    return document


def row(item, qty, pn, desc):
    return dict(item=item, qty=qty, pn=pn, desc=desc, loc='X1')


def test_rows_after_a_mid_table_note_are_not_silently_dropped():
    document = page_with([
        row('1', '2', 'P-100', 'RELAY'),
        row('2', '1', 'P-200', 'BREAKER'),
        dict(item='NOTE:', desc='ITEMS BELOW SUPPLIED BY CUSTOMER'),
        row('3', '4', 'P-300', 'PUSHBUTTON'),
    ])
    with pytest.raises(ValueError, match='review the PDF'):
        extract_bom_rows(document)


def test_a_note_after_the_last_row_still_ends_the_table():
    document = page_with([
        row('1', '2', 'P-100', 'RELAY'),
        row('2', '1', 'P-200', 'BREAKER'),
        dict(item='NOTES:', desc='ALL PARTS ROHS COMPLIANT'),
    ])
    assert [r['part_number'] for r in extract_bom_rows(document)] == [
        'P-100', 'P-200']


@pytest.mark.parametrize('position', [0, 1, 2])
def test_a_part_row_without_an_item_number_stops_the_read(position):
    lines = [row('1', '2', 'P-100', 'RELAY'), row('2', '1', 'P-200', 'BREAKER')]
    lines.insert(position, row('', '4', 'P-300', 'FUSE'))
    with pytest.raises(ValueError, match='P-300 has no readable item number'):
        extract_bom_rows(page_with(lines))


def test_a_marked_item_number_is_a_row_of_its_own():
    document = page_with([
        row('1*', '2', 'P-100', 'RELAY'),
        row('2', '1', 'P-200', 'BREAKER'),
    ])
    assert [(r['item'], r['part_number']) for r in extract_bom_rows(document)] == [
        ('1*', 'P-100'), ('2', 'P-200')]


@pytest.mark.parametrize('quantity', ['0.5', 'AR', '4EA', '(4)'])
def test_an_unnumbered_row_stops_whatever_its_quantity_looks_like(quantity):
    document = page_with([
        row('1', '2', 'P-100', 'RELAY'), row('', quantity, 'P-300', 'FUSE')])
    with pytest.raises(ValueError, match='P-300 has no readable item number'):
        extract_bom_rows(document)


@pytest.mark.parametrize('lines', [
    [dict(item='SECTION', qty='2', pn='MAIN DOOR'),
     row('1', '2', 'P-100', 'RELAY'),
     dict(item='PANEL', qty='2', pn='ENCLOSURE'),
     row('2', '1', 'P-200', 'BREAKER')],
    [dict(item='1', pn='P-100', desc='RELAY', loc='X1'),
     dict(qty='2', pn='-A2'),
     row('2', '1', 'P-200', 'BREAKER')],
    [row('1', '2', 'P-100', 'RELAY'), row('2', '1', 'P-200', 'BREAKER'),
     dict(item='NOTES: 1*', desc='CUSTOMER SUPPLIED')],
], ids=['section headings', 'quantity below its item', 'note naming a mark'])
def test_layouts_that_are_not_unnumbered_rows_still_read(lines):
    rows = extract_bom_rows(page_with(lines))
    assert [r['item'] for r in rows] == ['1', '2']
