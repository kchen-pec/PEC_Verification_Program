"""Drawing evidence must point to the selected source and never invent links."""

from io import BytesIO
import json
from pathlib import Path
import time
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image
import pymupdf
import pytest

from comparison.drawing_evidence import resolve_drawing_evidence
from comparison.material_bom import compare_rows, parse_material_rows
from comparison.part_discovery import build_part_tree
from drawing_evidence_ui import DrawingEvidencePane, render_evidence
from part_discovery_ui import PartDiscoveryTab


def pompano_tree():
    fixture = json.loads(
        (
            Path(__file__).parent / "fixtures/part_discovery/pompano_ocr.json"
        ).read_text()
    )
    report = {
        "material_list": {
            "path": "material.pdf",
            "sha256": fixture["provenance"]["material_sha256"],
        },
        "actual_bom": {"sha256": fixture["provenance"]["bom_sha256"]},
        "results": compare_rows(
            parse_material_rows(fixture["material_items"]), fixture["bom_rows"]
        ),
    }
    tree = build_part_tree(fixture["outline"], report)
    node = next(n for n in tree["nodes"] if n.get("display_tag") == "R2-1")
    return tree, node, report


def test_real_r2_group_has_outline_and_both_material_rows():
    tree, node, _ = pompano_tree()
    evidence = resolve_drawing_evidence(tree, node, assembly=True)
    outline = evidence["Outline"]["entries"][0]
    assert outline["page"] == 12
    assert outline["bbox"] == [338.75, 821.25, 356.75, 828.75]
    rows = evidence["Material list"]["entries"]
    assert len(rows) == 2
    assert all(e["path"] == "material.pdf" and e["page"] == 1 for e in rows)
    assert any("LED" in e["label"] for e in rows)
    assert any("PILOT" in e["label"] for e in rows)
    assert set(evidence) == {"Outline", "Material list"}
    assert not node["part_link_confirmed"]


def test_exact_candidate_and_missing_outline_do_not_use_material_coordinates():
    tree, node, _ = pompano_tree()
    node["outline_callout"] = None
    candidate = node["candidates"][0]
    evidence = resolve_drawing_evidence(tree, node, candidate)
    assert evidence["Outline"]["entries"] == []
    assert len(evidence["Material list"]["entries"]) == 1
    assert evidence["Material list"]["entries"][0]["bbox"] == list(
        candidate["material"]["source"]
        .get("row_bbox", candidate["material"]["source"]["bbox"])
        .values()
    )


def test_legacy_source_fallback_requires_matching_hash():
    tree, node, report = pompano_tree()
    del tree["material_list"]
    assert resolve_drawing_evidence(tree, node, report=report)["Material list"][
        "entries"
    ]
    report["material_list"]["sha256"] = "wrong"
    assert not resolve_drawing_evidence(tree, node, report=report)[
        "Material list"
    ]["entries"]


def test_nameplate_uses_physical_location_or_labels_legend():
    tree, _, _ = pompano_tree()
    node = next(n for n in tree["nodes"] if n["tag"] == "NP7")
    e = resolve_drawing_evidence(tree, node)["Outline"]["entries"][0]
    assert e["bbox"] == [321.5, 840.25, 337.25, 847.5]
    tree["outline"]["nameplate_locations"] = []
    assert (
        "legend only"
        in resolve_drawing_evidence(tree, node)["Outline"]["entries"][0][
            "label"
        ]
    )


def test_focus_render_highlights_and_preserves_pdf(tmp_path):
    path = tmp_path / "source.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((100, 150), "R2-1")
    doc.save(path)
    doc.close()
    before = path.read_bytes()
    entry = {"path": str(path), "page": 1, "bbox": [95, 135, 145, 155]}
    focused = Image.open(BytesIO(render_evidence(entry)))
    whole = Image.open(BytesIO(render_evidence(entry, False)))
    assert focused.width < whole.width
    pixels = np.array(focused)
    assert np.any((pixels[:, :, 0] > 200) & (pixels[:, :, 1] < 70))
    assert path.read_bytes() == before
    entry["sha256"] = "stale"
    with pytest.raises(ValueError, match="changed"):
        render_evidence(entry)
    entry["path"] = str(tmp_path / "missing.pdf")
    with pytest.raises(ValueError, match="unavailable"):
        render_evidence(entry)


