"""Exact switch Location lookup, reviewed outline mappings, and clickable evidence."""

from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import tkinter as tk
from unittest.mock import patch

import pymupdf
import pytest

from comparison.bom_outline import attach_outline_tree, outline_groups, set_outline_group
from comparison.bom_pdf_inventory import validate_inventory
from comparison.switch_links import (
    location_tags,
    bom_location_indexes,
    outline_switches,
    resolve_switch_link,
    confirm_switch_link,
    clear_switch_link,
)
from comparison.part_discovery import parse_device_callouts
from drawing_evidence_ui import render_switch_overview
from drawing_preview import ZoomablePreview
from input.pdf_dimensions import file_digest
from test_bom_outline import pompano, make_tab


@pytest.mark.parametrize(
    "value, expected",
    [
        ("01D1, 01D2, 01G1, 01G2", ["01D1", "01D2", "01G1", "01G2"]),
        ("01D1 - 01D3", ["01D1", "01D2", "01D3"]),
        ("01G1 THRU 01G2 (2 places)", ["01G1", "01G2"]),
        ("S01 – S03", ["S01", "S02", "S03"]),
        ("R2-1 TO R2-3", ["R2-1", "R2-2", "R2-3"]),
        ("01", ["01"]),
        ("O1", ["O1"]),
        ("01D3 - 01D1", ["01D3-01D1"]),
    ],
)
def test_location_tag_boundaries_ranges_and_zeros(value, expected):
    assert location_tags(value) == expected


@pytest.mark.parametrize(
    "role", [None, "", "warning", "control_switch:local_remote"]
)
def test_nameplate_with_no_candidate_rows_accepts_nullable_role(role):
    node = {
        "kind": "nameplate",
        "tag": "NP1",
        "role": role,
        "nameplate": {"text": "LOCAL / REMOTE"},
        "candidates": [],
    }
    project = {
        "items": [],
        "outline_organization": {"tree": {"nodes": [node], "outline": {}}},
    }
    before = deepcopy(project)
    switches = outline_switches(project)
    assert [s["np_tag"] for s in switches] == (
        ["NP1"] if role and role.startswith("control_switch:") else []
    )
    assert project == before


def test_outline_cs_tag_matches_exact_bom_switch_location_without_description():
    row = {
        "description": "CONTROL SWITCH OPEN CLOSE",
        "part_number": "73-254-084-001",
        "location": "CS-QZ6, CS-QZ6/G, CS-QZ9",
    }
    nodes = [
        {"kind": "nameplate", "tag": tag, "role": "equipment:disconnect_switch",
         "nameplate": {"text": "DISCONNECT SWITCH"}, "project_description": "DISCONNECT SWITCH", "candidates": []}
        for tag in ("CS-QZ6", "CS-QZ6/G", "CS-QZ9/G")
    ]
    project = {"items": [{"bom": row}], "outline_organization":
               {"tree": {"nodes": nodes, "outline": {}}}}
    matches = {switch["np_tag"]: switch for switch in outline_switches(project)}
    assert matches["CS-QZ6"]["possible_tags"] == ["CS-QZ6"]
    assert matches["CS-QZ6"]["device_tag"] == "CS-QZ6"
    assert matches["CS-QZ6/G"]["device_tag"] == "CS-QZ6/G"
    assert "CS-QZ9/G" not in matches


def test_exact_pompano_tags_find_three_switch_parts_despite_model_conflicts(
    pompano,
):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    before = deepcopy(project)
    expected = {
        "01": ("NP7", "97", "73-253-913-001", True),
        "01D1": ("NP5", "99", "73-151-146-001", True),
        "01D2": ("NP8", "99", "73-151-146-001", True),
        "01G1": ("NP6", "99", "73-151-146-001", True),
        "01G2": ("NP9", "99", "73-151-146-001", True),
        "01G3": ("NP10", "144", "73-254-099-001", False),
        "01G4": ("NP12", "144", "73-254-099-001", False),
    }
    for tag, (np, item, part, conflict) in expected.items():
        link = resolve_switch_link(project, np, tag)
        assert link["location_status"] == "EXACT LOCATION"
        assert link["outline_status"] == "UNCONFIRMED / REVIEW"
        assert [
            (r["bom"]["item"], r["bom"]["part_number"]) for r in link["rows"]
        ] == [(item, part)]
        assert link["model_conflict"] == conflict
        assert (
            link["rows"][0]["pdfs"] == []
        )  # No invented PDF when the search is empty.
    for wrong in ("1", "O1", "01D", "01G10", "01D10"):
        assert bom_location_indexes(project, wrong) == []
    assert project == before


