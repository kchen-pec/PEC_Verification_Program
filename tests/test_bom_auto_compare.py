"""Available PDFs trigger comparison, without approving guesses or dropping rows."""

from copy import deepcopy
import gc
import json
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_auto_compare import (
    available_source,
    compare_available_bom_pdfs,
    comparison_evidence_text,
    comparison_request_key,
    select_auto_pdf,
)
from comparison.bom_pdf_inventory import (
    build_bom_inventory,
    confirm_bom_pdf,
    validate_inventory,
    prepare_bom_comparison,
)
from input.part import extract_part
from input.pdf_dimensions import PdfExtractionCancelled
from test_bom_pdf_inventory import make_pdf, project_files
from test_dxf_regression import drawing


@pytest.fixture
def auto_project(project_files, tmp_path, monkeypatch):
    bom, folder, _, panel = project_files
    drawing(panel, [".875 DIA."])
    project = build_bom_inventory(
        bom, [folder], search_text=True, cache_path=tmp_path / "text.sqlite"
    )

    def native_extract(path, number, **options):
        options["ocr_mode"] = "never"
        options["cache_dir"] = tmp_path / "dimensions"
        return extract_part(
            path,
            number,
            **options,
        )

    monkeypatch.setattr(
        "comparison.bom_auto_compare.extract_part", native_extract
    )
    return project, panel


def test_real_pdf_numbers_compare_to_real_dxf_without_confirmation(
    auto_project,
):
    project, panel = auto_project
    original = deepcopy(project)
    result = compare_available_bom_pdfs(project, panel)
    assert project == original
    assert result["automatic_comparison"]["compared"] == 2
    first, second = result["items"]
    assert first["measurement_comparison"]["status"] == "PASS"
    assert second["measurement_comparison"]["status"] == "FAIL"
    assert all(not i["confirmed_pdf"] for i in result["items"])
    assert all(
        i["measurement_comparison"]["quality_status"] == "REVIEW"
        for i in result["items"]
    )
    assert first["measurement_comparison"]["source_pdf"]["pages"] == [1]
    assert second["measurement_comparison"]["source_pdf"]["pages"] == [2]
    detail = first["measurement_comparison"]["comparison"]["results"][
        "DETAIL A"
    ]
    assert detail["requirements_satisfied"]
    assert detail["matched"]["measurements"][0]["display_key"] == [
        "diameter",
        0.875,
        "inch",
    ]
    assert detail["association_status"] == "UNCONFIRMED"
    text = comparison_evidence_text(first["measurement_comparison"])
    assert "0.875 inch" in text and "Matched: diameter 0.875 inch" in text
    assert "DXF DETAIL A" in text and "identity unconfirmed" in text
    assert validate_inventory(json.loads(json.dumps(result)))


def test_missing_pdf_does_not_block_other_rows(auto_project):
    project, panel = auto_project
    project["items"][1]["candidates"] = []
    result = compare_available_bom_pdfs(project, panel)
    assert result["automatic_comparison"]["compared"] == 1
    assert len(result["items"]) == 2
    assert (
        result["items"][1]["measurement_comparison"]["status"] == "PDF MISSING"
    )


def test_ambiguous_revisions_compare_separately_without_selecting_a_model(
    auto_project, tmp_path
):
    project, panel = auto_project
    item = project["items"][0]
    extra = tmp_path / "CL-100R REV B.pdf"
    make_pdf(extra, ["ALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT"])
    item["candidates"].append(
        {"path": str(extra), "score": 100, "reason": "Full model"}
    )
    assert available_source(item) == (None, "CHOOSE PDF")
    result = compare_available_bom_pdfs(project, panel)
    assert result["items"][0]["measurement_comparison"]["status"] == "PASS"
    assert len(result["items"][0]["candidate_comparisons"]) == 2
    assert not result["items"][0].get("auto_pdf")
    assert (
        result["items"][0]["measurement_comparison"]["model_status"]
        == "CHOOSE PDF"
    )
    select_auto_pdf(item, extra, "1")
    assert not item["confirmed_pdf"]
    assert validate_inventory(project)
    result = compare_available_bom_pdfs(project, panel)
    assert result["items"][0]["measurement_comparison"]["status"] == "PASS"
    assert result["items"][0]["measurement_comparison"]["source_pdf"][
        "path"
    ] == str(extra)


