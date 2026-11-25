"""A different project must use its own layout, identifiers, sources and results."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import tkinter as tk
from unittest.mock import Mock, patch

import pymupdf
import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_auto_compare import compare_available_bom_pdfs
from comparison.bom_comparison_summary import comparison_summary
from comparison.bom_outline import attach_outline_tree
from comparison.bom_outline import organize_from_outline, set_outline_group
from comparison.bom_pdf_inventory import build_bom_inventory, confirm_bom_pdf
from comparison.material_bom import compare_rows
from comparison.part_discovery import build_part_tree
from comparison.switch_links import resolve_switch_link
from input.bom_lookup import read_bom_rows, candidate_matches
from project_samples import DEFAULT_COLUMNS, foreign_project, write_bom
from test_bom_outline import pompano
from test_material_bom import _bom, _material

ROW = {
    "item": "1007",
    "quantity": "2",
    "description": "CONTROL SWITCH",
    "part_number": "AC-934-117",
    "location": "CS204",
    "manufacturer_info": "ORION - XYZ4500",
}


@pytest.mark.parametrize(
    "offset,scale,order,ruled,centered,rotation",
    [
        ((20, 80), 1, (0, 1, 2, 3, 4, 5), False, False, 0),
        ((155, 530), 1.2, (0, 3, 2, 5, 4, 1), True, True, 90),
        ((70, 190), 0.8, (3, 2, 0, 1, 4, 5), False, False, 0),
        ((300, 110), 1.4, (0, 1, 3, 4, 2, 5), True, False, 180),
    ],
)
def test_shifted_scaled_reordered_and_rotated_tables_read_every_field(
    tmp_path, offset, scale, order, ruled, centered, rotation
):
    path = tmp_path / "Other-Company-BOM.pdf"
    write_bom(
        path,
        [ROW],
        columns=[DEFAULT_COLUMNS[i] for i in order],
        offset=offset,
        scale=scale,
        ruled=ruled,
        centered=centered,
        rotation=rotation,
        pages=2,
        footer=True,
    )
    assert read_bom_rows(path) == [dict(ROW, page=1), dict(ROW, page=2)]


def test_separate_vendor_model_and_extra_columns_do_not_contaminate_part_fields(
    tmp_path,
):
    columns = [
        ("item", "Position", 65),
        ("quantity", "QTY", 55),
        ("description", "Part Name", 160),
        ("part_number", "Internal Part Number", 170),
        ("location", "Location", 75),
        ("manufacturer_info", "Manufacturer", 120),
        ("supplier_model", "Mfr Part No.", 110),
        ("price", "Price", 65),
    ]
    path = tmp_path / "vendor-columns.pdf"
    write_bom(
        path,
        [
            dict(
                ROW,
                manufacturer_info="ORION",
                supplier_model="XYZ4500",
                price="99.00",
            )
        ],
        columns=columns,
        ruled=True,
    )
    assert read_bom_rows(path) == [dict(ROW, page=1)]


def test_incomplete_bom_row_fails_instead_of_disappearing(tmp_path):
    path = tmp_path / "Incomplete.pdf"
    write_bom(path, [ROW, dict(ROW, item="1008", part_number="")])
    with pytest.raises(ValueError, match="item 1008.*incomplete"):
        read_bom_rows(path)


def test_unrecognized_page_cannot_produce_apparently_complete_bom(tmp_path):
    source = tmp_path / "Mixed.pdf"
    write_bom(source, [ROW])
    with pymupdf.open(source) as doc:
        doc.new_page().insert_text((50, 50), "Unrecognized continuation table")
        doc.saveIncr()
    with pytest.raises(ValueError, match="Page 2.*headings"):
        read_bom_rows(source)


@pytest.mark.parametrize("vendor", ["HITACHI", "ABB", "ORION", "OTHER COMPANY"])
def test_manufacturer_only_references_have_same_review_rule_for_every_vendor(
    vendor,
):
    result = compare_rows(
        [_material("CS204", vendor, "CONTROL SWITCH")],
        [_bom("1007", "CS204", vendor + " - XYZ4500", "CONTROL SWITCH")],
    )[0]
    assert result["status"] == "REVIEW" and result["bom"]["item"] == "1007"
    assert "no model/part identifier" in result["reason"]
    missing = compare_rows([_material("CS204", vendor, "CONTROL SWITCH")], [])[
        0
    ]
    assert missing["status"] == "REVIEW" and missing["bom"] is None


def test_non_t_equipment_identifiers_disambiguate_same_family_using_section_evidence():
    outline = {
        "path": "outline.pdf",
        "sha256": "outline",
        "page": 2,
        "plates": [
            {
                "tag": "N101",
                "text": "CIRCUIT BREAKER CB-Q700",
                "source": {"page": 2, "bbox": {}},
            },
            {
                "tag": "N102",
                "text": "CIRCUIT BREAKER CB-Q701",
                "source": {"page": 2, "bbox": {}},
            },
        ],
    }
    material = _material("L204", "ORION XYZ4500", "PILOT LIGHT")
    material["equipment_section"] = {
        "text": "CIRCUIT BREAKER CB-Q701",
        "source": {"page": 1},
    }
    report = {
        "material_list": {"path": "materials.pdf", "sha256": "materials"},
        "actual_bom": {"path": "bom.pdf", "sha256": "bom"},
        "results": compare_rows(
            [material], [_bom("1007", "L204", "ORION - XYZ4500", "PILOT LIGHT")]
        ),
    }
    tree = build_part_tree(outline, report)
    device = next(n for n in tree["nodes"] if n["kind"] == "device_part")
    assert device["parent_tag"] == "N102"
    assert not device["equipment_association"]["verified"]


def test_different_project_resolves_own_n_label_bom_location_and_pdf_dimensions(
    tmp_path,
):
    project, panel, pdfs, wrong = foreign_project(tmp_path / "ridge")
    assert len(project["items"]) == 1
    link = resolve_switch_link(project, "N1005", "S401")
    assert {r["bom"]["part_number"] for r in link["rows"]} == {"91-842-316-005"}
    assert (
        not link["model_conflict"] and link["outline_status"] == "PRINTED TAG"
    )
    result = compare_available_bom_pdfs(project, panel)
    summary = comparison_summary(result)
    assert summary["total_parts"] == summary["checked_parts"] == 1
    assert summary["checked_pdfs"] == 2 and summary["passed_pdfs"] == 2
    rows = {r["path"]: r for r in summary["rows"]}
    assert all(
        rows[str(pdf)]["status"] == "PASS"
        and rows[str(pdf)]["detail"] == "DETAIL Q"
        for pdf in pdfs
    )
    assert str(wrong) not in rows
    assert any(
        c["path"] == str(wrong) for c in result["items"][0]["candidates"]
    )
    assert not result["items"][0].get("confirmed_pdf") and not result["items"][
        0
    ].get("auto_pdf")


def test_identical_bom_file_in_another_project_does_not_inherit_reviewed_choices(
    tmp_path,
):
    project, _, pdfs, _ = foreign_project(tmp_path / "first")
    confirm_bom_pdf(
        project["items"][0], pdfs[0], "1", "Reviewed for the first project"
    )
    second = tmp_path / "another-project-bom.pdf"
    shutil.copyfile(project["bom"]["path"], second)
    next_project = build_bom_inventory(
        second, [], automatic_text=False, previous=project
    )
    assert not next_project["items"][0]["confirmed_pdf"]
    assert not next_project["items"][0]["candidates"]
    assert "outline_organization" not in next_project


def test_loading_unorganized_project_clears_previous_drawing_sources_and_filters(
    tmp_path,
):
    project, panel, _, _ = foreign_project(tmp_path / "first")
    next_bom = tmp_path / "next-bom.pdf"
    write_bom(next_bom, [dict(ROW, item="1")])
    next_project = build_bom_inventory(next_bom, [], automatic_text=False)
    saved = tmp_path / "next-project.json"
    saved.write_text(json.dumps(next_project))
    root = tk.Tk()
    root.withdraw()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(value=project["bom"]["path"]),
            panel_path=tk.StringVar(value=str(panel)),
            roots=tk.StringVar(),
            on_compare=Mock(),
            outline_path=tk.StringVar(
                value=project["outline_organization"]["tree"]["outline"]["path"]
            ),
        )
        tab.auto_compare.set(False)
        tab.project = project
        tab.search.set("N1005")
        tab.part_type.set("Mechanical")
        tab._saved_outline_tree = deepcopy(
            project["outline_organization"]["tree"]
        )
        with patch(
            "bom_pdf_ui.filedialog.askopenfilename", return_value=str(saved)
        ):
            tab._load()
        assert not tab.panel_path.get() and not tab.outline_path.get()
        assert tab.outline_page.get() == "1" and tab._saved_outline_tree is None
        assert tab.search.get() == "" and tab.part_type.get() == "All"
        assert len(tab.tree.get_children()) == 1
        assert {
            tab.project["items"][i]["bom"]["part_number"]
            for i, _ in tab.locations.values()
        } == {ROW["part_number"]}
    finally:
        root.destroy()


def test_older_tree_rebuild_preserves_reviewed_equipment_links_on_same_sources(
    pompano,
):
    project, tree, report, outline = pompano
    project = attach_outline_tree(project, tree)
    node = next(
        n
        for n in project["outline_organization"]["tree"]["nodes"]
        if n.get("display_tag") == "R2-1"
    )
    set_outline_group(
        project,
        None,
        "NP5",
        "Reviewed grouping kept across parser update",
        node_tag=node["tag"],
    )
    previous = deepcopy(project["outline_organization"]["tree"])
    previous.pop("discovery_version")
    project["outline_organization"]["tree"] = previous
    with patch(
        "comparison.bom_outline.read_nameplates", return_value=outline
    ), patch(
        "comparison.bom_outline.refine_outline_locations", return_value=outline
    ):
        result = organize_from_outline(
            project,
            tree["outline"]["path"],
            12,
            material_path=report["material_list"]["path"],
            material_report=report,
            existing_tree=previous,
        )
    restored = next(
        n
        for n in result["outline_organization"]["tree"]["nodes"]
        if n.get("display_tag") == "R2-1"
    )
    assert (
        restored["parent_tag"] == "NP5"
        and restored["equipment_association"]["verified"]
    )
    assert (
        restored["equipment_association"]["reason"]
        == "Reviewed grouping kept across parser update"
    )


@pytest.mark.parametrize(
    "reference", ["NOVA - NX45700", "NOVA NX45700", "NOVA: NX45700", "NX45700"]
)
def test_w_parts_find_whole_supplier_model_with_different_reference_formats(
    reference,
):
    row = dict(ROW, part_number="W-980123", manufacturer_info=reference)
    paths = [
        Path("NOVA NX45700 Mounting.pdf"),
        Path("NOVA NX457001 Mounting.pdf"),
        Path("W-980123 unrelated.pdf"),
    ]
    assert {r["path"] for r in candidate_matches(row, paths)} == {str(paths[0]), str(paths[2])}


def test_multiline_headings_and_descriptions_are_read_without_fixed_row_height(
    tmp_path,
):
    path = tmp_path / "wrapped.pdf"
    columns = [
        DEFAULT_COLUMNS[0],
        DEFAULT_COLUMNS[1],
        ("description", "Part Name", 210),
        ("part_number", "PART\nNUMBER", 150),
        DEFAULT_COLUMNS[4],
        DEFAULT_COLUMNS[5],
    ]
    write_bom(
        path,
        [dict(ROW, description="CONTROL SWITCH\nFOR CABINET QZ900")],
        columns=columns,
        offset=(80, 210),
    )
    assert read_bom_rows(path) == [
        dict(ROW, description="CONTROL SWITCH FOR CABINET QZ900", page=1)
    ]


def test_missing_optional_manufacturer_and_location_columns_remain_blank(
    tmp_path,
):
    path = tmp_path / "simple.pdf"
    write_bom(path, [ROW], columns=DEFAULT_COLUMNS[:4])
    assert read_bom_rows(path) == [
        dict(ROW, location="", manufacturer_info="", page=1)
    ]


def test_changing_outline_page_invalidates_group_summary_even_with_same_pdf_hash(
    tmp_path,
):
    project, panel, _, _ = foreign_project(tmp_path / "first")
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
        tab.project = project
        tab._populate()
        tab._show_comparison_summary("outline:N1005")
        tab.project["outline_organization"]["tree"]["outline"]["page"] = 2
        tab._refresh_comparison_summary()
        assert "Outline changed" in tab._summary_window.heading.get()
        assert not tab._summary_window.rows
    finally:
        root.destroy()


@pytest.mark.parametrize("item", ["A-1007", "B204", "14.2", "C"])
def test_alphanumeric_position_identifiers_are_never_silently_omitted(
    tmp_path, item
):
    path = tmp_path / "positions.pdf"
    write_bom(path, [dict(ROW, item=item), dict(ROW, item="1008")])
    assert [r["item"] for r in read_bom_rows(path)] == [item, "1008"]


def test_unrecognized_compound_heading_cannot_silently_crop_a_description(
    tmp_path,
):
    path = tmp_path / "unsupported-caption.pdf"
    columns = [
        DEFAULT_COLUMNS[0],
        DEFAULT_COLUMNS[1],
        ("description", "Description of Part", 210),
        *DEFAULT_COLUMNS[3:],
    ]
    write_bom(path, [ROW], columns=columns)
    with pytest.raises(ValueError, match="unsupported BOM heading"):
        read_bom_rows(path)
