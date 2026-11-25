"""Streaming checks retain evidence while keeping the GUI event loop available."""

from copy import deepcopy
from pathlib import Path
import threading
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_auto_compare import compare_available_bom_pdfs, comparison_request_key
from comparison.pdf_choices import mounting_document, supporting_document
from test_bom_live_results import live_project, slow_ocr
from test_bom_workflow import workflow, connected_project
from test_bom_pdf_inventory import make_pdf, project_files
from test_bom_outline import pompano, make_tab as make_outline_tab


def make_tab(root, project, panel):
    tab = BomPdfTab(
        root,
        bom_path=tk.StringVar(value=project["bom"]["path"]),
        panel_path=tk.StringVar(value=str(panel)),
        roots=tk.StringVar(),
        on_compare=Mock(),
    )
    tab._queue_auto_compare = Mock()
    tab._queue_organize = Mock()
    tab.auto_compare.set(False)
    tab.project = deepcopy(project)
    tab._populate()
    root.update()
    tab.running = True
    tab._job_manual = True
    tab._job_kind = "auto"
    tab._job_key = comparison_request_key(tab.project, panel)
    return tab


def delta(tab, path, status="PASS"):
    return {
        "request_key": tab._job_key,
        "item_id": tab.project["items"][0]["id"],
        "candidate_comparison": {
            "source_pdf": {
                "path": str(path),
                "pages": [1],
                "identity_confirmed": False,
            },
            "status": status,
            "matched_details": ["DETAIL A"] if status == "PASS" else [],
        },
        "measurement_comparison": {"status": status},
    }


def test_stream_updates_preserve_rows_selection_and_open_state(live_project):
    project, panel = live_project
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        parent = tab.tree.get_children()[0]
        child = tab.tree.get_children(parent)[0]
        tab.tree.item(parent, open=True)
        tab.tree.selection_set(child)
        root.update()
        rows = tab.tree.get_children(parent)
        pdf = tab.project["items"][0]["candidates"][0]["path"]
        with patch.object(tab, "_populate") as rebuild, patch.object(
            tab, "_selected"
        ) as redraw:
            tab.events.put(("partial", delta(tab, pdf)))
            tab._poll()
        rebuild.assert_not_called()
        redraw.assert_not_called()
        assert tab.tree.get_children(parent) == rows
        assert tab.tree.selection() == (child,) and tab.tree.item(
            parent, "open"
        )
        assert tab.tree.set(child, "status") == "Measurements match"
    finally:
        root.destroy()


def test_queue_is_bounded_and_fingerprinted_once_per_batch(live_project):
    project, panel = live_project
    project["items"][0]["candidates"] = [
        {
            "path": f"ABB CL-100R {n} mounting.pdf",
            "score": 100,
            "reason": "Full model",
        }
        for n in range(144)
    ]
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        for candidate in project["items"][0]["candidates"]:
            tab.events.put(("partial", delta(tab, candidate["path"])))
        with patch(
            "bom_pdf_ui.comparison_request_key", wraps=comparison_request_key
        ) as fingerprint:
            tab._poll()
        assert fingerprint.call_count == 1
        assert len(tab.project["items"][0]["candidate_comparisons"]) == 64
        assert tab.events.qsize() == 80
        tab._poll()
        tab._poll()
        assert len(tab.project["items"][0]["candidate_comparisons"]) == 144
    finally:
        root.destroy()


def test_ocr_delta_replaces_the_same_pdf_instead_of_duplicating(live_project):
    project, panel = live_project
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        path = project["items"][0]["candidates"][0]["path"]
        tab.events.put(("partial", delta(tab, path, "NEEDS OCR")))
        tab._poll()
        tab.events.put(("partial", delta(tab, path, "POSSIBLE MATCH")))
        tab._poll()
        assert len(tab.project["items"][0]["candidate_comparisons"]) == 1
        assert (
            tab.project["items"][0]["candidate_comparisons"][0]["status"]
            == "POSSIBLE MATCH"
        )
    finally:
        root.destroy()


def test_newly_passing_hidden_pdf_appears_without_rebuilding(live_project):
    project, panel = live_project
    paths = [f"SEL 2411 family {n} mounting.pdf" for n in range(8)]
    project["items"][0]["candidates"] = [
        {
            "path": "SEL 2411A3 mounting.pdf",
            "score": 100,
            "reason": "Full model",
        }
    ] + [
        {
            "path": p,
            "score": 40,
            "reason": "Model family; check variant",
            "lookup_kind": "model_family",
        }
        for p in paths
    ]
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        parent = tab.tree.get_children()[0]
        child = f"{parent}:pdf:8"
        assert not tab.tree.exists(child)
        tab.events.put(("partial", delta(tab, paths[-1])))
        tab._poll()
        assert tab.tree.exists(child)
        assert tab.locations[child] == (0, 8)
        assert tab.tree.set(child, "status") == "Measurements match"
    finally:
        root.destroy()


def test_incremental_worker_results_match_full_results(live_project, tmp_path):
    project, panel = live_project
    extra = tmp_path / "ABB CL-100R Extra.pdf"
    make_pdf(extra, ["ALL DIMENSIONS IN INCHES\n.875 DIA."])
    project["items"][0]["candidates"].append(
        {"path": str(extra), "score": 100, "reason": "Full model"}
    )
    snapshots, changes = [], []
    full = compare_available_bom_pdfs(
        project, panel, on_result=snapshots.append
    )
    incremental = compare_available_bom_pdfs(
        project, panel, on_result=changes.append, incremental_results=True
    )
    assert incremental == full
    assert any(len(s["candidate_comparisons"]) == 2 for s in snapshots)
    assert all(
        "candidate_comparison" in s and "candidate_comparisons" not in s
        for s in changes
    )
    assert len(changes) == 3


