"""Exercise real worker options, streaming UI updates and a slow scanned PDF."""

from copy import deepcopy
from io import BytesIO
import queue
import threading
import time
import tkinter as tk
from unittest.mock import Mock

import pymupdf
from PIL import Image
import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_auto_compare import compare_available_bom_pdfs, comparison_request_key
from comparison.bom_pdf_inventory import build_bom_inventory, validate_inventory
from input.pdf_dimensions import PdfExtractionCancelled
from test_bom_pdf_inventory import project_files
from test_dxf_regression import drawing


@pytest.fixture
def live_project(project_files, tmp_path):
    bom, folder, _, panel = project_files
    drawing(panel, [".875 DIA."])
    project = build_bom_inventory(
        bom, [folder], search_text=True, cache_path=tmp_path / "text.sqlite"
    )
    scan = tmp_path / "scanned mounting.pdf"
    image = BytesIO()
    Image.new("RGB", (120, 120), "white").save(image, format="PNG")
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, stream=image.getvalue())
        doc.save(scan)
    project["items"][1]["candidates"] = [
        {"path": str(scan), "score": 100, "reason": "Full model"}
    ]
    return project, panel


def test_default_real_extractor_never_runs_ocr_and_streams_completed_pdf(
    live_project, monkeypatch
):
    project, panel = live_project
    forbidden = Mock(
        side_effect=AssertionError("Automatic native pass must not run OCR")
    )
    monkeypatch.setattr("input.pdf_dimensions._ocr_tiles", forbidden)
    updates = []
    result = compare_available_bom_pdfs(
        project, panel, on_result=updates.append
    )
    forbidden.assert_not_called()
    assert updates[0]["measurement_comparison"]["status"] == "PASS"
    assert result["items"][1]["measurement_comparison"]["status"] == "NEEDS OCR"
    assert result["items"][1]["candidate_comparisons"][0]["needs_ocr"]
    assert len(updates) == 2
    assert not project["items"][0].get("measurement_comparison")


def slow_ocr(monkeypatch, entered, release):
    def tiles(page, recognize, dpi, *, cancel_event=None):
        entered.set()
        if not release.wait(5):
            raise RuntimeError("Test OCR gate timed out")
        if cancel_event and cancel_event.is_set():
            raise PdfExtractionCancelled()
        yield {
            "text": "DIMENSIONS ARE IN INCHES",
            "bbox": [10, 10, 200, 25],
            "method": "ocr_0",
            "confidence": 1.0,
        }
        yield {
            "text": ".875 DIA.",
            "bbox": [10, 40, 90, 55],
            "method": "ocr_0",
            "confidence": 1.0,
        }

    monkeypatch.setattr("input.pdf_dimensions._ocr_tiles", tiles)


def wait_ui(root, condition, seconds=5):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    assert condition()


@pytest.mark.parametrize("cancel", [False, True])
def test_native_pass_is_visible_while_later_ocr_is_blocked(
    live_project, monkeypatch, cancel
):
    project, panel = live_project
    project["automatic_ocr"] = True
    entered, release = threading.Event(), threading.Event()
    slow_ocr(monkeypatch, entered, release)
    root = tk.Tk()
    root.withdraw()
    tab = BomPdfTab(
        root,
        bom_path=tk.StringVar(value=project["bom"]["path"]),
        panel_path=tk.StringVar(value=str(panel)),
        roots=tk.StringVar(),
        on_compare=Mock(),
    )
    tab.project = deepcopy(project)
    tab.read_scans.set(True)
    try:
        tab._recompare()
        wait_ui(
            root,
            lambda: entered.is_set()
            and bool(tab.project["items"][0].get("measurement_comparison")),
        )
        assert tab.running
        row = tab.tree.get_children()[0]
        assert tab.tree.set(row, "comparison") == "Measurements match"
        pdf = tab.tree.get_children(row)[0]
        assert tab.tree.set(pdf, "status") == "Measurements match"
        assert tab.status_label.master != tab  # Progress is above the tree.
        assert str(tab.review_buttons[0].cget("state")) == "normal"
        if cancel:
            tab.cancel.set()
        release.set()
        wait_ui(root, lambda: not tab.running)
        assert (
            tab.project["items"][0]["measurement_comparison"]["status"]
            == "PASS"
        )
        if cancel:
            assert "Completed PDF checks" in tab.status.get()
        else:
            assert (
                tab.project["items"][1]["measurement_comparison"]["status"]
                == "POSSIBLE MATCH"
            )
    finally:
        tab.cancel.set()
        release.set()
        if tab.running:
            wait_ui(root, lambda: not tab.running)
        root.destroy()


@pytest.mark.parametrize(
    "change", ["panel", "bom", "cancel", "off", "ocr", "unknown-item"]
)
def test_streamed_results_cannot_update_changed_or_canceled_inputs(
    live_project, change
):
    project, panel = live_project
    updates = []
    compare_available_bom_pdfs(project, panel, on_result=updates.append)
    root = tk.Tk()
    root.withdraw()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(value=project["bom"]["path"]),
            panel_path=tk.StringVar(value=str(panel)),
            roots=tk.StringVar(),
            on_compare=Mock(),
        )
        tab.project = deepcopy(project)
        tab.running = True
        tab._job_key = comparison_request_key(project, panel)
        tab._job_kind = "auto"
        if change == "panel":
            tab.panel_path.set("different.dxf")
        elif change == "bom":
            tab.bom_path.set("different.pdf")
        elif change == "cancel":
            tab.cancel.set()
        elif change == "off":
            tab.auto_compare.set(False)
        elif change == "ocr":
            tab.project["automatic_ocr"] = True
        else:
            updates[0]["item_id"] = "unknown"
        tab.events.put(("partial", updates[0]))
        tab._poll()
        assert not any(
            i.get("measurement_comparison") for i in tab.project["items"]
        )
    finally:
        root.destroy()


def test_global_worker_error_discards_streamed_passes(live_project):
    project, panel = live_project
    updates = []
    compare_available_bom_pdfs(project, panel, on_result=updates.append)
    root = tk.Tk()
    root.withdraw()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(value=project["bom"]["path"]),
            panel_path=tk.StringVar(value=str(panel)),
            roots=tk.StringVar(),
            on_compare=Mock(),
        )
        tab.project = deepcopy(project)
        tab.running = True
        tab._job_key = comparison_request_key(project, panel)
        tab._job_kind = "auto"
        tab.events.put(("partial", updates[0]))
        tab._poll()
        assert (
            tab.project["items"][0]["measurement_comparison"]["status"]
            == "PASS"
        )
        tab.events.put(
            ("error", "Panel DXF changed during comparison; retry", project)
        )
        tab._poll()
        assert not any(
            i.get("measurement_comparison") or i.get("candidate_comparisons")
            for i in tab.project["items"]
        )
        assert "Panel DXF changed" in tab.status.get()
    finally:
        root.destroy()


def test_invalid_ocr_setting_is_rejected_and_changes_request_key(live_project):
    project, panel = live_project
    key = comparison_request_key(project, panel)
    project["automatic_ocr"] = True
    assert comparison_request_key(project, panel) != key
    project["automatic_ocr"] = "false"
    with pytest.raises(ValueError, match="scanned PDF"):
        validate_inventory(project)
