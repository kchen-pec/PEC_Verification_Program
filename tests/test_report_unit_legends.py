"""Unit legends must survive cached extraction without approving measurements."""

import json

import pytest

from input.pdf_dimensions import _page_units, extract_pdf_dimensions, file_digest
from parsing.pdf_dimensions import alternate_units, declared_units
from test_bom_pdf_inventory import make_pdf


@pytest.mark.parametrize(
    'text, expected',
    [
        ('Dimensions (mm, inches)', ('mm', 'inch')),
        ('Dimensions [mm]', ('mm', None)),
        ('Dimensions (inches, mm)', ('inch', 'mm')),
        ('Inputs 125 VDC, housing 5 inches', (None, None)),
        ('Dimensions (mm, inches)\nALL DIMENSIONS IN INCHES', (None, None)),
    ],
)
def test_explicit_dimension_captions(text, expected):
    assert (declared_units(text), alternate_units(text)) == expected


def item(text, y, x=10):
    return dict(
        text=text,
        bbox=[x, y, x + 40, y + 10],
        method='native_text',
        confidence=None,
    )


def test_spatial_unit_legend_does_not_depend_on_ocr_reading_order():
    items = [
        item('LEGEND', 10),
        item('7.36', 200),
        item('(mm)', 43),
        item('in', 30),
    ]
    assert _page_units(items) == ('inch', 'mm')
    items[-1]['bbox'] = [300, 30, 340, 40]
    assert _page_units(items) == (None, None)


def test_conflicting_unit_legends_stay_unresolved():
    items = [
        item('LEGEND', 10),
        item('in', 30),
        item('(mm)', 43),
        item('LEGEND', 100),
        item('mm', 120),
        item('(in)', 133),
    ]
    assert _page_units(items) == (None, None)


def test_cutout_dimensions_in_a_sentence_are_kept_as_two_unapproved_values(
    tmp_path,
):
    pdf = tmp_path / 'hmi.pdf'
    make_pdf(
        pdf,
        ['Dimensions of the installation cutout: 130.8 +/-1 mm x 86.8 +/-1 mm'],
    )
    result = extract_pdf_dimensions(pdf, 'HMI', ocr_mode='never')
    sizes = [
        c
        for c in result['unresolved_dimensions']
        if c.get('feature') == 'cutout'
    ]
    assert [c['value'] for c in sizes] == [130.8, 86.8]
    assert all(c['unit'] == 'mm' and c['tolerance']['plus'] == 1 for c in sizes)
    assert all(not c['verified'] for c in sizes)


def test_old_cached_readings_get_explicit_units_without_running_ocr(
    tmp_path, monkeypatch
):
    pdf, cache = tmp_path / 'dimension-sheet.pdf', tmp_path / 'cache'
    make_pdf(pdf, ['LEGEND\nin\n(mm)\n5.47\n(139.0)\n7.36'])
    monkeypatch.setattr(
        'input.pdf_dimensions._ocr_tiles', lambda *a, **k: iter([])
    )
    extract_pdf_dimensions(pdf, 'controller', cache_dir=cache)
    (folder,) = cache.glob(f'{file_digest(pdf)}-v8-auto-300-*')
    target = folder / 'page-1.json'
    saved = json.loads(target.read_text(encoding='utf-8'))
    saved['page'].update(declared_unit=None, alternate_unit=None)
    for candidate in saved['candidates']:
        candidate['unit'] = None
        candidate['review_reasons'].append('Unit is not established')
    target.write_text(json.dumps(saved), encoding='utf-8')

    def no_read(*a, **k):
        raise AssertionError('Completed source observations must be reused')

    monkeypatch.setattr('input.pdf_dimensions._native', no_read)
    monkeypatch.setattr('input.pdf_dimensions._ocr_tiles', no_read)
    result = extract_pdf_dimensions(pdf, 'controller', cache_dir=cache)
    assert result['pages'][0]['cache_hit']
    assert result['pages'][0]['declared_unit'] == 'inch'
    assert {c['unit'] for c in result['unresolved_dimensions']} == {
        'inch',
        'mm',
    }
    assert all(
        not c['verified'] and c['status'] == 'REVIEW'
        for c in result['unresolved_dimensions']
    )


