"""A PDF with clearly no mounting dimensions loses to one that shows them."""

import pymupdf
import pytest

from comparison.all_parts import drop_undimensioned, inspect_references
from input.pdf_search import read_mounting_drawing


def pdf(path, text='', artwork=False, image=False):
    with pymupdf.open() as document:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)
        if artwork:
            for n in range(150):
                page.draw_line((72, 100 + n), (300, 100 + n))
        if image:
            pixels = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 40, 40), False)
            pixels.clear_with(128)
            page.insert_image((50, 100, 500, 700), pixmap=pixels)
        document.save(path)
    return str(path)


@pytest.mark.parametrize(
    'content, expected',
    [
        (dict(text='ACME Z9 ENGINEERING SPECIFICATION'), False),
        (dict(text='Dimensions', artwork=True), True),
        (dict(text='Dimensions'), None),  # a contents page
        (dict(image=True), None),  # a scan
        (dict(text='4.00\n2.50\nACME PLATE Z9'), None),  # plain plate drawing
        (dict(text='4.00"\n2.50 IN'), None),
        (dict(text='ACME Z9 REV 1.2'), False),
        (dict(text='ACME Z9', artwork=True), None),  # an unlabelled drawing
        (dict(text='Mounting instructions follow'), None),
    ],
)
def test_what_counts_as_showing_dimensions(tmp_path, content, expected):
    assert read_mounting_drawing(pdf(tmp_path / 'z.pdf', **content)) is expected


def test_only_a_clearly_bare_pdf_is_dropped():
    sheet = dict(path='sheet', mounting_drawing=True)
    bare = dict(path='bare', mounting_drawing=False, manual=True, catalogue_link={})
    bare['catalogue_link'] = {'path': 'bare'}
    unsure = dict(path='scan')
    approved = dict(bare, pdf_review={'status': 'approved'})
    added = dict(path='added', mounting_drawing=False, manual=True)
    assert drop_undimensioned([bare, sheet, unsure]) == [sheet, unsure]
    assert drop_undimensioned([bare, unsure]) == [bare, unsure]
    assert drop_undimensioned([approved, added, sheet]) == [approved, added, sheet]
    rejected = dict(sheet, rejected=True)
    assert drop_undimensioned([bare, rejected]) == [bare, rejected]


def test_a_search_records_the_signal(tmp_path):
    spec = pdf(tmp_path / 'spec.pdf', 'ACME Z9 ENGINEERING SPECIFICATION')
    sheet = pdf(tmp_path / 'sheet.pdf', 'Dimensions', artwork=True)
    item = dict(
        bom=dict(part_number='Q-1', manufacturer_info='ACME - ZZ900'),
        candidates=[dict(path=spec), dict(path=sheet)],
    )
    assert not inspect_references([item], tmp_path / 'text.sqlite')
    assert [c.get('mounting_drawing') for c in item['candidates']] == [False, True]
    assert not any(c['dimensional_pdf'] for c in item['candidates'])


@pytest.mark.parametrize(
    'size',
    [
        '4.00', '.875', '4.00 IN', '4.00 in.', '4.00 inch', '4.00 inches',
        '4.00 mm.', '4.00"', '4.00”', '4.00″', "4.00''", '.875 DIA.',
        'Ø4.00', '101,6', '4.00\xa0', '4.00\xa0in', 'R.25', '2X .25',
        '(4.00)', '4.00 [101.6]', '4.00±.01',
    ],
)
def test_ways_a_drawing_writes_a_bare_size(size):
    from input.pdf_search import BARE_DECIMAL

    assert len(BARE_DECIMAL.findall(f'{size}\n{size}\nACME')) == 2


@pytest.mark.parametrize(
    'line',
    ['ACME Z9 REV 1.2', '1,000', '4.00 VOLTS', 'SECTION 1.01', '12', '1/2'],
)
def test_prose_and_counts_are_not_bare_sizes(line):
    from input.pdf_search import BARE_DECIMAL

    assert not BARE_DECIMAL.findall(f'{line}\n{line}')


def test_an_unsure_reading_clears_a_stored_none(tmp_path):
    plate = pdf(tmp_path / 'plate.pdf', '4.00\n2.50\nACME PLATE Z9')
    item = dict(
        bom=dict(part_number='Q-1', manufacturer_info='ACME - ZZ900'),
        candidates=[dict(path=plate, mounting_drawing=False)],
    )
    assert not inspect_references([item], tmp_path / 'text.sqlite')
    assert 'mounting_drawing' not in item['candidates'][0]


@pytest.mark.parametrize(
    'line',
    [' ' * 50000 + 'x', ' 1.5' + ' \xa0' * 25000 + 'x', '1' * 50000],
    ids=['spaces', 'after-a-size', 'digits'],
)
def test_a_long_line_does_not_stall_the_size_pattern(line):
    import time
    from input.pdf_search import BARE_DECIMAL

    started = time.perf_counter()
    BARE_DECIMAL.findall(line)
    assert time.perf_counter() - started < 2
