"""A BOM search cannot silently omit rows or compare the wrong catalog pages."""

from copy import deepcopy
import json
from pathlib import Path
import queue
import threading
import tkinter as tk
from unittest.mock import Mock, patch

import pymupdf
import pytest

from comparison.bom_pdf_inventory import (
    build_bom_inventory,
    validate_inventory,
    confirm_bom_pdf,
    add_pdf_candidate,
    inventory_summary,
    item_status,
    prepare_bom_comparison,
    set_item_scope,
)
from input.bom_lookup import index_pdfs
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from input.part import extract_part
from bom_pdf_ui import BomPdfTab
from desktop_app import PanelPartApp


def make_bom_headers(page):
    for x, value in (
        (55, "ITEM"),
        (85, "QTY"),
        (156, "DESCRIPTION"),
        (360, "PART NUMBER"),
        (459, "LOCATION"),
        (561, "MANUFACTURER INFO"),
    ):
        page.insert_text((x, 125), value, fontsize=8)


def make_bom(path, parts=None):
    parts = parts or [("W-100", "ABB - CL-100R"), ("W-200", "ABB - CL-100G")]
    with pymupdf.open() as doc:
        page = doc.new_page(width=800, height=600)
        page.insert_text((310, 70), "ENGINEERING BILL OF MATERIAL")
        make_bom_headers(page)
        for index, (number, model) in enumerate(parts):
            y = 172 + index * 40
            for x, text in [
                (55, str(index + 1)),
                (108, "2"),
                (156, "PILOT LIGHT"),
                (360, number),
                (459, "R2-1" if index == 0 else "G1-1"),
                (561, model),
            ]:
                page.insert_text((x, y), text)
        doc.save(path)


def make_pdf(path, pages):
    with pymupdf.open() as doc:
        for text in pages:
            page = doc.new_page()
            page.insert_text((40, 70), text)
        doc.save(path)


@pytest.fixture
def project_files(tmp_path):
    bom = tmp_path / "bom.pdf"
    make_bom(bom)
    root = tmp_path / "library"
    root.mkdir()
    catalog = root / "ABB catalog.pdf"
    make_pdf(
        catalog,
        [
            "ABB CL-100R\nALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT",
            "ABB CL-100G\nALL DIMENSIONS IN INCHES\n1.250 DIA.\nCUTOUT",
        ],
    )
    panel = tmp_path / "panel.dxf"
    panel.write_text("fixture panel; geometry supplied by integration fixture")
    return bom, root, catalog, panel


def reviewed_project(files, tmp_path):
    bom, root, catalog, panel = files
    project = build_bom_inventory(
        bom, [root], search_text=True, cache_path=tmp_path / "cache.sqlite"
    )
    for index, item in enumerate(project["items"]):
        confirm_bom_pdf(
            item,
            str(catalog),
            str(index + 1),
            "Checked exact ABB model and revision",
        )
    return project


def test_all_bom_rows_visible_even_when_no_pdfs_match(project_files):
    bom, root, _, _ = project_files
    project = build_bom_inventory(bom, [root], automatic_text=False)
    assert len(project["items"]) == 2
    assert all(item["required"] for item in project["items"])
    assert all(item_status(item) == "PDF MISSING" for item in project["items"])
    assert inventory_summary(project)["missing"] == 2
    assert not inventory_summary(project)["complete"]


def test_document_text_finds_models_and_exact_w_numbers_without_approving_identity(
    project_files, tmp_path
):
    bom, root, catalog, _ = project_files
    make_pdf(root / "ABB W-100 unrelated.pdf", ["ABB W-100 CL-100RX"])
    make_pdf(root / "other vendor.pdf", ["OTHER CL-100R"])
    project = build_bom_inventory(
        bom, [root], search_text=True, cache_path=tmp_path / "cache.sqlite"
    )
    for index, item in enumerate(project["items"]):
        assert len(item["candidates"]) == (2 if index == 0 else 1)
        candidate = next(
            c for c in item["candidates"] if c["path"] == str(catalog)
        )
        assert candidate["path"] == str(catalog)
        assert candidate["pages_hint"] == [index + 1]
        assert item_status(item) == "REVIEW"
        assert not item.get("confirmed_pdf")


def test_candidates_are_not_limited_to_five_or_eight(project_files):
    bom, root, _, _ = project_files
    for number in range(12):
        make_pdf(root / f"ABB CL-100R Rev {number}.pdf", ["dimensions"])
    project = build_bom_inventory(bom, [root])
    assert (
        len(project["items"][0]["candidates"]) == 13
    )  # Also finds the exact model inside the catalog.