def test_nameplate_type_limits_suggestions_without_guessing_numeric_order(
    pompano,
):
    project, tree, _, _ = pompano
    switches = {
        s["np_tag"]: s
        for s in outline_switches(attach_outline_tree(project, tree))
    }
    assert set(switches) == {"NP5", "NP6", "NP7", "NP8", "NP9", "NP10", "NP12"}
    assert switches["NP5"]["possible_tags"] == ["01D1", "01D2"]
    assert switches["NP6"]["possible_tags"] == ["01G1", "01G2"]
    assert switches["NP7"]["possible_tags"] == ["01"]
    assert switches["NP10"]["possible_tags"] == ["01G3", "01G4"]
    assert all(s["device_tag"] is None for s in switches.values())
    assert all(s["source"]["page"] == 12 for s in switches.values())


def test_main_outline_tree_shows_switch_parts_before_any_link_confirmation(
    pompano,
):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    before = deepcopy(project)
    groups = {g["tag"]: g for g in outline_groups(project)}
    for np, item, tags in [
        ("NP5", "99", {"01D1", "01D2"}),
        ("NP6", "99", {"01G1", "01G2"}),
        ("NP8", "99", {"01D1", "01D2"}),
        ("NP9", "99", {"01G1", "01G2"}),
        ("NP10", "144", {"01G3", "01G4"}),
        ("NP12", "144", {"01G3", "01G4"}),
    ]:
        devices = [d for d in groups[np]["devices"] if d.get("switch")]
        assert len(devices) == 1
        assert set(devices[0]["possible_tags"]) == tags
        assert devices[0]["association"]["status"] == "REVIEW"
        assert [
            project["items"][p["index"]]["bom"]["item"]
            for p in devices[0]["parts"]
        ] == [item]
    cb = [d for d in groups["NP7"]["devices"] if d.get("switch")]
    assert len(cb) == 1 and cb[0]["label"] == "01"
    assert len(project["items"]) == 63 and project == before


def test_default_switch_groups_keep_alternative_bom_parts_visible_for_review(
    pompano,
):
    project, tree, _, _ = pompano
    extra = deepcopy(
        next(i for i in project["items"] if i["bom"]["item"] == "144")
    )
    extra["id"] = "switch-variant"
    extra["bom"].update(item="999", part_number="OTHER-SWITCH")
    project["items"].append(extra)
    group = next(
        g
        for g in outline_groups(attach_outline_tree(project, tree))
        if g["tag"] == "NP10"
    )
    assert len(group["devices"]) == 1
    assert group["devices"][0]["association"]["status"] == "REVIEW"
    assert {
        project["items"][p["index"]]["bom"]["part_number"]
        for p in group["devices"][0]["parts"]
    } == {"73-254-099-001", "OTHER-SWITCH"}


def test_manual_switch_tag_claim_is_not_suggested_under_another_outline(
    pompano,
):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    confirm_switch_link(
        project, "NP10", "01G3", "Checked first fast ground switch"
    )
    groups = {g["tag"]: g for g in outline_groups(project)}
    assert [d["label"] for d in groups["NP10"]["devices"]] == ["01G3"]
    assert [d["label"] for d in groups["NP12"]["devices"]] == ["01G4"]
    assert not project["items"][0].get("confirmed_pdf")