@pytest.mark.parametrize(
    "score,expected",
    [
        (40, "CHECK MODEL"),
        (70, "CHECK MODEL"),
        (85, None),
        (100, None),
        (110, None),
    ],
)
def test_family_matches_do_not_choose_a_part_variant(
    auto_project, score, expected
):
    project, _ = auto_project
    item = project["items"][0]
    item["candidates"][0].pop("evidence", None)
    item["candidates"][0]["score"] = score
    assert available_source(item)[1] == expected


@pytest.mark.parametrize(
    "fault",
    ["missing", "corrupt", "bad-pages", "changed-reviewed", "extract-error"],
)
def test_one_unusable_pdf_does_not_stop_other_items(
    auto_project, tmp_path, fault
):
    project, panel = auto_project
    item = project["items"][0]
    source = tmp_path / "first.pdf"
    make_pdf(source, ["ALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT"])
    item["candidates"] = [
        {"path": str(source), "score": 100, "reason": "Full model"}
    ]
    if fault == "missing":
        source.unlink()
    elif fault == "corrupt":
        source.write_bytes(b"broken PDF")
    elif fault == "bad-pages":
        item["candidates"][0]["pages_hint"] = [5]
    elif fault == "changed-reviewed":
        confirm_bom_pdf(item, source, "1", "Reviewed correct model/revision")
        source.write_bytes(source.read_bytes() + b"\nchanged")
    else:
        from comparison import bom_auto_compare

        current = bom_auto_compare.extract_part

        def extract(path, number, **options):
            if str(path) == str(source):
                raise RuntimeError("OCR unavailable")
            return current(path, number, **options)

        with patch(
            "comparison.bom_auto_compare.extract_part", side_effect=extract
        ):
            result = compare_available_bom_pdfs(project, panel)
    if fault != "extract-error":
        result = compare_available_bom_pdfs(project, panel)
    assert (
        result["items"][0]["measurement_comparison"]["status"]
        == "ERROR / REVIEW"
    )
    assert result["automatic_comparison"]["compared"] == 1
    assert result["items"][1]["measurement_comparison"]["status"] == "FAIL"


def test_no_numbers_and_excluded_items_remain_visible(auto_project, tmp_path):
    project, panel = auto_project
    blank = tmp_path / "blank.pdf"
    make_pdf(blank, ["Manufacturer documentation without dimensions"])
    item = project["items"][0]
    item["candidates"] = [
        {"path": str(blank), "score": 100, "reason": "Full model"}
    ]
    project["items"][1].update(
        required=False, scope_note="No mounting requirement"
    )
    result = compare_available_bom_pdfs(project, panel)
    assert [i["measurement_comparison"]["status"] for i in result["items"]] == [
        "NO DIMENSIONS",
        "EXCLUDED",
    ]


def test_quantity_mismatch_cannot_become_complete_match(auto_project):
    project, panel = auto_project
    drawing(panel, [".875 DIA.", "2 HOLES"])
    result = compare_available_bom_pdfs(project, panel)
    item = result["items"][0]
    assert item["measurement_comparison"]["status"] == "PARTIAL MATCH"
    detail = item["measurement_comparison"]["comparison"]["results"]["DETAIL A"]
    assert detail["missing_from_part"]["measurements"][0]["count"] == 1


