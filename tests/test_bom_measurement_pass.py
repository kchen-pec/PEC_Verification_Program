"""Mounting PDFs compare independently and PASS only on complete numeric evidence."""

from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from unittest.mock import Mock

import pymupdf
import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_auto_compare import available_source, compare_available_bom_pdfs
from comparison.bom_measurement_checks import numeric_part
from comparison.bom_pdf_inventory import validate_inventory
from input.part import extract_part
from input.pdf_dimensions import _cutout_labels
from test_bom_auto_compare import auto_project
from test_bom_pdf_inventory import project_files
from test_dxf_regression import drawing


def make_plate(path, width="5.47", height="7.36", label=True):
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 30), "DIMENSIONS ARE IN INCHES")
        page.insert_text((100, 120), width)
        page.insert_text((250, 220), height)
        if label:
            page.insert_text((93, 133), "CUTOUT")
            page.insert_text((243, 233), "CUTOUT")
        page.insert_text(
            (400, 100), "5.75"
        )  # Overall size cannot satisfy a cutout.
        page.insert_text((400, 120), "7.63")
        doc.save(path)


@pytest.fixture
def plates(auto_project, tmp_path):
    project, panel = auto_project
    drawing(panel, ["7.36 CUTOUT", "5.47 CUTOUT"])
    paths = [
        tmp_path / f"73-154-908-0{i} SEL-2411 PLATE (Pompano).pdf"
        for i in (1, 2)
    ]
    for path in paths:
        make_plate(path)
    item = project["items"][0]
    item["candidates"] = [
        {"path": str(p), "score": 40, "reason": "Model family; check variant"}
        for p in paths
    ]
    project["items"][1].update(required=False, scope_note="Other component")
    return project, panel, paths


def test_two_family_plate_pdfs_automatically_pass_same_complete_cutout(plates):
    project, panel, paths = plates
    original = deepcopy(project)
    assert available_source(project["items"][0]) == (None, "CHECK MODEL")
    result = compare_available_bom_pdfs(project, panel)
    assert project == original
    item = result["items"][0]
    assert item["measurement_comparison"]["status"] == "PASS"
    assert [c["status"] for c in item["candidate_comparisons"]] == [
        "PASS",
        "PASS",
    ]
    assert [
        c["source_pdf"]["path"] for c in item["candidate_comparisons"]
    ] == list(map(str, paths))
    assert all(
        c["matched_details"] == ["DETAIL A"] and c["quality_status"] == "REVIEW"
        for c in item["candidate_comparisons"]
    )
    assert not item.get("auto_pdf") and not item["confirmed_pdf"]
    assert result["automatic_comparison"]["compared"] == 1
    assert result["automatic_comparison"]["pdfs_compared"] == 2
    validate_inventory(json.loads(json.dumps(result)))
    # Numeric PASS does not edit the underlying extraction's verification flags.
    part = extract_part(paths[0], "fixture", ocr_mode="never")
    cutouts = [
        v for v in part["unresolved_dimensions"] if v.get("feature") == "cutout"
    ]
    assert {v["value"] for v in cutouts} == {5.47, 7.36}
    assert all(
        not v["verified"] and v["feature_evidence"]["text"] == "CUTOUT"
        for v in cutouts
    )


def test_changed_axis_does_not_pass_and_other_pdf_still_passes(plates):
    project, panel, paths = plates
    make_plate(paths[1], height="7.40")
    item = compare_available_bom_pdfs(project, panel)["items"][0]
    first, second = item["candidate_comparisons"]
    assert first["status"] == "PASS" and second["status"] != "PASS"
    assert not second["matched_details"]
    assert second["comparison"]["results"]["DETAIL A"]["missing_from_part"][
        "measurements"
    ]


def test_overall_sizes_without_cutout_evidence_cannot_pass(plates):
    project, panel, paths = plates
    for path in paths:
        make_plate(path, label=False)
    assert (
        compare_available_bom_pdfs(project, panel)["items"][0][
            "measurement_comparison"
        ]["status"]
        != "PASS"
    )


def test_one_corrupt_candidate_does_not_hide_the_matching_drawing(plates):
    project, panel, paths = plates
    paths[0].write_bytes(b"corrupt")
    item = compare_available_bom_pdfs(project, panel)["items"][0]
    assert [c["status"] for c in item["candidate_comparisons"]] == [
        "ERROR / REVIEW",
        "PASS",
    ]
    assert item["measurement_comparison"]["status"] == "PASS"