def test_legacy_schematic_metadata_is_ignored():
    tree, node, _ = pompano_tree()
    tree["schematic"] = {"pdf": "wiring.pdf"}
    node["schematic_hits"] = [
        {
            "term": "T018P8",
            "page": 13,
            "bbox": {"x0": 1, "y0": 2, "x1": 3, "y1": 4},
        }
    ]
    evidence = resolve_drawing_evidence(tree, node)
    assert set(evidence) == {"Outline", "Material list"}
    assert evidence["Outline"]["entries"]
    assert evidence["Material list"]["entries"]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_rotated_ocr_coordinates_highlight_the_visible_feature(
    tmp_path, rotation
):
    path = tmp_path / "rotated.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=600)
    page.draw_rect(pymupdf.Rect(110, 115, 140, 125), fill=(0, 0, 0))
    source_box = pymupdf.Rect(100, 100, 150, 140)
    page.set_rotation(rotation)
    display_box = source_box * page.rotation_matrix
    doc.save(path)
    doc.close()
    entry = {
        "path": str(path),
        "page": 1,
        "bbox": list(display_box),
        "coordinate_space": "display",
    }
    pixels = np.array(Image.open(BytesIO(render_evidence(entry))))
    dark = np.all(pixels[:, :, :3] < 130, axis=2)
    y, x = np.nonzero(dark)
    assert len(x) > 100
    assert abs(x.mean() - pixels.shape[1] / 2) < 20
    assert abs(y.mean() - pixels.shape[0] / 2) < 20
    red = (pixels[:, :, 0] > 200) & (pixels[:, :, 1] < 70)
    assert red.any()


def test_real_material_rows_have_distinct_precise_highlights():
    tree, node, _ = pompano_tree()
    entries = resolve_drawing_evidence(tree, node, assembly=True)[
        "Material list"
    ]["entries"]
    assert entries[0]["bbox"] != entries[1]["bbox"]
    assert entries[0]["bbox"][3] < entries[1]["bbox"][1]


def test_async_ui_loads_images_and_switches_selected_page(tmp_path):
    path = tmp_path / "two-pages.pdf"
    doc = pymupdf.open()
    for tag in ("R2-1", "G1-1"):
        doc.new_page().insert_text((100, 150), tag)
    doc.save(path)
    doc.close()
    root = tk.Tk()
    root.withdraw()
    try:
        pane = DrawingEvidencePane(root)
        entries = [
            {
                "path": str(path),
                "page": page,
                "bbox": [95, 135, 145, 155],
                "label": f"page {page}",
            }
            for page in (1, 2)
        ]
        pane.show_evidence({"Outline": {"entries": entries, "message": ""}})
        preview = pane.panes["Outline"]["preview"]
        deadline = time.monotonic() + 4
        while preview.source_image is None and time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert preview.source_image is not None
        old_pixels = preview.source_image.tobytes()
        pane.panes["Outline"]["choice"].current(1)
        pane._request("Outline")
        assert preview.source_image is None
        deadline = time.monotonic() + 4
        while preview.source_image is None and time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert preview.source_image is not None
        assert preview.source_image.tobytes() != old_pixels
        assert "Page 2" in pane.panes["Outline"]["status"].get()
        pane.clear()
        assert preview.source_image is None
    finally:
        root.destroy()


@pytest.mark.parametrize(
    "case", ["password", "corrupt", "bad-page", "outside", "nan"]
)
def test_unusable_evidence_fails_clearly(tmp_path, case):
    path = tmp_path / "source.pdf"
    doc = pymupdf.open()
    doc.new_page()
    options = (
        {
            "encryption": pymupdf.PDF_ENCRYPT_AES_256,
            "owner_pw": "owner",
            "user_pw": "secret",
        }
        if case == "password"
        else {}
    )
    doc.save(path, **options)
    doc.close()
    if case == "corrupt":
        path.write_bytes(b"not a PDF")
    entry = {
        "path": str(path),
        "page": 99 if case == "bad-page" else 1,
        "bbox": [10, 20, 30, 40],
    }
    if case == "outside":
        entry["bbox"] = [1000, 1000, 1010, 1010]
    if case == "nan":
        entry["bbox"][0] = float("nan")
    with pytest.raises(Exception):
        render_evidence(entry)


def test_worker_cancels_stale_selection_and_continues_after_error():
    import queue
    import threading

    jobs, results = queue.Queue(), queue.Queue()
    closed = threading.Event()
    generation = {"version": 2}
    jobs.put((1, [("Outline", 1, {}, True)]))
    jobs.put((2, [("Outline", 2, {}, True), ("Material list", 2, {}, False)]))

    def render(entry, focus):
        if focus:
            raise ValueError("outline unavailable")
        return b"material PNG"

    with patch(
        "drawing_evidence_ui.render_evidence", side_effect=render
    ) as mocked:
        worker = threading.Thread(
            target=DrawingEvidencePane._worker,
            args=(jobs, results, closed, generation),
        )
        worker.start()
        try:
            first = results.get(timeout=3)
            second = results.get(timeout=3)
            assert first == (2, "Outline", 2, None, "outline unavailable")
            assert second == (2, "Material list", 2, b"material PNG", None)
            assert mocked.call_count == 2
        finally:
            closed.set()
            worker.join(timeout=3)
        assert not worker.is_alive()


