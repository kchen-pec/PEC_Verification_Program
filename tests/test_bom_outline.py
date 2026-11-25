"""Outline organization retains the entire BOM and each device's source evidence."""

from copy import deepcopy
import json
from pathlib import Path
import queue
import threading
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_outline import (
    attach_outline_tree,
    organize_from_outline,
    outline_groups,
    set_outline_group,
)
from comparison.bom_pdf_inventory import validate_inventory, build_bom_inventory
from comparison.material_bom import compare_rows, parse_material_rows
from comparison.part_classification import classify_part
from comparison.pdf_choices import apply_part_exclusions
from comparison.part_discovery import build_part_tree
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from test_bom_pdf_inventory import make_pdf, project_files


@pytest.fixture
def pompano(tmp_path):
    data = json.loads(
        (
            Path(__file__).parent / "fixtures/part_discovery/pompano_ocr.json"
        ).read_text()
    )
    outline = tmp_path / "outline.pdf"
    material = tmp_path / "material.pdf"
    bom = tmp_path / "bom.pdf"
    make_pdf(outline, ["Drawing evidence replay"] * 14)
    make_pdf(material, ["Material evidence replay"])
    make_pdf(bom, ["BOM evidence replay"])
    plate_data = deepcopy(data["outline"])
    plate_data.update(path=str(outline), sha256=file_digest(outline))
    report = {
        "material_list": {
            "path": str(material),
            "sha256": file_digest(material),
            "pages": [1],
        },
        "actual_bom": {"path": str(bom), "sha256": file_digest(bom)},
        "results": compare_rows(
            parse_material_rows(data["material_items"]), data["bom_rows"]
        ),
    }
    tree = build_part_tree(plate_data, report)
    project = {
        "kind": "bom_pdf_inventory",
        "schema_version": 1,
        "bom": deepcopy(report["actual_bom"]),
        "search_folders": [],
        "indexed_pdfs": 0,
        "search_errors": [],
        "native_text_search": False,
        "items": [
            {
                "id": f"{index}:{row['item']}",
                "bom": deepcopy(row),
                "classification": classify_part({}, row),
                "required": True,
                "scope_note": "",
                "confirmed_pdf": None,
                "candidates": [],
            }
            for index, row in enumerate(data["bom_rows"])
        ],
    }
    return project, tree, report, plate_data


def part_indexes(groups):
    return {
        part["index"]
        for group in groups
        for device in group["devices"]
        for part in device["parts"]
        if part["index"] is not None
    }


def test_real_pompano_outline_groups_keep_all_63_bom_rows(pompano):
    project, tree, _, _ = pompano
    original = deepcopy(project)
    organized = attach_outline_tree(project, tree)
    groups = outline_groups(organized)
    assert project == original
    assert [g["tag"] for g in groups[:-1]] == [
        n["tag"] for n in tree["nodes"] if n["kind"] == "nameplate"
    ]
    assert len(groups) == 19
    assert len(project["items"]) == 63
    assert part_indexes(groups) == set(range(63))
    assert organized["items"] == project["items"]
    assert groups[-1]["tag"] is None


def test_cb_group_contains_all_lamp_assemblies_without_quantity_duplication(
    pompano,
):
    project, tree, _, _ = pompano
    groups = outline_groups(attach_outline_tree(project, tree))
    cb = next(g for g in groups if g["tag"] == "NP7")
    for tag, expected in [
        ("R2-1", {"134", "136"}),
        ("R1-1", {"134", "136"}),
        ("G1-1", {"134", "135"}),
    ]:
        device = next(d for d in cb["devices"] if d["label"] == tag)
        assert len(device["parts"]) == 2
        assert {
            project["items"][p["index"]]["bom"]["item"] for p in device["parts"]
        } == expected
        assert device["association"]["status"] == "REVIEW"
    bulb = next(i for i in project["items"] if i["bom"]["item"] == "134")
    assert len([i for i in project["items"] if i["id"] == bulb["id"]]) == 1
    assert (
        len(
            [
                p
                for d in cb["devices"]
                for p in d["parts"]
                if p["index"] is not None
                and project["items"][p["index"]]["id"] == bulb["id"]
            ]
        )
        >= 3
    )


def test_shared_generic_words_do_not_move_outlet_or_capacitor_to_wrong_outline(
    pompano,
):
    project, tree, _, _ = pompano
    groups = outline_groups(attach_outline_tree(project, tree))
    capacitor = next(g for g in groups if g["tag"] == "NP13")
    assert capacitor["devices"] == []
    ground = next(g for g in groups if g["tag"] == "NP6")
    assert not any(
        "OUTLET" in project["items"][p["index"]]["bom"]["description"]
        for d in ground["devices"]
        for p in d["parts"]
        if p["index"] is not None
    )
    assert any(
        d["label"] == "HMI"
        for g in groups
        if g["tag"] == "NP2"
        for d in g["devices"]
    )