@pytest.mark.parametrize("changed", ["bom", "panel"])
def test_source_changes_during_extraction_reject_stale_results(
    auto_project, changed
):
    project, panel = auto_project
    from comparison import bom_auto_compare as module

    original = module.extract_part

    def changing(path, number, **options):
        result = original(path, number, **options)
        target = panel if changed == "panel" else Path(project["bom"]["path"])
        target.write_bytes(target.read_bytes() + b"\nchanged")
        return result

    with patch(
        "comparison.bom_auto_compare.extract_part", side_effect=changing
    ):
        with pytest.raises(ValueError, match="changed during comparison"):
            compare_available_bom_pdfs(project, panel)


def test_cancellation_propagates_instead_of_becoming_an_item_error(
    auto_project,
):
    project, panel = auto_project
    cancel = threading.Event()
    with patch(
        "comparison.bom_auto_compare.extract_part",
        side_effect=PdfExtractionCancelled("canceled"),
    ):
        with pytest.raises(PdfExtractionCancelled):
            compare_available_bom_pdfs(project, panel, cancel=cancel)
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        compare_available_bom_pdfs(project, panel, cancel=cancel)


def test_research_preserves_provisional_choice_without_approving_it(
    auto_project, project_files, tmp_path
):
    project, _ = auto_project
    item = project["items"][0]
    select_auto_pdf(item, item["candidates"][0]["path"], "1")
    updated = build_bom_inventory(
        project_files[0],
        [project_files[1]],
        search_text=True,
        cache_path=tmp_path / "refresh.sqlite",
        previous=project,
    )
    assert updated["items"][0]["auto_pdf"] == item["auto_pdf"]
    assert not updated["items"][0]["confirmed_pdf"]


def make_tab(root, project, panel, callback=None, **options):
    tab = BomPdfTab(
        root,
        bom_path=tk.StringVar(value=project["bom"]["path"]),
        panel_path=tk.StringVar(value=str(panel)),
        roots=tk.StringVar(value="\n".join(project["search_folders"])),
        on_compare=callback or Mock(),
        **options,
    )
    tab.project = deepcopy(project)
    tab.search_text.set(bool(project.get("native_text_search")))
    return tab


def test_ui_automatically_compares_after_search_and_shows_numbers(auto_project):
    project, panel = auto_project
    gc.collect()  # Dispose earlier Tcl interpreters on the UI thread before workers.
    root = tk.Tk()
    root.withdraw()
    callback = Mock()
    try:
        tab = make_tab(root, project, panel, callback)
        tab.events.put(("done", "search", project))
        tab._poll()
        deadline = time.monotonic() + 8
        while (
            not tab.project.get("automatic_comparison")
            and time.monotonic() < deadline
        ):
            root.update()
            time.sleep(0.01)
        assert tab.project["automatic_comparison"]["compared"] == 2
        rows = tab.tree.get_children()
        assert tab.tree.set(rows[0], "comparison") == "Measurements match"
        assert tab.tree.set(rows[1], "comparison") == "Measurement mismatch"
        tab.tree.selection_set(rows[0])
        tab._selected(None)
        assert "0.875 inch" in tab.details.get("1.0", "end")
        assert "DXF DETAIL A" in tab.details.get("1.0", "end")
        callback.assert_not_called()
        assert not tab.project["items"][0]["confirmed_pdf"]
    finally:
        root.destroy()
        gc.collect()


def test_auto_scheduler_deduplicates_filters_and_waits_for_busy_comparison(
    auto_project,
):
    project, panel = auto_project
    gc.collect()  # Dispose earlier Tcl interpreters on the UI thread before workers.
    root = tk.Tk()
    root.withdraw()
    busy = Mock(return_value=True)
    try:
        tab = make_tab(root, project, panel, is_comparing=busy)
        with patch.object(tab, "_start") as start:
            tab._maybe_auto_compare()
            start.assert_not_called()
            busy.return_value = False
            tab._maybe_auto_compare()
            assert start.call_count == 1 and start.call_args.args[0] == "auto"
            tab.search.set("R2-1")
            tab._maybe_auto_compare()
            assert start.call_count == 1
            tab.part_type.set("Electrical")
            tab._maybe_auto_compare()
            assert start.call_count == 1
            tab.auto_compare.set(False)
            tab.panel_path.set("another.dxf")
            tab._maybe_auto_compare()
            assert start.call_count == 1
            tab.auto_compare.set(True)
            tab._maybe_auto_compare()
            assert start.call_count == 2
    finally:
        root.destroy()
        gc.collect()


