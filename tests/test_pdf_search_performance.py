"""Search reuse, completeness and cancellation regressions."""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from input.bom_lookup import candidate_matches
from input.pdf_catalogue import PdfCatalogue
from input.pdf_dimensions import PdfExtractionCancelled
from input.pdf_search import relevant_text_paths, search_pdf_text
from test_bom_pdf_inventory import make_pdf


def item(
    number="W-123-456",
    manufacturer="ELECTROSWITCH 2438",
    description="CONTROL SWITCH",
):
    return {
        "bom": {
            "part_number": number,
            "manufacturer_info": manufacturer,
            "description": description,
        },
        "candidates": [],
    }


def test_catalogue_shares_folder_metadata_and_preserves_duplicates(tmp_path):
    paths = [tmp_path / f"Drawing {n}.pdf" for n in range(1000)]
    paths.append(paths[0])
    catalogue = PdfCatalogue(paths)
    assert list(catalogue) == paths
    assert len(catalogue) == 1001
    assert all(
        r.folder is catalogue.records[0].folder for r in catalogue.records
    )
    assert all(
        r.folder_text is catalogue.records[0].folder_text
        for r in catalogue.records
    )


def test_shared_filename_filter_preserves_boundaries_folders_order_and_duplicates(tmp_path):
    paths = [
        tmp_path / 'W-123-456' / 'unrelated.pdf',
        tmp_path / 'Electro Switch 2438-A mounting.pdf',
        tmp_path / 'ABCD2438AXYZ.pdf',
        tmp_path / 'W-123-4567' / 'unrelated.pdf',
        tmp_path / '...pdf',
        tmp_path / 'drawing 12.pdf',
        tmp_path / '3456 drawing.pdf',
        tmp_path / 'unrelated.pdf',
    ]
    paths.append(paths[1])
    catalogue = PdfCatalogue(paths)
    row = item(manufacturer='ELECTROSWITCH 2438A')['bom']
    matches = candidate_matches(row, catalogue)
    assert [match['path'] for match in matches] == [
        str(paths[1]), str(paths[1]), str(paths[0])
    ]
    assert matches[0]['score'] == 100
    assert matches[-1]['lookup_kind'] == 'folder'
    assert candidate_matches(item('W-123456', '', '')['bom'], catalogue) == []
    assert candidate_matches(item('W-999999', '', '')['bom'], catalogue) == []


def test_shared_filename_filter_handles_empty_library_and_compact_names(tmp_path):
    assert candidate_matches(item()['bom'], PdfCatalogue([])) == []
    catalogue = PdfCatalogue([tmp_path / '...pdf', tmp_path / '2438-A.pdf'])
    row = item(manufacturer='ELECTROSWITCH 2438A')['bom']
    assert [match['path'] for match in candidate_matches(row, catalogue)] == [
        str(tmp_path / '2438-A.pdf')
    ]


def test_supplier_filter_keeps_punctuation_and_mixed_library_coverage(tmp_path):
    paths = [
        tmp_path / 'mixed' / 'ELECTRO SWITCH catalog.pdf',
        tmp_path / 'mixed' / 'ABB - catalog.pdf',
        tmp_path / 'mixed' / '918.pdf',
        tmp_path / 'other' / 'mounting by ELECTRO SWITCH.pdf',
        tmp_path / 'other' / 'HOLIDAY.pdf',
    ]
    assert relevant_text_paths([item(), item('W-999-000', 'ABB CL-100R')], paths) == paths[:4]


def test_unnamed_mounting_drawings_are_searched_without_reading_unrelated_files(tmp_path):
    paths = [tmp_path / name for name in ('Drawing 918 mounting.pdf', 'Panel cutout.pdf', 'panel_drilling_dimensions.pdf', 'Holiday photos.pdf')]
    assert relevant_text_paths([item()], paths) == paths[:3]