def test_incremental_worker_publishes_correct_ocr_replacement(
    live_project, monkeypatch
):
    project, panel = live_project
    project["automatic_ocr"] = True
    entered, release = threading.Event(), threading.Event()
    release.set()
    slow_ocr(monkeypatch, entered, release)
    changes = []
    compare_available_bom_pdfs(
        project, panel, on_result=changes.append, incremental_results=True
    )
    assert entered.is_set()
    native, scanned, ocr = changes
    assert scanned["candidate_comparison"]["status"] == "NEEDS OCR"
    assert ocr["candidate_comparison"]["status"] == "POSSIBLE MATCH"
    assert (
        ocr["candidate_comparison"]["source_pdf"]["path"]
        == scanned["candidate_comparison"]["source_pdf"]["path"]
    )
    assert native["item_id"] != ocr["item_id"]


@pytest.mark.parametrize("change", ["panel", "bom", "cancel", "ocr"])
def test_deltas_reject_changed_inputs(live_project, change):
    project, panel = live_project
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        update = delta(tab, project["items"][0]["candidates"][0]["path"])
        if change == "panel":
            tab.panel_path.set("other.dxf")
        elif change == "bom":
            tab.bom_path.set("other.pdf")
        elif change == "cancel":
            tab.cancel.set()
        else:
            tab.project["automatic_ocr"] = True
        tab.events.put(("partial", update))
        tab._poll()
        assert not any(
            i.get("candidate_comparisons") for i in tab.project["items"]
        )
    finally:
        root.destroy()


def test_connected_partial_checks_do_not_rebuild_views(workflow):
    root, frame = workflow
    tab = frame.pdfs
    tab.running = True
    tab._job_manual = True
    tab._job_key = comparison_request_key(tab.project, tab.panel_path.get())
    path = tab.project["items"][0]["candidates"][0]["path"]
    before_rows = tuple(frame.parts.tree_items)
    with patch.object(tab, "_populate") as pdfs, patch.object(
        frame.parts, "_populate"
    ) as parts, patch.object(frame.material, "_populate") as material:
        tab.events.put(("partial", delta(tab, path)))
        tab._poll()
    pdfs.assert_not_called()
    parts.assert_not_called()
    material.assert_not_called()
    assert tuple(frame.parts.tree_items) == before_rows
    assert 'check' not in frame.parts.tree['columns']
    assert not hasattr(frame, 'checks')
    frame.tabs.select(frame.pdfs)
    root.update()
    tab.running = False


def test_discovery_details_toggle_preserves_existing_rows(workflow):
    root, frame = workflow
    before = frame.pdfs.tree.get_children()
    with patch.object(
        frame.pdfs.tree, "delete", wraps=frame.pdfs.tree.delete
    ) as delete:
        frame.pdfs.show_details.set(True)
        frame.pdfs._toggle_details()
    delete.assert_not_called()
    assert frame.pdfs.tree.get_children() == before


def test_filename_purpose_cache_is_bounded_and_does_not_cache_measurements():
    for function in (mounting_document, supporting_document):
        function.cache_clear()
        for n in range(8300):
            function(f"part-{n} mounting.pdf")
        assert function.cache_info().currsize <= 8192
    assert mounting_document(Path("Control Switch mounting.pdf"))
    assert not supporting_document(Path("Control Switch mounting.pdf"))
    assert supporting_document("Control Switch Manual.pdf")


def test_all_1351_results_survive_batched_polling_and_completion(live_project):
    project, panel = live_project
    project["items"][0]["candidates"] = [
        {
            "path": f"ABB CL-100R model {n:04d} mounting.pdf",
            "score": 100,
            "reason": "Full model",
        }
        for n in range(1351)
    ]
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        final_checks = []
        for candidate in project["items"][0]["candidates"]:
            update = delta(tab, candidate["path"])
            final_checks.append(deepcopy(update["candidate_comparison"]))
            tab.events.put(("partial", update))
        result = deepcopy(tab.project)
        result["items"][0]["candidate_comparisons"] = final_checks
        result["items"][0]["measurement_comparison"] = {"status": "PASS"}
        result["automatic_comparison"] = {
            "request_key": tab._job_key,
            "compared": 1,
            "pdfs_compared": 1351,
            "total": 2,
        }
        tab.events.put(("done", "auto", result))
        while not tab.events.empty():
            tab._poll()
        assert not tab.running
        assert tab.project["items"][0]["candidate_comparisons"] == final_checks
        parent = tab.tree.get_children()[0]
        assert len(tab.tree.get_children(f"{parent}:choices")) == 1351
        assert all(
            tab.tree.set(row, "status") == "Measurements match"
            for row in tab.tree.get_children(f"{parent}:choices")
        )
    finally:
        root.destroy()


def test_live_updates_keep_material_only_outline_rows(pompano):
    project, tree, _, _ = pompano
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_outline_tab(root, project, tree)
        material = {
            row: tab.tree.item(row, "values")
            for row, group in tab.group_locations.items()
            if group["kind"] == "material"
        }
        assert material
        tab.project["items"][0]["measurement_comparison"] = {"status": "REVIEW"}
        tab._refresh_live_checks({0})
        assert all(
            tab.tree.item(row, "values") == values
            for row, values in material.items()
        )
    finally:
        root.destroy()