@pytest.mark.parametrize("change", ["panel", "bom", "cancel", "off"])
def test_auto_results_never_replace_changed_or_canceled_inputs(
    auto_project, change
):
    project, panel = auto_project
    result = compare_available_bom_pdfs(project, panel)
    gc.collect()  # Dispose earlier Tcl interpreters on the UI thread before workers.
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        tab.running = True
        if change == "panel":
            tab.panel_path.set("another.dxf")
        elif change == "bom":
            tab.bom_path.set("another.pdf")
        elif change == "cancel":
            tab.cancel.set()
        else:
            tab.auto_compare.set(False)
        tab.events.put(("done", "auto", result))
        tab._poll()
        assert "automatic_comparison" not in tab.project
        assert not any(
            i.get("measurement_comparison") for i in tab.project["items"]
        )
        assert not tab.running
    finally:
        root.destroy()
        gc.collect()


def test_worker_uses_automatic_comparator_and_preserves_all_rows(auto_project):
    project, panel = auto_project
    project["items"][1]["candidates"] = []
    events = queue.Queue()
    BomPdfTab._worker(
        "auto",
        {"project": project, "panel_path": panel},
        events,
        threading.Event(),
    )
    messages = []
    while not events.empty():
        messages.append(events.get())
    done = messages[-1]
    assert done[:2] == ("done", "auto")
    assert done[2]["automatic_comparison"]["compared"] == 1
    assert len(done[2]["items"]) == 2


def test_results_do_not_change_request_identity(auto_project):
    project, panel = auto_project
    key = comparison_request_key(project, panel)
    result = compare_available_bom_pdfs(project, panel)
    assert comparison_request_key(result, panel) == key
    result["items"][0]["candidates"].append(
        {"path": "new-revision.pdf", "score": 100, "reason": "model"}
    )
    assert comparison_request_key(result, panel) != key


@pytest.mark.parametrize(
    "text,expected",
    [
        ("ALL DIMENSIONS IN MM\n22.225 DIA.\nCUTOUT", "PASS"),
        (".875 DIA.", "NO MATCH / REVIEW"),
    ],
)
def test_unit_conversion_and_missing_units_are_not_guessed(
    auto_project, tmp_path, text, expected
):
    project, panel = auto_project
    pdf = tmp_path / "units.pdf"
    make_pdf(pdf, [text])
    project["items"][0]["candidates"] = [
        {"path": str(pdf), "score": 100, "reason": "model"}
    ]
    result = compare_available_bom_pdfs(project, panel)
    assert result["items"][0]["measurement_comparison"]["status"] == expected


def test_earlier_pdf_changes_while_later_part_is_extracted(
    auto_project, tmp_path
):
    project, panel = auto_project
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    make_pdf(first, ["ALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT"])
    make_pdf(second, ["ALL DIMENSIONS IN INCHES\n1.25 DIA.\nCUTOUT"])
    for item, path in zip(project["items"], (first, second)):
        item["candidates"] = [
            {"path": str(path), "score": 100, "reason": "model"}
        ]
    from comparison import bom_auto_compare

    original = bom_auto_compare.extract_part

    def changing(path, number, **options):
        value = original(path, number, **options)
        if str(path) == str(second):
            first.write_bytes(first.read_bytes() + b"\nchanged")
        return value

    with patch(
        "comparison.bom_auto_compare.extract_part", side_effect=changing
    ):
        result = compare_available_bom_pdfs(project, panel)
    assert (
        result["items"][0]["measurement_comparison"]["status"]
        == "ERROR / REVIEW"
    )
    assert result["automatic_comparison"]["compared"] == 1