def test_fast_pass_reuses_completed_scan_readings_without_new_ocr(
    tmp_path, monkeypatch
):
    pdf, cache = tmp_path / 'scan.pdf', tmp_path / 'cache'
    make_pdf(pdf, ['scan'])
    monkeypatch.setattr(
        'input.pdf_dimensions._ocr_tiles',
        lambda *a, **k: iter([item('5.47 inch', 10), item('7.36 inch', 30)]),
    )
    first = extract_pdf_dimensions(
        pdf, 'controller', ocr_mode='auto', cache_dir=cache
    )

    def forbidden(*a, **k):
        raise AssertionError('Fast checking must not start OCR')

    monkeypatch.setattr('input.pdf_dimensions._ocr_tiles', forbidden)
    monkeypatch.setattr('input.pdf_dimensions._native', forbidden)
    result = extract_pdf_dimensions(
        pdf, 'controller', ocr_mode='cached', cache_dir=cache
    )
    assert result['pages'][0]['cache_hit']
    assert result['unresolved_dimensions'] == first['unresolved_dimensions']
    assert all(
        not value['verified'] for value in result['unresolved_dimensions']
    )


def test_fast_pass_with_no_saved_scan_stays_native_only(tmp_path, monkeypatch):
    pdf = tmp_path / 'scan.pdf'
    make_pdf(pdf, ['scan'])
    monkeypatch.setattr(
        'input.pdf_dimensions._ocr_tiles',
        lambda *a, **k: pytest.fail('New OCR was not requested'),
    )
    result = extract_pdf_dimensions(
        pdf, 'controller', ocr_mode='cached', cache_dir=tmp_path / 'cache'
    )
    assert not result['pages'][0]['ocr_attempted']
    assert result['pages'][0]['needs_ocr']


def test_database_report_reuses_completed_scans_without_starting_ocr(
    tmp_path, monkeypatch
):
    from comparison.all_parts import report_reference

    pdf, cache = tmp_path / 'mounting.pdf', tmp_path / 'pdf-cache'
    make_pdf(pdf, ['scan', 'Instructions only'])
    monkeypatch.setattr(
        'input.pdf_dimensions._ocr_tiles',
        lambda *a, **k: iter([item('PANEL CUTOUT', 10), item('5.47 inch', 30)]),
    )
    extract_pdf_dimensions(pdf, 'controller', pages=[1], cache_dir=cache)
    monkeypatch.setattr(
        'input.pdf_folder_index.default_index_directory',
        lambda: tmp_path / 'folder-index',
    )
    monkeypatch.setattr(
        'input.pdf_dimensions._ocr_tiles',
        lambda *a, **k: pytest.fail('Report export must not start OCR'),
    )
    candidate = dict(
        path=str(pdf), manual=True, part_document=True, pages_hint=[1]
    )
    row = dict(
        id='1', bom=dict(part_number='controller'), candidates=[candidate]
    )
    selected = report_reference(row, [tmp_path])
    assert selected['dimensional_pdf']
    assert not selected.get('verified')
    assert 'dimensional_pdf' not in candidate
    candidate['pages_hint'] = [2]
    selected = report_reference(row, [tmp_path])
    assert selected['dimension_review_required']
    assert selected['pages_hint'] == [2]
    assert not selected['dimensional_pdf']
    candidate['pages_hint'] = [1]
    pdf.unlink()
    make_pdf(pdf, ['A different product'])
    selected = report_reference(row, [tmp_path])
    assert selected['dimension_review_required']
    assert not selected['dimensional_pdf']


def test_changed_parser_rules_do_not_reuse_old_page_cache(tmp_path, monkeypatch):
    pdf, cache = tmp_path / 'dimension-sheet.pdf', tmp_path / 'cache'
    make_pdf(pdf, ['LEGEND\nin\n(mm)\n5.47\n(139.0)\n7.36'])
    monkeypatch.setattr(
        'input.pdf_dimensions._ocr_tiles', lambda *a, **k: iter([])
    )
    extract_pdf_dimensions(pdf, 'controller', cache_dir=cache)
    monkeypatch.setattr(
        'comparison.bom_check_cache.rules_fingerprint', lambda kind: 'f' * 64
    )
    extract_pdf_dimensions(pdf, 'controller', cache_dir=cache)
    assert len(list(cache.glob(f'{file_digest(pdf)}-v8-auto-300-*'))) == 2
