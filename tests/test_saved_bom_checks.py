"""Saved checks reuse evidence without trusting filenames or selecting variants."""

from copy import deepcopy
import json
from pathlib import Path
import threading
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from comparison import bom_auto_compare as auto
from comparison.bom_check_cache import BomCheckCache, cache_key, rules_fingerprint
from comparison.bom_measurement_checks import comparison_sources, next_action
from comparison.bom_pdf_inventory import confirm_bom_pdf, validate_inventory
from input.pdf_dimensions import PdfExtractionCancelled
from test_bom_auto_compare import auto_project, make_tab
from test_bom_pdf_inventory import project_files, make_pdf
from test_dxf_regression import drawing
from test_bom_live_results import live_project
from test_bom_workflow import workflow, connected_project


def run(project, panel, directory, **options):
    return auto.compare_available_bom_pdfs(
        project, panel, cache_dir=directory, **options
    )


def test_same_drawing_in_one_run_compares_once_and_keeps_review_independent(auto_project):
    from input.dxf import extract_dxf
    from input.pdf_dimensions import file_digest
    from grouping.details import extract_detail_measurements

    project, panel = auto_project
    item = project['items'][0]
    source = auto.comparison_sources(item)[0][0]
    panel_data = extract_detail_measurements(extract_dxf(panel))
    digest = file_digest(panel)
    extracted = {}
    with patch.object(auto, 'compare_all_details', wraps=auto.compare_all_details) as compare:
        first = auto._compare_source(item, source, panel_data, panel, digest, extracted, None)
        second = auto._compare_source(item, dict(source, identity_confirmed=True), panel_data, panel, digest, extracted, None)
    assert compare.call_count == 1
    assert second['cache_hit']
    assert second['comparison'] == first['comparison']
    assert not first['source_pdf']['identity_confirmed']
    assert second['source_pdf']['identity_confirmed']
    second['comparison']['status'] = 'changed locally'
    assert first['comparison']['status'] != 'changed locally'


def test_second_run_reuses_all_results_and_preserves_numeric_review_boundary(
    auto_project, tmp_path
):
    project, panel = auto_project
    directory = tmp_path / "checks"
    cold = run(project, panel, directory)
    changes = []
    with patch.object(
        auto, "extract_part", side_effect=AssertionError("Extraction repeated")
    ), patch.object(
        auto,
        "compare_all_details",
        side_effect=AssertionError("Comparison repeated"),
    ):
        warm = run(
            project,
            panel,
            directory,
            on_result=changes.append,
            incremental_results=True,
        )
    assert warm["automatic_comparison"]["reused_pdfs"] == 2
    assert len(changes) == 2
    for before, after in zip(cold["items"], warm["items"]):
        check = after["candidate_comparisons"][0]
        assert check["cache_hit"]
        assert check["quality_status"] == "REVIEW"
        assert not check["source_pdf"]["identity_confirmed"]
        assert (
            check["comparison"]
            == before["candidate_comparisons"][0]["comparison"]
        )
        assert (
            check["measurements"]
            == before["candidate_comparisons"][0]["measurements"]
        )
    assert len(warm["items"]) == len(project["items"])
    validate_inventory(json.loads(json.dumps(warm)))