def test_new_provisional_selection_retires_old_pdf_confirmation(
    auto_project, tmp_path
):
    project, _ = auto_project
    item = project["items"][0]
    source = item["candidates"][0]["path"]
    confirm_bom_pdf(item, source, "1", "Reviewed exact model")
    select_auto_pdf(item, source, "2")
    assert not item["confirmed_pdf"]
    assert available_source(item)[0]["pages"] == [2]
    assert available_source(item)[0]["identity_confirmed"] is False


def test_partial_reviewed_comparison_keeps_pending_items_in_report(
    auto_project, tmp_path
):
    project, panel = auto_project
    item = project["items"][0]
    confirm_bom_pdf(
        item, item["candidates"][0]["path"], "1", "Checked model and revision"
    )
    inputs, manifest = prepare_bom_comparison(
        project, panel, tmp_path / "pages", available_only=True
    )
    assert len(inputs) == 1
    assert len(manifest["items"]) == 2
    assert manifest["pending_bom_items"] == [project["items"][1]["id"]]
    assert not manifest["coverage"]["complete"]
    with pytest.raises(ValueError, match="still need PDF review"):
        prepare_bom_comparison(project, panel, tmp_path / "complete")


def test_recompare_available_also_works_with_auto_disabled(auto_project):
    project, panel = auto_project
    gc.collect()
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        tab.auto_compare.set(False)
        with patch.object(tab, "_start") as start:
            tab._recompare()
            tab._maybe_auto_compare()
            assert start.call_count == 1
            assert tab._job_manual
            assert not tab.auto_compare.get()
        result = compare_available_bom_pdfs(project, panel)
        tab.events.put(("done", "auto", result))
        tab._poll()
        assert tab.project["automatic_comparison"]["compared"] == 2
    finally:
        root.destroy()
        gc.collect()


@pytest.mark.parametrize(
    "fault", ["empty", "negative", "wrong-path", "wrong-type"]
)
def test_invalid_saved_provisional_selection_is_rejected(auto_project, fault):
    project, _ = auto_project
    item = project["items"][0]
    item["auto_pdf"] = {"path": item["candidates"][0]["path"], "pages": [1]}
    if fault == "empty":
        item["auto_pdf"]["pages"] = []
    elif fault == "negative":
        item["auto_pdf"]["pages"] = [-1]
    elif fault == "wrong-path":
        item["auto_pdf"]["path"] = "unrelated.pdf"
    else:
        item["auto_pdf"] = "bad selection"
    with pytest.raises(ValueError, match="automatic comparison PDF selection"):
        validate_inventory(project)


def test_request_key_changes_when_the_panel_content_changes(auto_project):
    project, panel = auto_project
    key = comparison_request_key(project, panel)
    path = Path(panel)
    path.write_bytes(path.read_bytes() + b"\n0\nEOF\n")
    assert comparison_request_key(project, panel) != key


def test_request_key_changes_when_a_part_pdf_is_revised(
    auto_project, project_files
):
    project, panel = auto_project
    catalog = project_files[2]
    result = compare_available_bom_pdfs(project, panel)
    key = comparison_request_key(result, panel)
    assert result["items"][0]["measurement_comparison"]["status"] == "PASS"
    # The part drawing is revised on disk: the hole is now 1.250, not .875.
    make_pdf(catalog, ["ABB CL-100R\nALL DIMENSIONS IN INCHES\n1.250 DIA.\nCUTOUT",
                       "ABB CL-100G\nALL DIMENSIONS IN INCHES\n1.250 DIA.\nCUTOUT"])
    assert comparison_request_key(result, panel) != key