def test_cache_reuses_native_text_and_invalidates_changed_file(
    project_files, tmp_path
):
    bom, root, catalog, _ = project_files
    cache = tmp_path / "cache.sqlite"
    first = build_bom_inventory(bom, [root], search_text=True, cache_path=cache)
    with patch("pymupdf.open", wraps=pymupdf.open) as opened:
        second = build_bom_inventory(
            bom, [root], search_text=True, cache_path=cache
        )
        assert opened.call_count == 1  # BOM; catalog text came from cache.
    assert first["items"] == second["items"]
    make_pdf(catalog, ["ABB CL-100G revised dimensions only"])
    third = build_bom_inventory(bom, [root], search_text=True, cache_path=cache)
    assert not third["items"][0]["candidates"]
    assert third["items"][1]["candidates"][0]["pages_hint"] == [1]


def test_shared_catalog_becomes_separate_part_pdfs_with_correct_dimensions(
    project_files, tmp_path
):
    project = reviewed_project(project_files, tmp_path)
    catalog_before = project_files[2].read_bytes()
    inputs, manifest = prepare_bom_comparison(
        project, project_files[3], tmp_path / "prepared"
    )
    assert len(inputs) == 2
    assert inputs[0]["pdf"]["path"] != inputs[1]["pdf"]["path"]
    for index, item in enumerate(inputs):
        pdf = item["pdf"]
        assert pdf["part_number"] == f"W-{100*(index+1)}"
        assert pdf["pages"] == [1]
        assert item["source_pdf"]["pages"] == [index + 1]
        parsed = extract_part(
            pdf["path"],
            pdf["part_number"],
            pages=pdf["pages"],
            ocr_mode="never",
            cache_dir=tmp_path / "dimensions",
        )
        values = [d["value"] for d in parsed["unresolved_dimensions"]]
        assert values == [[0.875], [1.25]][index]
        assert all(d["unit"] == "inch" for d in parsed["unresolved_dimensions"])
        assert not parsed[
            "measurements"
        ]  # Identity review does not approve extracted numbers.
    assert manifest["coverage"]["complete"]
    assert manifest["coverage"]["total"] == 2
    assert project_files[2].read_bytes() == catalog_before
    assert (
        json.loads((tmp_path / "prepared/bom-pdf-inventory.json").read_text())[
            "comparison_inputs"
        ]
        == inputs
    )
    second, _ = prepare_bom_comparison(
        project, project_files[3], tmp_path / "prepared"
    )
    assert [i["pdf"]["path"] for i in second] == [
        i["pdf"]["path"] for i in inputs
    ]


def test_changed_source_requires_review_without_using_another_candidate(
    project_files, tmp_path
):
    project = reviewed_project(project_files, tmp_path)
    make_pdf(project_files[2], ["Changed model and dimensions"])
    with pytest.raises(ValueError, match="changed"):
        prepare_bom_comparison(project, project_files[3], tmp_path / "prepared")
    assert item_status(project["items"][0]) == "REVIEW"
    assert "changed" in project["items"][0]["validation_error"]


def test_unresolved_items_block_batch_and_exclusions_require_notes(
    project_files, tmp_path
):
    project = build_bom_inventory(project_files[0], [project_files[1]])
    with pytest.raises(ValueError, match="2 BOM items"):
        prepare_bom_comparison(project, project_files[3], tmp_path / "prepared")
    with pytest.raises(ValueError, match="Explain"):
        set_item_scope(project["items"][0], False, "")
    for item in project["items"]:
        set_item_scope(item, False, "Not mounted on this panel")
    with pytest.raises(ValueError, match="No BOM items"):
        prepare_bom_comparison(project, project_files[3], tmp_path / "prepared")


def test_excluded_rows_remain_in_manifest_and_reviewed_rows_compare(
    project_files, tmp_path
):
    project = reviewed_project(project_files, tmp_path)
    set_item_scope(
        project["items"][1],
        False,
        "Device located inside breaker assembly, no panel interface",
    )
    inputs, manifest = prepare_bom_comparison(
        project, project_files[3], tmp_path / "prepared"
    )
    assert len(inputs) == 1
    assert len(manifest["items"]) == 2
    assert manifest["coverage"]["excluded"] == 1
    assert manifest["items"][1]["scope_note"]


@pytest.mark.parametrize(
    "change", ["missing-row", "wrong-part", "bom-changed", "panel-missing"]
)
def test_invalid_project_never_reaches_comparison(
    project_files, tmp_path, change
):
    project = reviewed_project(project_files, tmp_path)
    if change == "missing-row":
        project["items"].pop()
    elif change == "wrong-part":
        project["items"][0]["confirmed_pdf"]["part_number"] = "other"
    elif change == "bom-changed":
        make_bom(project_files[0], [("NEW-12345", "Vendor - model")])
    else:
        project_files[3].unlink()
    with pytest.raises(ValueError):
        prepare_bom_comparison(project, project_files[3], tmp_path / "prepared")