def test_group_click_populates_evidence_and_candidate_switch_narrows_row():
    root = tk.Tk()
    root.withdraw()
    try:
        tree, _, report = pompano_tree()
        tab = PartDiscoveryTab(
            root,
            material_tab=SimpleNamespace(report=report),
            on_compare=lambda *_: None,
        )
        tab.tree_data = tree
        tab.search_text.set("R2-1")
        equipment = tab.tree.get_children()[0]
        group = tab.tree.get_children(equipment)[0]
        tab.tree.selection_set(group)
        tab._selected(None)
        assert tab._selection()[0] == "device_group"
        assert len(tab.evidence.panes["Material list"]["entries"]) == 2
        part = tab.tree.get_children(group)[0]
        candidate = tab.tree.get_children(part)[0]
        tab.tree.selection_set(candidate)
        tab._selected(None)
        assert len(tab.evidence.panes["Material list"]["entries"]) == 1
        tab.search_text.set("no-such-part")
        assert not tab.evidence.panes["Outline"]["entries"]
    finally:
        root.destroy()


def test_stale_results_and_independent_failures():
    root = tk.Tk()
    root.withdraw()
    try:
        pane = DrawingEvidencePane(root)
        version = pane.version
        request = pane.panes["Outline"]["request"]
        pane.clear()
        assert not pane._accept_result(
            (version, "Outline", request, None, "old error")
        )
        assert pane._accept_result(
            (pane.version, "Outline", request, None, "missing PDF")
        )
        assert pane.panes["Outline"]["status"].get() == "missing PDF"
        assert pane.panes["Material list"]["status"].get() == ""
        assert not pane._accept_result(
            (pane.version, "Outline", request - 1, None, "old page")
        )
    finally:
        root.destroy()


def test_removed_schematic_pane_tolerates_legacy_evidence():
    root = tk.Tk()
    root.withdraw()
    try:
        pane = DrawingEvidencePane(root)
        pane.show_evidence(
            {
                "Outline": {"entries": [], "message": "Outline unresolved"},
                "Material list": {
                    "entries": [],
                    "message": "Material unresolved",
                },
                "Schematic": {
                    "entries": [{"path": "missing-wiring.pdf"}],
                    "message": "old",
                },
            }
        )
        assert set(pane.panes) == {"Outline", "Material list", "Part PDF"}
        assert pane.panes["Outline"]["status"].get() == "Outline unresolved"
        assert (
            pane.panes["Material list"]["status"].get() == "Material unresolved"
        )
        assert all(not p["entries"] for p in pane.panes.values())
    finally:
        root.destroy()


def test_tree_build_and_selection_need_no_schematic(tmp_path):
    root = tk.Tk()
    root.withdraw()
    try:
        tree, _, report = pompano_tree()
        plate_data = json.loads(
            (
                Path(__file__).parent
                / "fixtures/part_discovery/pompano_ocr.json"
            ).read_text()
        )["outline"]
        outline = tmp_path / "outline.pdf"
        panel = tmp_path / "panel.dxf"
        outline.write_bytes(b"mocked outline input")
        panel.write_bytes(b"mocked DXF input")
        tab = PartDiscoveryTab(
            root,
            material_tab=SimpleNamespace(report=report),
            on_compare=lambda *_: None,
        )
        tab.outline_path.set(str(outline))
        tab.panel_path.set(str(panel))
        tab.roots.set("")
        assert not hasattr(tab, "schematic_path")
        assert not hasattr(tab, "schematic_pages")
        assert set(tab.evidence.panes) == {"Outline", "Material list", "Part PDF"}

        def run_worker(*, target, args, daemon):
            return SimpleNamespace(start=lambda: target(*args))

        with (
            patch("part_discovery_ui.read_nameplates", return_value=plate_data),
            patch(
                "part_discovery_ui.refine_outline_locations",
                return_value=plate_data,
            ),
            patch("part_discovery_ui.extract_dxf", return_value={"parts": []}),
            patch(
                "part_discovery_ui.extract_detail_measurements",
                return_value={"details": {}},
            ),
            patch("part_discovery_ui.threading.Thread", side_effect=run_worker),
            patch("part_discovery_ui.messagebox.showerror") as errors,
        ):
            tab._start()
        errors.assert_not_called()
        event = tab.events.get_nowait()
        assert event[0] == "done", event
        built = event[1]
        assert "schematic" not in built
        assert all("schematic_hits" not in n for n in built["nodes"])
        tab.tree_data = built
        tab.search_text.set("R2-1")
        equipment = tab.tree.get_children()[0]
        group = tab.tree.get_children(equipment)[0]
        tab.tree.selection_set(group)
        tab._selected(None)
        assert len(tab.evidence.panes["Material list"]["entries"]) == 2
        assert "schematic" not in tab.details.get("1.0", "end").lower()
    finally:
        root.destroy()
