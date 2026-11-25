"""Clutter filtering preserves source identity, mounting parts and manual choices."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_auto_compare import available_source, compare_available_bom_pdfs, select_auto_pdf
from comparison.bom_pdf_inventory import build_bom_inventory, add_pdf_candidate, confirm_bom_pdf, prepare_bom_comparison, set_item_scope, validate_inventory
from comparison.part_discovery import build_part_tree, ready_parts
from comparison.pdf_choices import apply_part_exclusions, is_fuse, is_relay, is_excluded_part, recommended_pdf, visible_pdf_choices
from input.bom_lookup import candidate_matches, find_bom_pdfs, read_bom_rows
from part_discovery_ui import PartDiscoveryTab, visible_tree_nodes
from test_bom_auto_compare import auto_project
from test_bom_pdf_inventory import make_bom, make_pdf, project_files
from test_bom_outline import pompano, make_tab as make_outline_tab
from test_part_discovery import _inputs


def choice(name, score=100, **extra):
    return {
        "path": str(Path(name)),
        "score": score,
        "reason": "fixture",
        **extra,
    }


@pytest.mark.parametrize(
    "description,expected",
    [
        ("FUSE, 5A", True),
        ("FUSES 5 AMP", True),
        ("Fuse block, dead front", True),
        ("FUSE HOLDER", True),
        ("FUSED DISCONNECT SWITCH", False),
        ("CIRCUIT BREAKER", False),
        ("CONFUSED INDICATOR", False),
        ("PILOT LIGHT", False),
    ],
)
def test_fuse_scope_uses_description_not_tags(description, expected):
    assert (
        is_fuse(
            {
                "description": description,
                "location": "F1",
                "manufacturer_info": "FuseBrand",
            }
        )
        is expected
    )


def test_sel_family_manuals_and_processor_drawings_do_not_fill_the_default_list():
    row = {
        "description": "ANNUNCIATOR",
        "part_number": "X-001-070",
        "manufacturer_info": "SEL - 2411A1A3",
    }
    names = [
        "SEL 2411.pdf",
        "SEL 2411 order form.pdf",
        "SEL 2411 Instruction Manual.pdf",
        "73-252-567 SEL 2411 Cover Plate.pdf",
        "73-152-997 SEL-2411 I-O PROCESSOR.pdf",
        "SEL 2411A1A3 mounting dimensions.pdf",
        "SEL 2411A1A3 Instruction Manual.pdf",
    ]
    candidates = candidate_matches(row, [Path(n) for n in names], limit=None)
    visible = visible_pdf_choices(candidates)
    assert [Path(c["path"]).name for _, c in visible] == [
        "SEL 2411A1A3 mounting dimensions.pdf"
    ]
    assert len(visible_pdf_choices(candidates, show_more=True)) == len(names)
    assert all(c["score"] >= 85 for _, c in visible)
    assert candidates[0]["path"].endswith("mounting dimensions.pdf")


def test_filter_keeps_original_indices_pinned_reviews_manual_adds_and_filename_search():
    candidates = [
        choice("SEL 2411 manual.pdf", 40),
        choice("SEL 2411A1A3 drawing.pdf"),
        choice("Added manual.pdf", 0, manual=True),
        choice("SEL 2411 other.pdf", 40),
    ]
    assert [i for i, _ in visible_pdf_choices(candidates)] == [1, 2]
    assert [
        i
        for i, _ in visible_pdf_choices(
            candidates, pinned=[candidates[0]["path"]]
        )
    ] == [0, 1, 2]
    assert [
        i for i, _ in visible_pdf_choices(candidates, query="other.pdf")
    ] == [1, 3, 2]
    assert [i for i, _ in visible_pdf_choices(candidates, show_more=True)] == [
        1,
        3,
        0,
        2,
    ]
    assert recommended_pdf(
        choice("Vendor catalog.pdf", 80, evidence="native PDF text")
    )
    assert recommended_pdf(choice("73-252-567 Cover Plate.pdf", 110))
    assert not recommended_pdf(choice("Vendor Instruction Manual.pdf", 100))


def test_only_useful_full_match_can_run_automatically_and_revisions_still_need_choice():
    item = {
        "required": True,
        "bom": {"description": "ANNUNCIATOR"},
        "candidates": [
            choice("SEL 2411A1A3 manual.pdf"),
            choice("SEL 2411 other.pdf", 40),
            choice("SEL 2411A1A3 drawing.pdf"),
        ],
    }
    assert available_source(item)[0]["path"].endswith("drawing.pdf")
    item["candidates"].append(choice("SEL 2411A1A3 drawing Rev B.pdf"))
    assert available_source(item) == (None, "CHOOSE PDF")
    item["auto_pdf"] = {"path": item["candidates"][0]["path"], "pages": [1]}
    assert available_source(item)[0]["path"].endswith("manual.pdf")


@pytest.mark.parametrize("description", ["FUSE 5 AMP", "TRIP RELAY"])
def test_excluded_part_search_and_saved_inventory_never_reactivate_removed_parts(
    tmp_path,
    description,
):
    bom, folder = tmp_path / "bom.pdf", tmp_path / "drawings"
    folder.mkdir()
    make_bom(bom, [("W-F1", "ABB - FUSE-5A"), ("W-L1", "ABB - CL-100R")])
    # Use the BOM's actual text layout, replacing just the first description.
    import pymupdf

    with pymupdf.open(bom) as doc:
        page = doc[0]
        page.add_redact_annot(page.search_for("PILOT LIGHT")[0])
        page.apply_redactions()
        page.insert_text((156, 172), description)
        doc.save(tmp_path / "changed.pdf")
    bom = tmp_path / "changed.pdf"
    make_pdf(folder / "ABB FUSE-5A.pdf", ["ABB FUSE-5A"])
    project = build_bom_inventory(
        bom, [folder], search_text=True, cache_path=tmp_path / "cache.sqlite"
    )
    fuse = project["items"][0]
    assert len(project["items"]) == len(read_bom_rows(bom)) == 2
    assert (
        not fuse["required"] and not fuse["candidates"] and fuse["scope_note"]
    )
    assert validate_inventory(project)
    assert len(find_bom_pdfs(bom, [folder])[0]) == 1
    assert candidate_matches(fuse["bom"], [folder / "ABB FUSE-5A.pdf"]) == []
    prior = deepcopy(project)
    prior["items"][0].update(
        required=True,
        scope_note="",
        candidates=[choice(folder / "ABB FUSE-5A.pdf", manual=True)],
    )
    restored = build_bom_inventory(bom, [folder], previous=prior)
    assert (
        not restored["items"][0]["required"]
        and not restored["items"][0]["candidates"]
    )
    for operation in (
        lambda: add_pdf_candidate(fuse, folder / "ABB FUSE-5A.pdf"),
        lambda: confirm_bom_pdf(
            fuse, folder / "ABB FUSE-5A.pdf", "1", "reviewed"
        ),
        lambda: select_auto_pdf(fuse, folder / "ABB FUSE-5A.pdf", "1"),
        lambda: set_item_scope(fuse, True, "include"),
    ):
        with pytest.raises(ValueError):
            operation()


@pytest.mark.parametrize("description", ["FUSE", "PROTECTIVE RELAY"])
def test_excluded_parts_with_old_approved_pdfs_cannot_enter_automatic_or_reviewed_comparison(
    auto_project, tmp_path, description
):
    project, panel = auto_project
    project["items"][0]["bom"]["description"] = description
    project["items"][0]["confirmed_pdf"] = {
        "path": "old-approved.pdf",
        "pages": [1],
    }
    assert available_source(project["items"][0]) == (None, "EXCLUDED")
    # Exercise real DXF comparison using a matching on-disk BOM row.
    rows = deepcopy([i["bom"] for i in project["items"]])
    project["items"][0]["confirmed_pdf"] = None
    with patch("comparison.bom_auto_compare.read_bom_rows", return_value=rows):
        result = compare_available_bom_pdfs(project, panel)
    assert result["items"][0]["measurement_comparison"]["status"] == "EXCLUDED"
    assert result["automatic_comparison"]["compared"] == 1
    assert result["automatic_comparison"]["total"] == 1
    with patch("comparison.bom_pdf_inventory.read_bom_rows", return_value=rows):
        with pytest.raises(ValueError, match="need PDF review"):
            prepare_bom_comparison(project, panel, tmp_path / "prepared")
    assert not project["items"][0]["required"]


@pytest.fixture
def window():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


def test_bom_ui_is_compact_filters_without_changing_selected_pdf_and_can_show_details(
    window, project_files
):
    bom, folder, _, _ = project_files
    project = build_bom_inventory(bom, [folder])
    project["items"][0]["candidates"] = [
        choice("SEL manual.pdf", 40),
        choice("SEL drawing.pdf"),
    ]
    tab = BomPdfTab(
        window,
        bom_path=tk.StringVar(value=str(bom)),
        panel_path=tk.StringVar(),
        roots=tk.StringVar(),
        on_compare=Mock(),
    )
    tab.auto_compare.set(False)
    tab.project = project
    tab._populate()
    assert tab.tree["displaycolumns"] == (
        "status",
        "comparison",
        "reason",
        "part",
        "type",
    )
    assert (
        not tab.details.winfo_manager()
        and not tab.review_controls.winfo_manager()
    )
    parent = tab.tree.get_children()[0]
    visible = [
        row for row in tab.tree.get_children(parent) if row in tab.locations
    ]
    assert len(visible) == 1
    tab.tree.selection_set(visible[0])
    assert tab._selection()[1]["path"].endswith("drawing.pdf")
    tab.show_more_pdfs.set(True)
    tab._populate()
    assert tab._selection()[1]["path"].endswith("drawing.pdf")
    assert (
        len(
            [
                row
                for row in tab.tree.get_children(parent)
                if row in tab.locations
            ]
        )
        == 2
    )
    tab._review_pdf()
    assert tab.show_details.get() and tab.details.winfo_manager() == "grid"
    assert tab.review_controls.winfo_manager() == "grid"
    assert "pdf" in tab.tree["displaycolumns"]


def test_part_tree_hides_fuses_and_supporting_pdfs_but_keeps_all_device_parts(
    window,
):
    outline, report, _ = _inputs()
    fuse = deepcopy(report["results"][0])
    fuse["material"].update(device="FU1", description="FUSE")
    fuse["bom"].update(
        item="F1", description="FUSE", manufacturer_info="Vendor - FUSE5A"
    )
    report["results"].append(fuse)
    tree = build_part_tree(outline, report)
    candidates = tree["nodes"][0]["candidates"]
    candidates[0]["pdf_candidates"] = [
        choice("SEL 2411 manual.pdf", 40),
        choice("SEL 2411A1A3 drawing.pdf"),
    ]
    tab = PartDiscoveryTab(
        window, material_tab=SimpleNamespace(report=report), on_compare=Mock()
    )
    tab.tree_data = tree
    tab._populate()
    assert tab.tree["displaycolumns"] == ("status", "type")
    assert (
        not tab.details.winfo_manager()
        and not tab.equipment_controls.winfo_manager()
    )
    assert not any(
        is_fuse({"description": n["nameplate"]["text"]})
        for _, n in visible_tree_nodes(tree, "")
    )
    visible_pdfs = [
        tab.tree.item(row, "text")
        for row, position in tab.tree_items.items()
        if position[0] == "pdf"
    ]
    assert (
        "SEL 2411A1A3 drawing.pdf" in visible_pdfs
        and "SEL 2411 manual.pdf" not in visible_pdfs
    )
    selected_pdf = next(
        row for row, position in tab.tree_items.items() if position[0] == "pdf"
    )
    tab.tree.selection_set(selected_pdf)
    selected_path = tab._selection()[3]["path"]
    with patch("part_discovery_ui.simpledialog.askstring") as ask:
        tab._confirm_pdf()
    ask.assert_not_called()
    assert (
        tab.show_details.get()
        and tab.equipment_controls.winfo_manager() == "grid"
    )
    tab.show_more_pdfs.set(True)
    tab._populate()
    assert tab._selection()[3]["path"] == selected_path
    assert any(
        tab.tree.item(row, "text") == "SEL 2411 manual.pdf"
        for row, position in tab.tree_items.items()
        if position[0] == "pdf"
    )
    # An older saved confirmed fuse link is still barred from comparison.
    node = next(
        n
        for n in tree["nodes"]
        if n.get("kind") == "device_part"
        and is_fuse(n["candidates"][0]["material"])
    )
    node.update(
        layout_verified=True,
        part_link_confirmed=True,
        selected_result_index=node["candidates"][0]["result_index"],
        confirmed_pdf={"path": "fuse.pdf"},
    )
    assert all(r["tag"] != node["tag"] for r in ready_parts(tree))


def test_real_pompano_keeps_r2_r1_g1_and_removes_all_fuse_rows_from_view(
    window, pompano
):
    project, tree, _, _ = pompano
    tab = make_outline_tab(window, project, tree)
    labels = [
        tab.tree.item(r, "text") for r in tab.tree.get_children("outline:NP7")
    ]
    assert all(
        any(label.startswith(tag + " ") for label in labels)
        for tag in ("R2-1", "R1-1", "G1-1")
    )
    assert len(project["items"]) == len(tab.project["items"]) == 63
    assert any(is_fuse(i["bom"]) for i in tab.project["items"])
    assert any(is_relay(i["bom"]) for i in tab.project["items"])
    for index, _ in tab.locations.values():
        assert not is_excluded_part(tab.project["items"][index]["bom"])
    tab.show_more_pdfs.set(True)
    tab._populate()
    for index, _ in tab.locations.values():
        assert not is_excluded_part(tab.project["items"][index]["bom"])


@pytest.mark.parametrize(
    "description,expected",
    [
        ("TRIP RELAY", True),
        ("PROTECTIVE RELAYS", True),
        ("Relay socket", True),
        ("TIME-DELAY RELAY", True),
        ("PILOT LIGHT", False),
        ("LED BULB", False),
        ("RELAYED SIGNAL LABEL", False),
    ],
)
def test_relay_description_exclusion_keeps_pilot_light_device_tags(
    description, expected
):
    row = {
        "description": description,
        "location": "R2-1 R1-1 G1-1",
        "part_number": "RELAY123",
    }
    assert is_relay(row) is expected


def test_part_tree_hides_relay_devices_even_when_searched(window):
    outline, report, _ = _inputs()
    relay = deepcopy(report["results"][0])
    relay["material"].update(device="K1", description="TRIP RELAY")
    relay["bom"].update(
        item="101", description="TRIP RELAY", manufacturer_info="SEL - 12345"
    )
    report["results"].append(relay)
    tree = build_part_tree(outline, report)
    assert any(
        is_relay(c["material"]) for n in tree["nodes"] for c in n["candidates"]
    )
    tab = PartDiscoveryTab(
        window, material_tab=SimpleNamespace(report=report), on_compare=Mock()
    )
    tab.tree_data = tree
    tab.show_more_pdfs.set(True)
    tab.search_text.set("TRIP RELAY")
    for row, position in tab.tree_items.items():
        if position[2] is not None:
            candidate = tree["nodes"][position[1]]["candidates"][position[2]]
            assert not is_excluded_part(
                candidate["material"]
            ) and not is_excluded_part(candidate["bom"])