def test_refresh_keeps_reviews_and_manual_candidates_for_same_bom(
    project_files, tmp_path
):
    project = reviewed_project(project_files, tmp_path)
    manual = tmp_path / "manual.pdf"
    make_pdf(manual, ["manually located reference"])
    add_pdf_candidate(project["items"][0], manual)
    set_item_scope(project["items"][1], False, "Not mounted on panel")
    updated = build_bom_inventory(
        project_files[0], [project_files[1]], previous=project
    )
    assert (
        updated["items"][0]["confirmed_pdf"]
        == project["items"][0]["confirmed_pdf"]
    )
    assert any(
        c.get("manual") and c["path"] == str(manual)
        for c in updated["items"][0]["candidates"]
    )
    assert not updated["items"][1]["required"]


def test_bad_files_and_unreadable_roots_report_errors(project_files, tmp_path):
    bad = project_files[1] / "broken.pdf"
    bad.write_bytes(b"not a PDF")
    project = build_bom_inventory(
        project_files[0],
        [project_files[1], tmp_path / "missing"],
        search_text=True,
        cache_path=tmp_path / "cache.sqlite",
    )
    assert len(project["items"]) == 2
    assert len(project["search_errors"]) == 2
    with patch.object(Path, "is_dir", side_effect=PermissionError("denied")):
        paths, errors = index_pdfs([project_files[1]])
    assert paths == [] and "denied" in errors[0]


def test_cancellation_keeps_previous_inventory_and_does_not_prepare_inputs(
    project_files, tmp_path
):
    event = threading.Event()
    event.set()
    with pytest.raises(PdfExtractionCancelled):
        build_bom_inventory(project_files[0], [project_files[1]], cancel=event)
    project = reviewed_project(project_files, tmp_path)
    with pytest.raises(PdfExtractionCancelled):
        prepare_bom_comparison(
            project, project_files[3], tmp_path / "prepared", cancel=event
        )
    assert not (tmp_path / "prepared").exists()


def test_bom_tab_shows_missing_rows_and_searches_by_device_without_outline(
    project_files, tmp_path
):
    root = tk.Tk()
    root.withdraw()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(value=str(project_files[0])),
            panel_path=tk.StringVar(value=str(project_files[3])),
            roots=tk.StringVar(value=str(project_files[1])),
            on_compare=Mock(),
        )
        tab.project = build_bom_inventory(
            project_files[0], [project_files[1]], automatic_text=False
        )
        tab._populate()
        assert len(tab.tree.get_children()) == 2
        assert str(tab.compare_button["state"]) == "disabled"
        tab.search.set("R2-1")
        assert len(tab.tree.get_children()) == 1
        row = tab.tree.get_children()[0]
        assert tab.tree.set(row, "status") == "Missing PDF"
        tab.project = reviewed_project(project_files, tmp_path)
        tab.search.set("")
        assert str(tab.compare_button["state"]) == "normal"
        assert "2/2 included" in tab.status.get()
        tab.bom_path.set(str(tmp_path / "other-bom.pdf"))
        assert str(tab.compare_button["state"]) == "disabled"
    finally:
        root.destroy()


def test_worker_prepares_all_rows_before_calling_handoff(
    project_files, tmp_path
):
    project = reviewed_project(project_files, tmp_path)
    messages = queue.Queue()
    BomPdfTab._worker(
        "prepare",
        {
            "project": project,
            "panel_path": project_files[3],
            "output_dir": tmp_path / "prepared",
        },
        messages,
        threading.Event(),
    )
    events = []
    while not messages.empty():
        events.append(messages.get())
    done = events[-1]
    assert done[:2] == ("done", "prepare")
    assert len(done[2][0]) == 2


@pytest.mark.parametrize(
    "fault", ["list", "duplicate", "scope", "bad-pdf", "wrong-part", "panel"]
)
def test_bad_saved_inventory_is_rejected(project_files, tmp_path, fault):
    project = reviewed_project(project_files, tmp_path)
    assert (
        validate_inventory(json.loads(json.dumps(project)))["kind"]
        == "bom_pdf_inventory"
    )
    if fault == "list":
        project = []
    elif fault == "duplicate":
        project["items"][1]["id"] = project["items"][0]["id"]
    elif fault == "scope":
        project["items"][0]["required"] = False
    elif fault == "bad-pdf":
        project["items"][0]["confirmed_pdf"] = "not a PDF identity"
    elif fault == "wrong-part":
        project["items"][0]["confirmed_pdf"]["part_number"] = "wrong"
    else:
        project["panel"] = []
    with pytest.raises(ValueError):
        validate_inventory(project)