def test_material_only_rows_remain_visible_without_fabricating_bom_items(
    pompano,
):
    project, tree, _, _ = pompano
    groups = outline_groups(attach_outline_tree(project, tree))
    references = [p for g in groups for d in g["devices"] for p in d["parts"]]
    material = [p for p in references if p["index"] is None]
    assert material
    represented_material = {
        p["result_index"] for p in references if "result_index" in p
    }
    assert represented_material == set(
        range(tree["inventory"]["material_rows"])
    )
    assert all(p["material"]["description"] for p in material)
    assert len(project["items"]) == 63


def test_manual_move_changes_only_one_device_and_preserves_pdf_results(pompano):
    project, tree, _, _ = pompano
    project["items"][0]["measurement_comparison"] = {"status": "POSSIBLE MATCH"}
    organized = attach_outline_tree(project, tree)
    before = deepcopy(organized["items"])
    r2 = next(n for n in tree["nodes"] if n.get("display_tag") == "R2-1")
    set_outline_group(
        organized,
        None,
        "NP8",
        "Reviewed corrected outline group",
        node_tag=r2["tag"],
    )
    nodes = organized["outline_organization"]["tree"]["nodes"]
    assert all(
        n["parent_tag"] == "NP8"
        for n in nodes
        if n.get("display_tag") == "R2-1"
    )
    assert all(
        n["parent_tag"] == "NP7"
        for n in nodes
        if n.get("display_tag") in {"R1-1", "G1-1"}
    )
    assert organized["items"] == before
    assert part_indexes(outline_groups(organized)) == set(range(63))


def test_bom_only_part_can_be_grouped_by_reviewed_drawing_evidence(pompano):
    project, tree, _, _ = pompano
    organized = attach_outline_tree(project, tree)
    groups = outline_groups(organized)
    fallback = next(
        p
        for d in groups[-1]["devices"]
        for p in d["parts"]
        if p["node_tag"] is None
    )
    index = fallback["index"]
    set_outline_group(
        organized, index, "NP7", "Reviewed bracket in CB enclosure"
    )
    groups = outline_groups(organized)
    assert index in part_indexes([g for g in groups if g["tag"] == "NP7"])
    assert index not in part_indexes([groups[-1]])
    organized["outline_organization"]["tree"]["outline"]["sha256"] = "f" * 64
    assert index in part_indexes([outline_groups(organized)[-1]])


@pytest.mark.parametrize("path_style", ("native", "browse", "mixed"))
def test_existing_reviewed_tree_is_reused_without_ocr(pompano, path_style):
    project, tree, report, _ = pompano
    outline_path = tree["outline"]["path"]
    material_path = report["material_list"]["path"]
    if path_style != "native":
        outline_path = Path(outline_path).as_posix()
    if path_style == "browse":
        material_path = Path(material_path).as_posix()
    with patch("comparison.bom_outline.compare_documents") as compare, patch(
        "comparison.bom_outline.read_nameplates"
    ) as read:
        result = organize_from_outline(
            project,
            outline_path,
            12,
            material_path=material_path,
            material_report=report,
            existing_tree=tree,
        )
    compare.assert_not_called()
    read.assert_not_called()
    reused = deepcopy(result["outline_organization"]["tree"])
    for node in reused['nodes']:
        node.pop('drawing_search', None)
    assert reused == tree


def test_missing_report_reads_material_and_outline_using_existing_parsers(
    pompano,
):
    project, tree, report, plates = pompano
    with patch(
        "comparison.bom_outline.compare_documents", return_value=report
    ) as compare, patch(
        "comparison.bom_outline.read_nameplates", return_value=plates
    ) as read, patch(
        "comparison.bom_outline.refine_outline_locations", return_value=plates
    ):
        result = organize_from_outline(
            project,
            tree["outline"]["path"],
            12,
            material_path=report["material_list"]["path"],
            material_pages="1-2",
        )
    assert compare.call_args.kwargs["material_pages"] == "1-2"
    assert read.call_args.kwargs["page_number"] == 12
    assert part_indexes(outline_groups(result)) == set(range(63))


def test_canceled_organization_retains_original_inventory(pompano):
    project, tree, _, _ = pompano
    original = deepcopy(project)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        organize_from_outline(
            project, tree["outline"]["path"], 12, cancel=cancel
        )
    assert project == original


