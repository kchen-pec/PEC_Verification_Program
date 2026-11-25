"""Narrow drawings by identity/context, retaining distinct content and alternatives."""

from copy import deepcopy
import threading
from pathlib import Path
import tkinter as tk
from unittest.mock import Mock

import pytest

from comparison.pdf_shortlist import resolve_pdf_shortlist, resolve_project_shortlists, project_context, shortlisted_candidates
from comparison.pdf_choices import visible_pdf_choices, supporting_document
from comparison.bom_auto_compare import compare_available_bom_pdfs, select_auto_pdf
from comparison.bom_comparison_summary import comparison_summary
from comparison.bom_pdf_inventory import validate_inventory
from input.pdf_dimensions import PdfExtractionCancelled
from test_bom_pdf_inventory import make_pdf, project_files
from test_bom_auto_compare import auto_project, make_tab


def candidate(path, score=100, **extra):
    return {
        "path": str(path),
        "score": score,
        "reason": "Part/model evidence",
        **extra,
    }


def test_copies_group_by_bytes_and_page_selection_without_mutating_candidates(
    tmp_path,
):
    first = tmp_path / "A" / "XYZ mounting Rev A.pdf"
    first.parent.mkdir()
    make_pdf(first, ["XYZ .875 DIA."])
    paths = [first]
    for index in range(12):
        copy = tmp_path / f"copy-{index}.pdf"
        copy.write_bytes(first.read_bytes())
        paths.append(copy)
    candidates = [candidate(p) for p in paths]
    original = deepcopy(candidates)
    profile = resolve_pdf_shortlist(
        candidates, {"part_number": "XYZ", "manufacturer_info": ""}
    )
    assert len(profile["paths"]) == 1
    assert sum(map(len, profile["copies"].values())) == 12
    assert len(visible_pdf_choices(candidates, shortlist=profile)) == 1
    assert (
        len(visible_pdf_choices(candidates, shortlist=profile, show_more=True))
        == 1
    )
    assert candidates == original


def test_same_filename_different_contents_and_revision_stay_distinct(tmp_path):
    paths = []
    for index in range(3):
        path = tmp_path / str(index) / "XYZ mounting.pdf"
        path.parent.mkdir()
        make_pdf(path, [f"XYZ .{index} DIA."])
        paths.append(path)
    candidates = [candidate(p) for p in paths]
    profile = resolve_pdf_shortlist(
        candidates, {"part_number": "XYZ", "manufacturer_info": ""}
    )
    assert len(profile["paths"]) == 2 and not any(profile["copies"].values())
    assert len(candidates) == 3
    assert len(visible_pdf_choices(candidates, shortlist=profile)) == 2
    assert len(visible_pdf_choices(candidates, show_more=True)) == 3


def test_current_drawing_project_promotes_relevant_family_plates(tmp_path):
    paths = [
        tmp_path / name
        for name in (
            "SEL 2411 Cover Plate.pdf",
            "SEL 2411 Plate (Harbor).pdf",
            "SEL 2411 Drilling (Harbor).pdf",
            "SEL 2411 Processor.pdf",
        )
    ]
    for index, path in enumerate(paths):
        make_pdf(path, [f"drawing {index}"])
    candidates = [candidate(p, 40, lookup_kind="model_family") for p in paths]
    project = {
        "bom": {"path": "Actual BOM.pdf"},
        "outline_input": {"path": "Harbor Material List REV A.pdf"},
    }
    context = project_context(project)
    assert context == ["HARBOR"]
    profile = resolve_pdf_shortlist(
        candidates,
        {"part_number": "X-001-070", "manufacturer_info": "SEL - 2411A1A3"},
        context,
    )
    assert set(profile["paths"]) == {str(paths[1]), str(paths[2])}