def test_default_ui_has_collapsed_switch_pdfs_and_counts_found_not_reviewed(
    pompano,
):
    project, tree, _, _ = pompano
    for number in ("97", "99", "144"):
        item = next(i for i in project["items"] if i["bom"]["item"] == number)
        pdf = Path(tree["outline"]["path"]).with_name(
            item["bom"]["part_number"] + ".pdf"
        )
        pdf.write_bytes(Path(tree["outline"]["path"]).read_bytes())
        item["candidates"] = [
            {"path": str(pdf), "score": 110, "reason": "Exact internal number"}
        ]
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        for np, part in [
            ("NP5", "73-151-146-001"),
            ("NP6", "73-151-146-001"),
            ("NP8", "73-151-146-001"),
            ("NP9", "73-151-146-001"),
            ("NP10", "73-254-099-001"),
            ("NP12", "73-254-099-001"),
        ]:
            group = "outline:" + np
            assert tab.tree.set(group, "status") == "1/1 PDFs found"
            devices = tab.tree.get_children(group)
            assert not tab.tree.item(group, "open")
            assert len(devices) == 1 and not tab.tree.item(devices[0], "open")
            parts = tab.tree.get_children(devices[0])
            assert len(parts) == 1 and not tab.tree.item(parts[0], "open")
            assert tab.tree.set(parts[0], "part") == part
            pdfs = tab.tree.get_children(parts[0])
            assert (
                len(pdfs) == 1
                and tab.tree.item(pdfs[0], "text") == part + ".pdf"
            )
            tab.tree.selection_set(pdfs[0])
            tab._selected(None)
            assert tab._selection()[0]["bom"]["part_number"] == part
            assert tab.evidence.panes["Outline"]["entries"]
        assert not tab.project["outline_organization"].get("switch_bindings")
        assert all(not i["confirmed_pdf"] for i in tab.project["items"])
        tab.search.set("NP10")
        assert tab.tree.get_children() == ("outline:NP10",)
        tab.search.set("")
        tab._populate()
        assert tab.tree.exists("outline:NP12")
    finally:
        root.destroy()


def test_lookup_uses_bom_location_even_if_material_match_is_wrong(pompano):
    project, tree, _, _ = pompano
    for node in tree["nodes"]:
        if node.get("display_tag") == "01D1":
            node["candidates"][0]["bom"] = project["items"][0]["bom"]
    project = attach_outline_tree(project, tree)
    link = resolve_switch_link(project, "NP5", "01D1")
    assert link["rows"][0]["bom"]["part_number"] == "73-151-146-001"


def test_duplicate_location_retains_all_rows_and_marks_multiple_switches_review(
    pompano,
):
    project, tree, _, _ = pompano
    extra = deepcopy(
        next(i for i in project["items"] if i["bom"]["item"] == "99")
    )
    extra.update(id="additional-switch")
    extra["bom"].update(item="999", part_number="OTHER-SWITCH")
    project["items"].append(extra)
    project = attach_outline_tree(project, tree)
    link = resolve_switch_link(project, "NP5", "01D1")
    assert len(link["rows"]) == 2
    assert link["location_status"] == "MULTIPLE SWITCH PARTS / REVIEW"
    assert len(link["switch_indexes"]) == 2


def test_reviewed_switch_link_retains_every_part_pdf_and_other_mapping(pompano):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    before_items = deepcopy(project["items"])
    before_tree = deepcopy(project["outline_organization"]["tree"])
    link = confirm_switch_link(
        project, "NP5", "01D1", "Device tag checked on equipment schedule"
    )
    assert link["outline_status"] == "REVIEWED"
    confirm_switch_link(project, "NP8", "01D2", "Second disconnect checked")
    first = deepcopy(project["outline_organization"]["switch_bindings"]["NP5"])
    with pytest.raises(ValueError, match="already linked"):
        confirm_switch_link(project, "NP8", "01D1", "Duplicate tag")
    assert project["outline_organization"]["switch_bindings"]["NP5"] == first
    assert project["items"] == before_items
    assert project["outline_organization"]["tree"] == before_tree
    saved = json.loads(json.dumps(project))
    validate_inventory(saved)
    assert (
        resolve_switch_link(saved, "NP5", "01D1")["outline_status"]
        == "REVIEWED"
    )
    refreshed = attach_outline_tree(saved, tree)
    assert (
        refreshed["outline_organization"]["switch_bindings"]
        == saved["outline_organization"]["switch_bindings"]
    )
    tree["outline"]["sha256"] = "f" * 64
    refreshed = attach_outline_tree(saved, tree)
    assert "switch_bindings" not in refreshed["outline_organization"]