def test_pdf_content_change_invalidates_only_that_pdf_even_with_same_stat(
    auto_project, tmp_path
):
    import os

    project, panel = auto_project
    pdf = tmp_path / "CL-100R mounting.pdf"
    make_pdf(pdf, ["ALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT"])
    import pymupdf

    with pymupdf.open(pdf) as doc:
        for xref in doc[0].get_contents():
            doc.update_stream(xref, doc.xref_stream(xref), compress=False)
        uncompressed = doc.tobytes(no_new_id=True)
    pdf.write_bytes(uncompressed)
    project["items"][0]["candidates"] = [
        {"path": str(pdf), "score": 100, "reason": "Full model"}
    ]
    directory = tmp_path / "checks"
    assert (
        run(project, panel, directory)["items"][0]["measurement_comparison"][
            "status"
        ]
        == "PASS"
    )
    stat = pdf.stat()
    # Rewrite a same-length uncompressed text drawing, preserving its timestamp.
    content = pdf.read_bytes()
    assert b"2e383735" in content  # .875 in the drawing's text stream.
    changed = content.replace(b"2e383735", b"312e3235")  # 1.25
    # The content hash, rather than timestamp, is the authoritative identity.
    pdf.write_bytes(changed)
    os.utime(pdf, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert pdf.stat().st_size == stat.st_size
    result = run(project, panel, directory)
    assert result["items"][0]["measurement_comparison"]["status"] == "FAIL"
    assert not result["items"][0]["candidate_comparisons"][0].get("cache_hit")
    assert result["items"][1]["candidate_comparisons"][0]["cache_hit"]


def test_new_dxf_reuses_extracted_dimensions_but_recomputes_result(
    auto_project, tmp_path
):
    project, panel = auto_project
    directory = tmp_path / "checks"
    run(project, panel, directory)
    drawing(panel, ["1.25 DIA."])
    with patch.object(
        auto, "extract_part", side_effect=AssertionError("PDF should be reused")
    ), patch.object(
        auto, "compare_all_details", wraps=auto.compare_all_details
    ) as compare:
        result = run(project, panel, directory)
    assert compare.call_count == 2
    assert result["automatic_comparison"]["reused_pdfs"] == 0
    assert [i["measurement_comparison"]["status"] for i in result["items"]] == [
        "FAIL",
        "PASS",
    ]


@pytest.mark.parametrize(
    "change", ["pages", "dpi", "extraction-code", "comparison-code"]
)
def test_pages_settings_and_rules_invalidate_the_appropriate_layer(
    auto_project, tmp_path, monkeypatch, change
):
    project, panel = auto_project
    directory = tmp_path / "checks"
    run(project, panel, directory)
    if change == "pages":
        item = project["items"][0]
        auto.select_auto_pdf(item, item["candidates"][0]["path"], "2")
    elif change == "dpi":
        monkeypatch.setattr(auto, "EXTRACTION_DPI", 350)
    else:
        original = auto.rules_fingerprint
        kind = "extraction" if change == "extraction-code" else "comparison"
        monkeypatch.setattr(
            auto,
            "rules_fingerprint",
            lambda name: original(name) + ("changed" if name == kind else ""),
        )
    with patch.object(
        auto, "extract_part", wraps=auto.extract_part
    ) as extract, patch.object(
        auto, "compare_all_details", wraps=auto.compare_all_details
    ) as compare:
        result = run(project, panel, directory)
    assert (
        extract.call_count
        == {"pages": 1, "dpi": 2, "extraction-code": 2, "comparison-code": 0}[
            change
        ]
    )
    assert compare.call_count == (1 if change == "pages" else 2)
    if change == "pages":
        assert result["items"][0]["measurement_comparison"]["status"] == "FAIL"


def test_cached_identity_uses_current_review_and_changed_reviewed_pdf_is_rejected(
    auto_project, tmp_path
):
    project, panel = auto_project
    directory = tmp_path / "checks"
    run(project, panel, directory)
    item = project["items"][0]
    path = item["candidates"][0]["path"]
    confirm_bom_pdf(item, path, "1", "Checked correct model/revision")
    result = run(project, panel, directory)
    assert result["items"][0]["measurement_comparison"]["source_pdf"][
        "identity_confirmed"
    ]
    Path(path).write_bytes(Path(path).read_bytes() + b"\nchanged")
    assert (
        run(project, panel, directory)["items"][0]["measurement_comparison"][
            "status"
        ]
        == "ERROR / REVIEW"
    )


@pytest.mark.parametrize(
    "fault",
    [
        "truncated",
        "wrong-checksum",
        "malformed-record",
        "unwritable",
        "swapped-records",
    ],
)
def test_bad_cache_recomputes_without_losing_parts(
    auto_project, tmp_path, fault
):
    project, panel = auto_project
    directory = tmp_path / "checks"
    run(project, panel, directory)
    if fault == "unwritable":
        directory = tmp_path / "not-a-directory"
        directory.write_text("locked")
    elif fault == "swapped-records":
        for kind in ("extractions", "results"):
            records = list((directory / kind).glob("*.json"))
            first, second = [p.read_bytes() for p in records]
            records[0].write_bytes(second)
            records[1].write_bytes(first)
    else:
        for record in directory.rglob("*.json"):
            data = {"status": "PASS"}
            record.write_text(
                "{"
                if fault == "truncated"
                else json.dumps(
                    {
                        "data": data,
                        "key": record.stem,
                        "kind": record.parent.name,
                        "sha256": cache_key(data)
                        if fault == "malformed-record"
                        else "wrong",
                    }
                )
            )
    with patch.object(auto, "extract_part", wraps=auto.extract_part) as extract:
        result = run(project, panel, directory)
    assert extract.call_count == 2
    assert [i["measurement_comparison"]["status"] for i in result["items"]] == [
        "PASS",
        "FAIL",
    ]


def test_cache_hit_checks_cancel_and_source_changes(auto_project, tmp_path):
    project, panel = auto_project
    directory = tmp_path / "checks"
    run(project, panel, directory)
    event = threading.Event()
    event.set()
    with pytest.raises(PdfExtractionCancelled):
        run(project, panel, directory, cancel=event)
    original = BomCheckCache.read
    path = Path(project["items"][0]["candidates"][0]["path"])

    def changed(cache, kind, key):
        data = original(cache, kind, key)
        if kind == "results" and data and path.exists():
            path.write_bytes(path.read_bytes() + b"\nchanged")
        return data

    with patch.object(BomCheckCache, "read", changed):
        result = run(project, panel, directory)
    assert (
        result["items"][0]["measurement_comparison"]["status"]
        == "ERROR / REVIEW"
    )


def test_dxf_changed_mid_read_cannot_poison_cache_for_original_drawing(
    auto_project, tmp_path
):
    project, panel = auto_project
    original_bytes = panel.read_bytes()
    extract = auto.extract_dxf

    def changed(path):
        drawing(path, ["1.25 DIA."])
        return extract(path)

    directory = tmp_path / "checks"
    with patch.object(auto, "extract_dxf", changed):
        with pytest.raises(ValueError, match="changed during comparison"):
            run(project, panel, directory)
    panel.write_bytes(original_bytes)
    result = run(project, panel, directory)
    assert [i["measurement_comparison"]["status"] for i in result["items"]] == [
        "PASS",
        "FAIL",
    ]


def test_pdf_changed_then_restored_during_extraction_cannot_save_wrong_values(
    auto_project, tmp_path
):
    project, panel = auto_project
    item = project["items"][0]
    pdf = tmp_path / "CL-100R mounting.pdf"
    make_pdf(pdf, ["ALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT"])
    item["candidates"] = [
        {"path": str(pdf), "score": 100, "reason": "Full model"}
    ]
    original_bytes = pdf.read_bytes()
    extract = auto.extract_part

    def changed(path, number, **options):
        if Path(path) == pdf:
            make_pdf(pdf, ["ALL DIMENSIONS IN INCHES\n1.25 DIA.\nCUTOUT"])
            result = extract(path, number, **options)
            pdf.write_bytes(original_bytes)
            return result
        return extract(path, number, **options)

    directory = tmp_path / "checks"
    with patch.object(auto, "extract_part", changed):
        result = run(project, panel, directory)
    assert (
        result["items"][0]["measurement_comparison"]["status"]
        == "ERROR / REVIEW"
    )
    assert (
        run(project, panel, directory)["items"][0]["measurement_comparison"][
            "status"
        ]
        == "PASS"
    )


def test_fingerprint_tracks_the_running_extraction_and_comparison_code():
    import input.part

    rules_fingerprint.cache_clear()
    old = {
        kind: rules_fingerprint(kind) for kind in ("extraction", "comparison")
    }
    with patch.object(
        input.part.__loader__,
        "get_code",
        return_value=compile("changed = True", "changed", "exec"),
    ):
        rules_fingerprint.cache_clear()
        assert all(rules_fingerprint(kind) != old[kind] for kind in old)
    rules_fingerprint.cache_clear()
    assert all(rules_fingerprint(kind) == old[kind] for kind in old)


def test_fingerprint_ignores_what_else_the_process_holds():
    # The key must survive an app restart, where other code holds different
    # references to the same constants; a changed key re-runs every OCR tile.
    import gc
    import importlib
    from input.part_pdf_index import search_rules_fingerprint

    def fingerprints():
        rules_fingerprint.cache_clear()
        return [rules_fingerprint(k) for k in ("extraction", "ocr")] + [
            search_rules_fingerprint()
        ]

    before = fingerprints()
    names = ["ocr.engine", "input.pdf_dimensions", "input.pdf_search"]
    held = [
        value
        for name in names
        for code in gc.get_referents(*vars(importlib.import_module(name)).values())
        if hasattr(code, "co_consts")
        for value in (*code.co_consts, *code.co_names)
    ]
    assert held
    assert fingerprints() == before


def test_scan_mode_reuses_native_checks_and_retries_failed_ocr(
    live_project, tmp_path, monkeypatch
):
    project, panel = live_project
    directory = tmp_path / "checks"
    run(project, panel, directory)
    project["automatic_ocr"] = True
    failed = Mock(
        side_effect=RuntimeError("OCR unavailable: temporary failure")
    )
    monkeypatch.setattr("input.pdf_dimensions._ocr_tiles", failed)
    result = run(project, panel, directory)
    assert failed.call_count == 1
    assert result["items"][0]["measurement_comparison"]["cache_hit"]
    assert result["items"][1]["measurement_comparison"]["status"] != "PASS"
    run(project, panel, directory)
    assert failed.call_count == 2
    # A successful OCR attempt is reusable without changing review status.
    successful = Mock(return_value=iter([]))
    monkeypatch.setattr("input.pdf_dimensions._ocr_tiles", successful)
    run(project, panel, directory)
    # Empty recovered text remains a page issue, so it must not suppress retry.
    run(project, panel, directory)
    assert successful.call_count == 2


def test_no_candidates_has_a_missing_pdf_action(auto_project):
    project, _ = auto_project
    project["items"][0]["candidates"] = []
    label, reason = next_action(project["items"][0])
    assert label == "Missing PDF" and "another folder" in reason


def test_discovery_part_selects_the_canonical_part_across_workflow_tabs(workflow):
    root, frame = workflow
    row = next(
        row
        for row, location in frame.pdfs.locations.items()
        if location == (0, None)
    )
    assert frame.pdfs.tree.exists(row)
    frame.tabs.select(frame.pdfs)
    frame.pdfs.tree.selection_set(row)
    frame.pdf_selected()
    assert frame._selection["item"] == 0 and frame._selection["pdf"] == ""
    frame.navigate(frame.material)
    assert frame.material.table.selection()


def test_exact_mounting_sources_defer_generic_and_family_pdfs_but_keep_inventory(
    auto_project,
):
    project, _ = auto_project
    item = project["items"][0]
    candidates = [
        {"path": name, "score": score, "reason": "model"}
        for name, score in [
            ("ABC manual.pdf", 110),
            ("ABC.pdf", 100),
            ("ABC family mounting.pdf", 40),
            ("ABC mounting Rev A.pdf", 100),
            ("ABC cutout Rev B.pdf", 85),
        ]
    ]
    item["candidates"] = candidates
    before = deepcopy(item)
    sources, status = comparison_sources(item)
    assert {s["path"] for s in sources} == {
        "ABC mounting Rev A.pdf",
        "ABC cutout Rev B.pdf",
    }
    assert status == "CHOOSE PDF" and next_action(item)[0] == "Choose drawing"
    assert item == before
    item["auto_pdf"] = {"path": "ABC.pdf", "pages": [1]}
    assert comparison_sources(item)[0][0]["path"] == "ABC.pdf"


@pytest.mark.parametrize(
    "status,label,reason",
    [
        ("PASS", "Confirm model", "manufacturer model"),
        ("FAIL", "Measurement mismatch", "units"),
        ("NEEDS OCR", "Dimensions need review", "scanned"),
        ("NO DIMENSIONS", "Dimensions need review", "No usable"),
        ("PARTIAL MATCH", "Dimensions need review", "missing"),
        ("ERROR / REVIEW", "Dimensions need review", "Cannot open file"),
    ],
)
def test_actions_explain_each_measurement_result(
    auto_project, status, label, reason
):
    project, _ = auto_project
    check = (
        {"status": status, "error": "Cannot open file"}
        if status == "ERROR / REVIEW"
        else {"status": status}
    )
    action, explanation = next_action(project["items"][0], check)
    assert action == label and reason in explanation


def test_choice_group_keeps_pdf_selection_indexes_and_reason_visible(
    auto_project, tmp_path
):
    project, panel = auto_project
    item = project["items"][0]
    extra = tmp_path / "CL-100R Rev B.pdf"
    make_pdf(extra, ["ALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT"])
    item["candidates"].append(
        {"path": str(extra), "score": 100, "reason": "Full model"}
    )
    project = run(project, panel, tmp_path / "checks")
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        tab._queue_auto_compare = Mock()
        tab._queue_organize = Mock()
        tab._populate()
        row = tab.tree.get_children()[0]
        assert tab.tree.set(row, "status") == "Choose drawing"
        assert "revision" in tab.tree.set(row, "reason")
        group = f"{row}:choices"
        assert tab.tree.exists(group) and not tab.tree.item(group, "open")
        pdfs = tab.tree.get_children(group)
        assert len(pdfs) == 2
        chosen = next(r for r in pdfs if tab.locations[r][1] == 1)
        tab.tree.selection_set(chosen)
        assert tab._selection()[1]["path"] == str(extra)
        assert tab.tree.set(chosen, "status") == "Measurements match"
        assert "reason" in tab.tree["displaycolumns"]
        assert not item.get("auto_pdf")
    finally:
        root.destroy()