@pytest.mark.parametrize(
    "name",
    [
        "7165 BOM.pdf",
        "Bill of Material.pdf",
        "Frame Agreement Summarized Inventory List.pdf",
        "LCC Comments.pdf",
        "Full Material Release.pdf",
        "SEL 2411 Ordering Form.pdf",
        "All.PDF",
    ],
)
def test_project_references_are_not_part_mounting_candidates(name):
    assert supporting_document(name)


def test_internal_modules_do_not_shortlist_hmi_system_views(tmp_path):
    wrong = tmp_path / "MSM Touch Screen HMI Front View.pdf"
    good = tmp_path / "ABC Analog Input Module dimensions.pdf"
    for path in (wrong, good):
        make_pdf(path, ["model ABC"])
    candidates = [
        candidate(wrong, 80, evidence="native PDF text"),
        candidate(good, 80, evidence="native PDF text"),
    ]
    profile = resolve_pdf_shortlist(
        candidates,
        {
            "part_number": "AIM",
            "description": "ANALOG INPUT MODULE",
            "manufacturer_info": "Vendor - ABC",
        },
    )
    assert profile["paths"] == [str(good)]


def test_w_identifier_is_not_used_as_manufacturer_identity(tmp_path):
    wrong = tmp_path / "W-123-456 mounting.pdf"
    good = tmp_path / "Maker ABC123 mounting.pdf"
    for path in (wrong, good):
        make_pdf(path, ["drawing"])
    profile = resolve_pdf_shortlist(
        [candidate(wrong), candidate(good)],
        {"part_number": "W-123-456", "manufacturer_info": "Maker - ABC123"},
    )
    assert profile["paths"][0] == str(good)


def test_unknown_manufacturer_model_does_not_break_module_shortlisting(
    tmp_path,
):
    path = tmp_path / "Analog Input Module Mounting.pdf"
    make_pdf(path, ["drawing"])
    assert resolve_pdf_shortlist(
        [candidate(path)],
        {
            "part_number": "AIM",
            "description": "ANALOG INPUT MODULE",
            "manufacturer_info": "Vendor - ?",
        },
    )["paths"] == [str(path)]


def test_module_number_in_whole_cabinet_bom_does_not_identify_a_module_drawing(
    tmp_path,
):
    cabinet = tmp_path / "230kV LCC.pdf"
    exact = tmp_path / "ABB 1HDZ290005P0002.pdf"
    for path in (cabinet, exact):
        make_pdf(path, ["1HDZ290005P0002 ANALOG INPUT MODULE"])
    bom = {
        "part_number": "AIM",
        "description": "ANALOG INPUT MODULE",
        "manufacturer_info": "ABB - 1HDZ290005P0002",
    }
    wrong = candidate(cabinet, 80, evidence="native PDF text")
    assert resolve_pdf_shortlist([wrong], bom)["paths"] == []
    assert resolve_pdf_shortlist([wrong, candidate(exact, 85)], bom)[
        "paths"
    ] == [str(exact)]


def test_manual_choice_wins_even_if_supporting_and_more_than_two_variants_exist(
    auto_project, tmp_path
):
    project, panel = auto_project
    item = project["items"][0]
    paths = [tmp_path / f"CL-100R mounting Rev {n}.pdf" for n in range(4)]
    manual = tmp_path / "CL-100R manual.pdf"
    for path in [*paths, manual]:
        make_pdf(path, ["ALL DIMENSIONS IN INCHES\n.875 DIA."])
    item["candidates"] = [candidate(p) for p in [*paths, manual]]
    select_auto_pdf(item, manual, "1")
    result = compare_available_bom_pdfs(project, panel)
    assert len(result["items"][0]["pdf_shortlist"]["paths"]) <= 2
    assert len(result["items"][0]["candidate_comparisons"]) == 1
    assert result["items"][0]["measurement_comparison"]["source_pdf"][
        "path"
    ] == str(manual)