def test_bom_inputs_reach_dimension_extraction_and_dxf_comparator(
    project_files, tmp_path
):
    project = reviewed_project(project_files, tmp_path)
    inputs, manifest = prepare_bom_comparison(
        project, project_files[3], tmp_path / "prepared"
    )
    app = object.__new__(PanelPartApp)
    app.panel_path = project_files[3]
    app.part_paths = [Path(i["pdf"]["path"]) for i in inputs]
    app.discovered_part_specs = {i["pdf"]["path"]: i["pdf"] for i in inputs}
    app.worker_messages = queue.Queue()
    app.comparison_mode = "verified"
    app.comparison_scope = "cutout_diameter"
    app.pdf_review_sources = {}
    panel = {
        "details": {
            "DETAIL A": {
                "region": {"x0": 0, "y0": 0, "x1": 10, "y1": 10},
                "measurements": [
                    {
                        "category": "diameter",
                        "value": 0.875,
                        "unit": "inch",
                        "verified": True,
                        "source": {"handle": "D1"},
                    }
                ],
            }
        }
    }

    def native_extract(path, number, **options):
        options.update(ocr_mode="never", cache_dir=tmp_path / "dimensions")
        return extract_part(path, number, **options)

    with patch("desktop_app.extract_dxf", return_value={}), patch(
        "desktop_app.extract_detail_measurements", return_value=panel
    ), patch("desktop_app.render_drawing_png", return_value=b"PNG"), patch(
        "desktop_app.extract_part", side_effect=native_extract
    ) as extracted:
        app._run_comparison()
    while not app.worker_messages.empty():
        result = app.worker_messages.get_nowait()
    assert result[0] == "done"
    assert extracted.call_count == 2
    reports = result[3]
    assert len(reports) == 2 and all(r["error"] is None for r in reports)
    assert [r["part"]["part_number"] for r in reports] == ["W-100", "W-200"]
    assert [
        r["part"]["unresolved_dimensions"][0]["value"] for r in reports
    ] == [0.875, 1.25]
    assert all("DETAIL A" in r["comparison"]["results"] for r in reports)


@pytest.mark.parametrize(
    "pages,note", [("3", "reviewed"), ("1", ""), ("", "reviewed")]
)
def test_bad_pdf_confirmation_does_not_mark_item_ready(
    project_files, tmp_path, pages, note
):
    project = build_bom_inventory(
        project_files[0],
        [project_files[1]],
        search_text=True,
        cache_path=tmp_path / "cache.sqlite",
    )
    item = project["items"][0]
    with pytest.raises(ValueError):
        confirm_bom_pdf(item, str(project_files[2]), pages, note)
    assert not item["confirmed_pdf"]
    assert item_status(item) == "REVIEW"


def test_corrupt_text_cache_recovers_from_original_pdf(project_files, tmp_path):
    import sqlite3

    cache = tmp_path / "cache.sqlite"
    build_bom_inventory(
        project_files[0], [project_files[1]], search_text=True, cache_path=cache
    )
    with sqlite3.connect(cache) as db:
        db.execute("UPDATE pdf_text SET pages=?", ("invalid JSON",))
        db.commit()
    project = build_bom_inventory(
        project_files[0], [project_files[1]], search_text=True, cache_path=cache
    )
    assert all(len(i["candidates"]) == 1 for i in project["items"])
    assert project["search_errors"] == []


def test_cancel_button_signals_current_job_not_previous_event(project_files):
    root = tk.Tk()
    root.withdraw()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(value=str(project_files[0])),
            panel_path=tk.StringVar(value=str(project_files[3])),
            roots=tk.StringVar(value=str(project_files[1])),
            on_compare=Mock(),
        )
        previous = tab.cancel
        with patch("bom_pdf_ui.threading.Thread"):
            tab._start("search", {})
        tab.cancel_button.invoke()
        assert tab.cancel.is_set()
        assert not previous.is_set()
    finally:
        root.destroy()


@pytest.mark.parametrize("change", ["none", "panel", "bom", "cancel"])
def test_handoff_only_uses_current_uncanceled_inputs(
    project_files, tmp_path, change
):
    project = reviewed_project(project_files, tmp_path)
    inputs, manifest = prepare_bom_comparison(
        project, project_files[3], tmp_path / "prepared"
    )
    root = tk.Tk()
    root.withdraw()
    callback = Mock()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(value=str(project_files[0])),
            panel_path=tk.StringVar(value=str(project_files[3])),
            roots=tk.StringVar(value=str(project_files[1])),
            on_compare=callback,
        )
        tab.project = project
        tab.running = True
        if change == "panel":
            tab.panel_path.set("different-panel.dxf")
        elif change == "bom":
            tab.bom_path.set("different-bom.pdf")
        elif change == "cancel":
            tab.cancel.set()
        tab.events.put(("done", "prepare", (inputs, manifest)))
        tab._poll()
        assert callback.call_count == (1 if change == "none" else 0)
        assert not tab.running
        if change in {"bom", "panel"}:
            assert "Inputs changed" in tab.status.get()
    finally:
        root.destroy()