def test_clearing_one_mapping_keeps_others_and_grouping_follows_exact_location(
    pompano,
):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    confirm_switch_link(project, "NP5", "01D1", "Reviewed first disconnect")
    confirm_switch_link(project, "NP8", "01D2", "Reviewed second disconnect")
    groups = outline_groups(project)
    for np, tag in [("NP5", "01D1"), ("NP8", "01D2")]:
        group = next(g for g in groups if g["tag"] == np)
        device = next(d for d in group["devices"] if d["label"] == tag)
        assert device["association"]["status"] == "CONFIRMED"
        assert {
            project["items"][p["index"]]["bom"]["item"] for p in device["parts"]
        } == {"99"}
    clear_switch_link(project, "NP5")
    assert (
        resolve_switch_link(project, "NP5", "01D1")["outline_status"]
        == "UNCONFIRMED / REVIEW"
    )
    assert (
        resolve_switch_link(project, "NP8", "01D2")["outline_status"]
        == "REVIEWED"
    )


def test_printed_device_tag_can_resolve_without_inventing_a_tag_from_order(
    pompano,
):
    project, tree, _, _ = pompano
    node = next(n for n in tree["nodes"] if n["tag"] == "NP5")
    node["nameplate"]["text"] += " 01D1"
    project = attach_outline_tree(project, tree)
    assert (
        resolve_switch_link(project, "NP5", "01D1")["outline_status"]
        == "PRINTED TAG"
    )
    assert (
        resolve_switch_link(project, "NP5", "01D2")["outline_status"]
        == "UNCONFIRMED / REVIEW"
    )


def test_new_manual_group_correction_supersedes_only_that_switch_mapping(
    pompano,
):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    confirm_switch_link(project, "NP5", "01D1", "Original equipment evidence")
    confirm_switch_link(project, "NP9", "01G2", "Other ground switch checked")
    node = next(n for n in tree["nodes"] if n.get("display_tag") == "01D1")
    set_outline_group(
        project,
        None,
        "NP8",
        "New corrected equipment evidence",
        node_tag=node["tag"],
    )
    assert "NP5" not in project["outline_organization"]["switch_bindings"]
    assert (
        resolve_switch_link(project, "NP9", "01G2")["outline_status"]
        == "REVIEWED"
    )
    group = next(g for g in outline_groups(project) if g["tag"] == "NP8")
    assert any(d["label"] == "01D1" for d in group["devices"])


@pytest.mark.parametrize(
    "fault", ["blank-note", "missing-tag", "multiple-tags", "changed-source"]
)
def test_invalid_switch_confirmation_leaves_inventory_unchanged(pompano, fault):
    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    tag, note = "01D1", "Checked label"
    if fault == "blank-note":
        note = " "
    if fault == "missing-tag":
        tag = "WRONG"
    if fault == "multiple-tags":
        tag = "01D1, 01D2"
    if fault == "changed-source":
        Path(tree["outline"]["path"]).write_bytes(b"changed")
    before = deepcopy(project)
    with pytest.raises(ValueError):
        confirm_switch_link(project, "NP5", tag, note)
    assert project == before


def test_switch_ui_filters_exact_location_and_opens_its_pdf(pompano):
    project, tree, _, _ = pompano
    pdf = Path(tree["outline"]["path"]).with_name(
        "73-151-146-001 Control Switch.pdf"
    )
    pdf.write_bytes(Path(tree["outline"]["path"]).read_bytes())
    item = next(i for i in project["items"] if i["bom"]["item"] == "99")
    item["candidates"] = [
        {
            "path": str(pdf),
            "score": 110,
            "reason": "Exact internal part number",
            "lookup_kind": "part_number",
        }
    ]
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        tab._choose_switch("NP5")
        assert tab.switch_tag.get() == ""  # Paired switches are not guessed.
        assert {
            tab.project["items"][i]["bom"]["item"]
            for i, _ in tab.locations.values()
        } == {"99"}
        assert "CHOOSE TAG / REVIEW" in tab.switch_summary.get()
        tab.switch_tag.set("01D1")
        tab._lookup_switch()
        assert {
            tab.project["items"][i]["bom"]["item"]
            for i, _ in tab.locations.values()
        } == {"99"}
        assert "model difference" in tab.switch_summary.get()
        pdf_row = next(
            r for r, (_, c) in tab.locations.items() if c is not None
        )
        tab.tree.selection_set(pdf_row)
        tab._selected(None)
        with patch("bom_pdf_ui.open_pdf") as open_file:
            tab._open()
        assert open_file.call_args.args[0] == str(pdf)
        with patch(
            "bom_pdf_ui.simpledialog.askstring",
            return_value="Schedule reviewed",
        ):
            tab._confirm_switch()
        assert "REVIEWED" in tab.switch_summary.get()
        assert "model difference" in tab.switch_summary.get()
        tab._clear_switch()
        assert tab.tree.exists("outline:NP7")
        assert len(tab.project["items"]) == 63
    finally:
        root.destroy()


