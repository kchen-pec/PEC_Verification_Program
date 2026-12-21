"""Damaged saved caches are misses; the work is redone, never crashed."""

from comparison.bom_check_cache import BomCheckCache
from input.pdf_mounting import load_area, _area_path

DEEP = '[' * 100000 + ']' * 100000


def test_deeply_nested_bom_check_file_is_a_miss(tmp_path):
    cache = BomCheckCache(tmp_path)
    for kind in ('extractions', 'results'):
        (tmp_path / kind).mkdir(exist_ok=True)
        (tmp_path / kind / 'k.json').write_text(DEEP, encoding='utf-8')
        assert cache._load(kind, 'k') is None


def test_deeply_nested_mounting_area_is_a_miss(tmp_path):
    _area_path('d', 'i', tmp_path).write_text(DEEP, encoding='utf-8')
    assert load_area('d', 'i', tmp_path) is None


def test_pdf_page_cache_with_wrong_shape_is_recomputed(tmp_path):
    import pymupdf
    from input.pdf_dimensions import extract_pdf_dimensions
    pdf = tmp_path / 'a.pdf'
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), '1.000')
    doc.save(pdf)
    cache = tmp_path / 'pdf-cache'
    first = extract_pdf_dimensions(pdf, 'P1', cache_dir=cache, ocr_mode='never')
    files = list(cache.rglob('page-1.json'))
    assert files
    for bad in ('{"page": [], "candidates": []}', DEEP):
        files[0].write_text(bad, encoding='utf-8')
        assert len(extract_pdf_dimensions(pdf, 'P1', cache_dir=cache, ocr_mode='never')) == len(first)


def test_huge_number_in_text_is_unresolved_not_a_crash():
    from parsing.pdf_dimensions import parse_annotation
    parse_annotation('Ø' + '9' * 400)  # must not raise OverflowError


def test_assignment_key_differs_across_reports_and_reference_pdfs():
    from detail_assignment_ui import assignment_key
    base = {'path': 'p.pdf', 'prepared_sha256': 'a', 'report_sha256': 'r1',
            'report_row': {'id': 1, 'reference_pdf': {'sha256': 's1', 'pages': [1]}}}
    other_report = dict(base, report_sha256='r2')
    other_ref = dict(base, report_row={'id': 1, 'reference_pdf': {'sha256': 's2', 'pages': [1]}})
    assert len({assignment_key(base), assignment_key(other_report), assignment_key(other_ref)}) == 3
