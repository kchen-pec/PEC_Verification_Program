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