def test_digit_leading_switch_callouts_are_not_lost_or_substring_matched():
    def item(text, y):
        return {
            "text": text,
            "confidence": 0.99,
            "bbox": {"x0": 10, "y0": y, "x1": 30, "y1": y + 5},
        }

    result = parse_device_callouts(
        [
            item("01D1", 20),
            item("01G4", 40),
            item("8-M-S8", 60),
            item(".25", 80),
        ],
        scale=1,
    )
    assert [c["tag"] for c in result] == ["01D1", "01G4"]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_switch_overview_hitboxes_follow_pdf_rotation_without_fixed_regions(
    tmp_path, rotation
):
    path = tmp_path / "outline.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((80, 110), "NP5")
    page.set_rotation(rotation)
    doc.save(path)
    doc.close()
    entry = {
        "path": str(path),
        "sha256": file_digest(path),
        "page": 1,
        "switch_choices": [
            {
                "np_tag": "NP5",
                "source": {
                    "page": 1,
                    "coordinate_space": "unrotated",
                    "bbox": {"x0": 80, "y0": 90, "x1": 110, "y1": 115},
                },
            },
            {"np_tag": "legend-only", "source": None},
        ],
    }
    png, markers = render_switch_overview(entry)
    assert png.startswith(b"\x89PNG")
    assert len(markers) == 1 and markers[0]["key"] == "NP5"
    with pymupdf.open(path) as doc:
        p = doc[0]
        rect = pymupdf.Rect(80, 90, 110, 115) * p.rotation_matrix
        assert markers[0]["bbox"] == [
            rect.x0 / p.rect.width,
            rect.y0 / p.rect.height,
            rect.x1 / p.rect.width,
            rect.y1 / p.rect.height,
        ]


def test_click_marked_label_after_zoom_and_pan_drag_does_not_select(pompano):
    project, tree, _, _ = pompano
    path = Path(tree["outline"]["path"])
    png, markers = render_switch_overview(
        {
            "path": str(path),
            "sha256": file_digest(path),
            "page": 12,
            "switch_choices": outline_switches(
                attach_outline_tree(project, tree)
            ),
        }
    )
    root = tk.Tk()
    root.geometry("500x400")
    try:
        preview = ZoomablePreview(root)
        preview.pack(fill="both", expand=True)
        root.update()
        hits = []
        preview.show_png(png)
        preview.set_hotspots(markers, hits.append)
        preview.zoom_by(3)
        preview.canvas.xview_moveto(0.1)
        preview.canvas.yview_moveto(0.1)
        # The replay's 612x792 page places this NP outside it; use a known normalized marker.
        preview.set_hotspots(
            [{"key": "NP5", "bbox": [0.4, 0.4, 0.6, 0.6]}], hits.append
        )
        x = round(0.5 * preview.rendered_width - preview.canvas.canvasx(0))
        y = round(0.5 * preview.rendered_height - preview.canvas.canvasy(0))
        event = SimpleNamespace(x=x, y=y)
        preview._pan_start(event)
        preview._click_release(event)
        assert hits == ["NP5"]
        preview._pan_start(event)
        preview._pan_drag(SimpleNamespace(x=x + 20, y=y))
        preview._click_release(event)
        assert hits == ["NP5"]
        preview.set_message("Loading a new source")
        assert not preview.hotspots and preview.on_hotspot is None
    finally:
        root.destroy()
