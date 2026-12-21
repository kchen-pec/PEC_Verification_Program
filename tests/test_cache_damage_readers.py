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