def test_only_two_drawings_compare_and_all_bom_rows_remain(
    auto_project, tmp_path
):
    project, panel = auto_project
    item = project["items"][0]
    paths = [tmp_path / f"CL-100R mounting Rev {n}.pdf" for n in range(8)]
    for n, path in enumerate(paths):
        make_pdf(path, [f"Revision {n}\nALL DIMENSIONS IN INCHES\n.875 DIA."])
    item["candidates"] = [candidate(p) for p in paths]
    result = compare_available_bom_pdfs(project, panel)
    assert len(result["items"]) == len(project["items"])
    assert result["items"][0]["candidates"] == item["candidates"]
    assert len(result["items"][0]["candidate_comparisons"]) == 2
    assert (
        not result["items"][0].get("auto_pdf")
        and not result["items"][0]["confirmed_pdf"]
    )


def test_stale_shortlist_is_ignored_when_candidates_change(auto_project):
    project, _ = auto_project
    item = project["items"][0]
    item["candidates"] = [candidate("replacement.pdf")]
    assert shortlisted_candidates(item) == item["candidates"]
    assert [
        c["path"]
        for _, c in visible_pdf_choices(
            item["candidates"], shortlist=item["pdf_shortlist"]
        )
    ] == ["replacement.pdf"]
    validate_inventory(project)


def test_shortlist_cancellation_does_not_become_missing_pdf(tmp_path):
    event = threading.Event()
    event.set()
    with pytest.raises(PdfExtractionCancelled):
        resolve_pdf_shortlist(
            [candidate(tmp_path / "part.pdf")], {}, cancel=event
        )


def test_weak_named_part_lead_remains_openable_in_checks_without_auto_approval(
    auto_project, tmp_path
):
    project, _ = auto_project
    path = tmp_path / "Trumeter P2-4916 Counter.pdf"
    make_pdf(path, ["drawing"])
    item = project["items"][0]
    item["candidates"] = [candidate(path, 70)]
    resolve_project_shortlists(project)
    rows = [
        r for r in comparison_summary(project)["rows"] if r["item_index"] == 0
    ]
    assert len(rows) == 1 and rows[0]["path"] == str(path)
    assert rows[0]["result"] == "Choose drawing" and not rows[0]["checked"]


def test_limited_pdf_search_does_not_expand_all_copies(auto_project, tmp_path):
    project, panel = auto_project
    item = project["items"][0]
    path = tmp_path / "CL-100R mounting.pdf"
    make_pdf(path, ["ALL DIMENSIONS IN INCHES\n.875 DIA."])
    copies = [tmp_path / f"CL-100R copy{n}.pdf" for n in range(20)]
    for p in copies:
        p.write_bytes(path.read_bytes())
    item["candidates"] = [candidate(p) for p in [path, *copies]]
    resolve_project_shortlists(project)
    root = tk.Tk()
    root.withdraw()
    try:
        tab = make_tab(root, project, panel)
        tab._queue_auto_compare = Mock()
        tab._queue_organize = Mock()
        tab.search.set("CL-100R")
        tab._populate()
        pdf_rows = [
            row
            for row, location in tab.locations.items()
            if location[1] is not None and location[0] == 0
        ]
        assert len(pdf_rows) == 1
        assert "20 byte-identical copies" in tab.tree.set(pdf_rows[0], "reason")
        check = {
            "status": "PASS",
            "source_pdf": {"path": str(path)},
            "matched_details": ["DETAIL A"],
        }
        tab.project["items"][0]["candidate_comparisons"] = [check]
        tab.project["items"][0]["measurement_comparison"] = check
        tab._refresh_live_checks({0})
        assert "20 byte-identical copies" in tab.tree.set(pdf_rows[0], "reason")
        tab.show_more_pdfs.set(True)
        tab._populate()
        assert (
            len(
                [
                    p
                    for p in tab.locations.values()
                    if p[0] == 0 and p[1] is not None
                ]
            )
            == 1
        )
    finally:
        root.destroy()