def test_unnamed_mounting_pdf_finds_model_from_contents_and_reuses_cache(tmp_path):
    path = tmp_path / 'drawing_918_mounting.pdf'
    make_pdf(path, ['ELECTROSWITCH 2438 MOUNTING DIMENSIONS'])
    first = item()
    paths = relevant_text_paths([first], [path])
    report = {}
    cache = tmp_path / 'search.sqlite'
    assert not search_pdf_text([first], paths, cache, report=report)
    assert first['candidates'][0]['path'] == str(path)
    assert report['matches_added'] == 1
    second = item()
    assert not search_pdf_text([second], paths, cache, report=report)
    assert report['cache_hits'] == 1
    assert second['candidates'] == first['candidates']


def test_repeated_bom_models_scan_each_identifier_once_per_pdf(tmp_path):
    from input import pdf_search

    path = tmp_path / 'mounting.pdf'
    make_pdf(path, ['ELECTROSWITCH 2438 MOUNTING', 'ELECTROSWITCH 2438 DIMENSIONS'])
    original = pdf_search._text_pattern
    calls = []

    class CountedPattern:
        def __init__(self, value):
            self.compiled = original(value)
            self.pattern = self.compiled.pattern
            self.flags = self.compiled.flags

        def search(self, text):
            calls.append(self.pattern)
            return self.compiled.search(text)

    with patch.object(pdf_search, '_text_pattern', CountedPattern):
        single = item()
        search_pdf_text([single], [path], tmp_path / 'search.sqlite')
        baseline = len(calls)
        calls.clear()
        repeated = [item() for _ in range(200)]
        search_pdf_text(repeated, [path], tmp_path / 'search.sqlite')
    assert baseline > 0 and len(calls) == baseline
    assert all(row['candidates'] == single['candidates'] for row in repeated)


def test_repeated_filename_lookups_scan_catalogue_once_and_keep_edits_independent(tmp_path):
    class CountedRecords(list):
        scans = 0

        def __iter__(self):
            self.scans += 1
            return super().__iter__()

    catalogue = PdfCatalogue([tmp_path / f'73-151-146-001 mounting {n}.pdf' for n in range(1000)])
    catalogue.records = CountedRecords(catalogue.records)
    row = item('73-151-146-001')['bom']
    first = candidate_matches(row, catalogue, limit=1)
    first[0]['reason'] = 'Manual edit'
    first[0]['manual'] = True
    for _ in range(200):
        matches = candidate_matches(dict(row, location='01D2'), catalogue)
        assert len(matches) == 1000
        assert not matches[0].get('manual')
        assert matches[0]['reason'] != 'Manual edit'
    assert catalogue.records.scans == 1


def test_filename_reuse_keeps_description_rules_and_cancellation(tmp_path):
    import threading

    catalogue = PdfCatalogue([tmp_path / 'PLC mounting.pdf', tmp_path / 'HMI mounting.pdf'])
    row = item('W-100-200', '', 'PROGRAMMABLE LOGIC CONTROLLER')['bom']
    first = candidate_matches(row, catalogue)
    second = candidate_matches(dict(row, description='HUMAN MACHINE INTERFACE'), catalogue)
    assert first[0]['path'].endswith('PLC mounting.pdf')
    assert second[0]['path'].endswith('HMI mounting.pdf')
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        candidate_matches(row, catalogue, cancel=cancel)


def test_reused_catalogue_keeps_exact_candidates_including_w_numbers(tmp_path):
    paths = [
        tmp_path / name
        for name in (
            "W-123-456.pdf",
            "Electroswitch 2438 mounting.pdf",
            "2438.pdf",
            "73-151-146-001 plate.pdf",
            "HMI drilling.pdf",
            "OHMITE.pdf",
        )
    ]
    catalogue = PdfCatalogue(paths)
    for row in (
        item()["bom"],
        item("73-151-146-001", "")["bom"],
        item("HMI", "", "HMI")["bom"],
    ):
        assert candidate_matches(row, catalogue) == candidate_matches(
            row, paths
        )
    assert paths[0].as_posix() in [
        Path(c["path"]).as_posix()
        for c in candidate_matches(item()["bom"], catalogue)
    ]
    assert len(list(catalogue)) == len(paths)