@pytest.mark.parametrize(
    "fault", ["bom", "parent", "kind", "duplicate", "nodes"]
)
def test_invalid_saved_outline_organization_is_rejected(pompano, fault):
    project, tree, _, _ = pompano
    organized = attach_outline_tree(project, tree)
    saved = organized["outline_organization"]["tree"]
    if fault == "bom":
        saved["bom_sha256"] = "f" * 64
    elif fault == "parent":
        next(n for n in saved["nodes"] if n["kind"] == "device_part")[
            "parent_tag"
        ] = "NP999"
    elif fault == "kind":
        saved["nodes"][0]["kind"] = "unknown"
    elif fault == "duplicate":
        saved["nodes"].append(deepcopy(saved["nodes"][0]))
    else:
        saved["nodes"] = "invalid"
    with pytest.raises(ValueError):
        validate_inventory(organized)


def make_tab(root, project, tree):
    tab = BomPdfTab(
        root,
        bom_path=tk.StringVar(value=project["bom"]["path"]),
        panel_path=tk.StringVar(),
        roots=tk.StringVar(),
        on_compare=Mock(),
    )
    tab.auto_compare.set(False)
    tab.outline_path.set(tree["outline"]["path"])
    tab.outline_page.set(str(tree["outline"]["page"]))
    tab.project = attach_outline_tree(project, tree)
    tab._populate()
    return tab


def test_ui_outline_device_part_structure_keeps_canonical_bom_actions(pompano):
    project, tree, _, _ = pompano
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        cb = "outline:NP7"
        r2 = next(
            row
            for row in tab.tree.get_children(cb)
            if tab.tree.item(row, "text").startswith("R2-1 ")
        )
        children = tab.tree.get_children(r2)
        assert len(children) == 2
        tab.tree.selection_set(r2)
        tab._selected(None)
        assert len(tab.evidence.panes["Material list"]["entries"]) == 2
        assert tab.evidence.panes["Outline"]["entries"][0]["page"] == 12
        assert "Outline grouping does not confirm" in tab.details.get(
            "1.0", "end"
        )
        tab.tree.selection_set(children[0])
        tab._selected(None)
        item, _ = tab._selection()
        assert item is tab.project["items"][tab.locations[children[0]][0]]
        assert len(tab.evidence.panes["Material list"]["entries"]) == 1
    finally:
        root.destroy()


def test_search_outline_or_device_retains_ancestors_and_type_filters(pompano):
    project, tree, _, _ = pompano
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        tab.search.set("R2-1")
        assert "outline:NP7" in tab.tree.get_children()
        assert all(
            tab.tree.item(r, "text").startswith("R2-1 ")
            for r in tab.tree.get_children("outline:NP7")
        )
        tab.search.set("NP7")
        assert tab.tree.get_children() == ("outline:NP7",)
        assert tab.tree.get_children("outline:NP7")
        tab.part_type.set("Electrical")
        assert tab.tree.exists("outline:NP7")
        assert all(
            tab.project["items"][index]["classification"]["category"]
            == "Electrical"
            for index, _ in tab.locations.values()
        )
        assert len(tab.project["items"]) == 63
    finally:
        root.destroy()


def test_refresh_keeps_expanded_devices_and_part_selection(pompano):
    project, tree, _, _ = pompano
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        group = next(
            r
            for r in tab.tree.get_children("outline:NP7")
            if tab.tree.item(r, "text").startswith("R2-1 ")
        )
        tab.tree.item(group, open=True)
        part = tab.tree.get_children(group)[0]
        tab.tree.selection_set(part)
        tab._populate()
        assert tab.tree.item(group, "open")
        assert tab.tree.selection() == (part,)
    finally:
        root.destroy()


def test_device_labels_include_bom_names_without_changing_tags_or_project(pompano):
    project, tree, _, _ = pompano
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        tab.pdf_discovery_only = True
        tab._populate()
        before = deepcopy(tab.project)
        tab._populate()
        seen = set()
        for row, location in tab.group_locations.items():
            if location['kind'] != 'device':
                continue
            tag = location['device']['label']
            names = []
            for part in location['device']['parts']:
                source = tab.project['items'][part['index']]['bom'] if part['index'] is not None else part['material']
                name = source.get('description', '').split(',', 1)[0].strip()
                if name and name not in names:
                    names.append(name)
            if names:
                text = tab.tree.item(row, 'text')
                assert text.startswith(tag + ' — ')
                assert all(name in text for name in names)
                assert tab.tree.set(row, 'location') == tag
                seen.update(names)
        assert 'CONTROL SWITCH' in seen
        assert 'RELAY' in seen
        assert tab.project == before
    finally:
        root.destroy()