@pytest.mark.parametrize(
    "change",
    [
        {"source": {"extraction": "ocr"}},
        {"unit": None},
        {"bare_integer": True},
        {"parse_incomplete": True},
        {"conflicting_text": ["7.38"]},
        {"requires_source_confirmation": True},
        {"feature_evidence": {"extraction": "ocr"}},
    ],
)
def test_uncertain_or_edited_values_are_never_promoted_to_numeric_pass(change):
    value = {
        "category": "linear",
        "value": 7.36,
        "feature": "cutout",
        "unit": "inch",
        "source": {"extraction": "native_text"},
        **change,
    }
    result, accepted = numeric_part({"unresolved_dimensions": [value]})
    assert not accepted
    assert not result["measurements"] and result["unresolved_dimensions"] == [
        value
    ]


@pytest.mark.parametrize("angle", [(1, 0), (0, -1)])
def test_cutout_label_association_uses_text_direction_not_fixed_page_region(
    angle,
):
    dx, dy = angle
    # A number 12 points above the label in its local reading direction.
    cx, cy = 200 + 12 * dy, 200 - 12 * dx
    label_box = [180, 195, 220, 205] if dx else [195, 180, 205, 220]
    items = [
        {"text": "CUTOUT", "bbox": label_box, "direction": angle},
        {
            "text": "5.47",
            "bbox": [cx - 4, cy - 4, cx + 4, cy + 4],
            "direction": angle,
        },
    ]
    assert _cutout_labels(items, "inch", None) == {1: items[0]}


def test_ambiguous_cutout_label_and_distant_number_stay_unassigned():
    label = {"text": "CUTOUT", "bbox": [80, 100, 120, 110]}
    first = {"text": "5.47", "bbox": [85, 86, 98, 96]}
    second = {"text": "7.36", "bbox": [101, 86, 114, 96]}
    assert _cutout_labels([label, first, second], "inch", None) == {}
    assert (
        _cutout_labels(
            [label, {**first, "bbox": [85, 20, 98, 30]}], "inch", None
        )
        == {}
    )


def test_pdf_rows_display_each_pass_and_selected_pdf_evidence(plates):
    project, panel, paths = plates
    result = compare_available_bom_pdfs(project, panel)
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
        tab.auto_compare.set(False)
        tab.show_more_pdfs.set(False)
        tab.project = result
        tab._populate()
        part_row = tab.tree.get_children()[0]
        assert tab.tree.set(part_row, "status") == "Choose drawing"
        children = tab.tree.get_children(f"{part_row}:choices")
        assert len(children) == 2
        assert all(
            tab.tree.set(row, "status") == "Measurements match"
            for row in children
        )
        assert all(
            tab.tree.set(row, "comparison") == "DETAIL A" for row in children
        )
        tab.tree.selection_set(children[1])
        tab._selected(None)
        evidence = tab.details.get("1.0", "end")
        assert (
            str(paths[1]) in evidence
            and "5.47 inch" in evidence
            and "7.36 inch" in evidence
        )
        assert "DXF DETAIL A: PASS" in evidence
    finally:
        root.destroy()


def test_ocr_value_confirmed_by_its_stacked_mm_twin():
    # Annunciator cutout: "5.47" printed over "(139.0)", page has no native text.
    def ocr(text, value, unit, box, **extra):
        return dict(category="linear", display_value=text, value=value, unit=unit,
                    source=dict(page=1, bbox=box, extraction="ocr_0"), **extra)

    inch = ocr("5.47", 5.47, "inch", [398, 132, 415, 141])
    mm = ocr("(139.0)", 139.0, "mm", [394, 141, 419, 151])
    result, numeric = numeric_part({"unresolved_dimensions": [inch, mm]}, all_dimensions=True)
    assert numeric and [m["value"] for m in result["measurements"]] == [5.47, 139.0]
    assert all(m["unit_twin_confirmed"] for m in result["measurements"])

    for twin in (dict(mm, value=141.0),                                  # disagrees
                 dict(mm, source=dict(mm["source"], bbox=[394, 300, 419, 310])),  # not beside it
                 dict(mm, source=dict(mm["source"], page=2))):           # other page
        result, numeric = numeric_part({"unresolved_dimensions": [inch, twin]}, all_dimensions=True)
        assert not numeric and len(result["unresolved_dimensions"]) == 2
    result, _ = numeric_part({"unresolved_dimensions": [dict(inch, conflicting_text=["547"]), mm]},
                             all_dimensions=True)
    assert not result["measurements"]  # an unsure reading confirms nothing