def test_supplier_ancestor_checked_once_per_folder(monkeypatch, tmp_path):
    from input import pdf_search

    original = pdf_search._text_pattern
    matches = []

    class Pattern:

        def __init__(self, value):
            self.pattern = original(value)

        def match(self, value):
            matches.append(value)
            return self.pattern.match(value)

        def search(self, value):
            return self.pattern.search(value)

    monkeypatch.setattr(pdf_search, "_text_pattern", Pattern)
    paths = [
        tmp_path / "Electroswitch" / "nested" / f"drawing {n}.pdf"
        for n in range(1000)
    ]
    assert relevant_text_paths([item()], PdfCatalogue(paths)) == paths
    assert matches.count("ELECTROSWITCH") == 1
    # Both accepted vendor spellings are tested once for this folder.
    assert matches.count("NESTED") == 2


@pytest.mark.parametrize("phase", ["catalogue", "filename", "shortlist"])
def test_large_search_cancels_inside_pass(tmp_path, phase):
    paths = [tmp_path / f"drawing {n}.pdf" for n in range(2000)]
    cancel = Mock()
    cancel.is_set.side_effect = [False, True]
    with pytest.raises(PdfExtractionCancelled):
        if phase == "catalogue":
            PdfCatalogue(paths, cancel=cancel)
        elif phase == "filename":
            candidate_matches(item()["bom"], PdfCatalogue(paths), cancel=cancel)
        else:
            relevant_text_paths([item()], PdfCatalogue(paths), cancel=cancel)


def test_repeated_content_hits_do_not_duplicate_or_replace_manual_pdf(tmp_path):
    path = tmp_path / "supplier.pdf"
    make_pdf(path, ["ELECTROSWITCH 2438"])
    selected = item()
    manual = {
        "path": str(path),
        "score": 10,
        "reason": "Chosen by reviewer",
        "manual": True,
    }
    selected["candidates"] = [manual]
    report = {}
    search_pdf_text(
        [selected], [path, path], tmp_path / "cache.sqlite", report=report
    )
    assert selected["candidates"] == [manual]
    assert manual["reason"] == "Chosen by reviewer"
    assert report["pdfs_read"] == 2 and report["cache_hits"] == 1
    assert report["matches_added"] == 0
    selected["candidates"] = []
    search_pdf_text(
        [selected], [path, path], tmp_path / "cache.sqlite", report=report
    )
    assert len(selected["candidates"]) == report["matches_added"] == 1


def test_family_references_check_each_supplier_once_per_pdf(tmp_path, monkeypatch):
    from input import pdf_search

    paths = [tmp_path / f'catalogue {n}.pdf' for n in range(3)]
    for path in paths:
        make_pdf(path, ['ABB SUPPLIER RELAY CATALOGUE'])
    original = pdf_search._text_pattern
    scans = []

    class CountedPattern:
        def __init__(self, value):
            self.value = value
            self.compiled = original(value)
            self.pattern, self.flags = self.compiled.pattern, self.compiled.flags

        def search(self, text):
            if self.value == 'ABB':
                scans.append(text)
            return self.compiled.search(text)

    monkeypatch.setattr(pdf_search, '_text_pattern', CountedPattern)
    rows = [item('W-100', 'ABB - CL-100R', 'RELAY') for _ in range(100)]
    errors = search_pdf_text(
        rows, paths, tmp_path / 'text.sqlite', allow_model_ocr=False,
        include_family_references=True, include_excluded=True,
    )
    assert not errors
    assert len(scans) == len(paths)
    assert all(len(row['candidates']) == len(paths) for row in rows)
    assert all(c['comparison_eligible'] is False for row in rows for c in row['candidates'])


def test_supplier_match_cache_is_separate_for_each_pdf(tmp_path):
    branded, other = tmp_path / 'ABB guide.pdf', tmp_path / 'other.pdf'
    for path in [branded, other]:
        make_pdf(path, ['SUPPLIER RELAY CATALOGUE'])
    rows = [item('W-100', 'ABB - CL-100R', 'RELAY') for _ in range(3)]
    assert not search_pdf_text(
        rows, [branded, other], tmp_path / 'text.sqlite',
        allow_model_ocr=False, include_family_references=True, include_excluded=True,
    )
    assert all([c['path'] for c in row['candidates']] == [str(branded)] for row in rows)