def test_saved_inventory_restores_outline_groups_and_page(pompano, tmp_path):
    project, tree, _, _ = pompano
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        path = tmp_path / "inventory.json"
        with patch(
            "bom_pdf_ui.filedialog.asksaveasfilename", return_value=str(path)
        ):
            tab._save()
        saved = json.loads(path.read_text())
        assert validate_inventory(saved)
        tab.outline_path.set("")
        tab.project = None
        with patch(
            "bom_pdf_ui.filedialog.askopenfilename", return_value=str(path)
        ):
            tab._load()
        assert tab.outline_path.get() == tree["outline"]["path"]
        assert tab.outline_page.get() == "12"
        assert tab.tree.exists("outline:NP7")
        assert part_indexes(outline_groups(tab.project)) == set(range(63))
    finally:
        root.destroy()


def test_automatic_measurement_result_keeps_current_outline_organization(
    pompano,
):
    project, tree, _, _ = pompano
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        from comparison.bom_auto_compare import comparison_request_key

        result = deepcopy(project)
        result["automatic_comparison"] = {
            "request_key": comparison_request_key(project, ""),
            "compared": 0,
            "total": 63,
        }
        tab._job_manual = True
        tab.events.put(("done", "auto", result))
        tab._poll()
        assert tab.project["outline_organization"]["tree"] == tree
        assert tab.tree.exists("outline:NP7")
    finally:
        root.destroy()


def test_worker_organizes_and_all_rows_remain_in_results(pompano):
    project, tree, report, _ = pompano
    events = queue.Queue()
    BomPdfTab._worker(
        "organize",
        {
            "project": project,
            "outline_path": tree["outline"]["path"],
            "outline_page": 12,
            "material_path": report["material_list"]["path"],
            "existing_tree": tree,
        },
        events,
        threading.Event(),
    )
    result = next(event for event in list(events.queue) if event[0] == 'done')
    assert result[:2] == ("done", "organize")
    assert part_indexes(outline_groups(result[2])) == set(range(63))


def test_search_again_preserves_saved_outline_groups(project_files, tmp_path):
    bom, library, _, _ = project_files
    project = build_bom_inventory(bom, [library])
    tree = {
        "bom_sha256": project["bom"]["sha256"],
        "outline": {"path": "outline.pdf", "sha256": "a" * 64},
        "nodes": [],
    }
    project = attach_outline_tree(project, tree)
    updated = build_bom_inventory(bom, [library], previous=project)
    assert updated["outline_organization"] == project["outline_organization"]


@pytest.mark.parametrize("change", ["outline", "bom", "page", "cancel"])
def test_old_outline_worker_cannot_overwrite_new_inputs(pompano, change):
    project, tree, _, _ = pompano
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        tab._outline_job_key = tab._organization_key(
            tab._organization_arguments()
        )
        tab.running = True
        result = deepcopy(tab.project)
        if change == "outline":
            tab.outline_path.set("different-outline.pdf")
        elif change == "bom":
            tab.bom_path.set("different-bom.pdf")
        elif change == "page":
            tab.outline_page.set("2")
        else:
            tab.cancel.set()
        before = deepcopy(tab.project)
        tab.events.put(("done", "organize", result))
        tab._poll()
        assert tab.project == before
        assert not tab.running
    finally:
        root.destroy()


def test_setting_group_in_ui_preserves_other_devices_and_actual_inventory(
    pompano,
):
    project, tree, _, _ = pompano
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, tree)
        group = next(
            r
            for r in tab.tree.get_children("outline:NP7")
            if tab.tree.item(r, "text").startswith("R2-1 ")
        )
        tab.tree.selection_set(group)
        tab.outline_group_choice.set("NP8: Reviewed equipment")
        with patch(
            "bom_pdf_ui.simpledialog.askstring",
            return_value="Checked drawing for this device",
        ):
            tab._set_outline_group()
        moved = outline_groups(tab.project)
        assert any(
            d["label"] == "R2-1"
            for g in moved
            if g["tag"] == "NP8"
            for d in g["devices"]
        )
        assert any(
            d["label"] == "R1-1"
            for g in moved
            if g["tag"] == "NP7"
            for d in g["devices"]
        )
        expected = deepcopy(project)
        apply_part_exclusions(expected)
        assert tab.project["items"] == expected["items"]
    finally:
        root.destroy()