def test_unitless_diameter_takes_mm_from_inch_twin_on_the_same_row():
    # ABB catalogue p. 118: 'Ø 22.3' (no unit) beside '0.88"' on one row.
    def native(text, value, unit, category, box):
        return dict(category=category, display_value=text, value=value, unit=unit,
                    source=dict(page=118, bbox=box, extraction="native_text"))

    mm = native("Ø  22.3", 22.3, None, "diameter", [361, 393, 380, 400])
    inch = native('0.88"', 0.88, "inch", "linear", [407, 393, 422, 400])
    result, _ = numeric_part({"unresolved_dimensions": [mm, inch]}, all_dimensions=True)
    assert [(m["unit"], m["category"]) for m in result["measurements"]] == [
        ("mm", "diameter"), ("inch", "diameter")]
    far = dict(inch, source=dict(inch["source"], bbox=[520, 393, 535, 400]))
    result, _ = numeric_part({"unresolved_dimensions": [mm, far]}, all_dimensions=True)
    assert result["unresolved_dimensions"][0]["unit"] is None  # too far apart to pair
    assert result["measurements"][0]["category"] == "linear"
    coarse = dict(mm, display_value="Ø 22", value=22.0)  # whole number proves nothing
    result, _ = numeric_part({"unresolved_dimensions": [coarse, inch]}, all_dimensions=True)
    assert result["unresolved_dimensions"][0]["unit"] is None


def test_inferred_unit_never_seeds_another_inference():
    # '0.88"' prints its unit; 'Ø 22.3' borrows mm from it. The unitless 0.878
    # under 22.3 must not then borrow inch from that borrowed unit.
    def native(text, value, unit, category, box):
        return dict(category=category, display_value=text, value=value, unit=unit,
                    source=dict(page=118, bbox=box, extraction="native_text"))

    inch = native('0.88"', 0.88, "inch", "linear", [407, 393, 422, 400])
    mm = native("Ø  22.3", 22.3, None, "diameter", [361, 393, 380, 400])
    loose = native("0.878", 0.878, None, "linear", [361, 401, 380, 408])
    result, _ = numeric_part({"unresolved_dimensions": [inch, mm, loose]}, all_dimensions=True)
    assert [m["display_value"] for m in result["measurements"]] == ['0.88"', "Ø  22.3"]
    assert result["unresolved_dimensions"][0]["unit"] is None


def test_dual_dimensions_without_unit_words():
    # Trumeter 4916 p. 3: "1.46" over "(37.1)"; "Ø 0.138 ( 3.5 )" inline. No units printed.
    def native(text, value, box, **extra):
        return dict(category="linear", display_value=text, value=value, unit=None,
                    source=dict(page=3, bbox=box, extraction="native_text"), **extra)

    inch = native("1.46", 1.46, [384, 469.8, 391.9, 475.2])
    mm = native("(37.1)", 37.1, [382.8, 474.8, 393.2, 480.2], parenthesized=True)
    result, _ = numeric_part({"unresolved_dimensions": [inch, mm]}, all_dimensions=True)
    assert result["measurements"][0]["unit"] == "inch"
    hole = native("Ø 0.138 ( 3.5 )", 0.138, [472, 383, 498, 389],
                  alternate=dict(value=3.5, unit=None))
    result, _ = numeric_part({"unresolved_dimensions": [hole]}, all_dimensions=True)
    assert result["measurements"][0]["unit"] == "inch"
    typo = dict(hole, display_value="0.068 ( 25.4 )", value=0.068,
                alternate=dict(value=25.4, unit=None))  # a misprint stays unresolved
    result, _ = numeric_part({"unresolved_dimensions": [typo]}, all_dimensions=True)
    assert not result["measurements"]
    plain = dict(mm, parenthesized=False, display_value="37.1")  # no dual-dimension form
    result, _ = numeric_part({"unresolved_dimensions": [inch, plain]}, all_dimensions=True)
    assert not result["measurements"]
