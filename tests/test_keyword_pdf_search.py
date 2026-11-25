"""Filename/folder discovery yields visible leads without approving a model."""

from pathlib import Path
import json
import threading
import tkinter as tk
from unittest.mock import Mock

import pymupdf
import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_auto_compare import available_source
from comparison.bom_pdf_inventory import build_bom_inventory, validate_inventory
from comparison.pdf_choices import pdf_choice_label, recommended_pdf, visible_pdf_choices
from input.bom_lookup import candidate_matches, index_pdfs
from pdf_open_ui import model_pdf_path
from test_bom_pdf_inventory import make_bom_headers

HMI = {
    "part_number": "HMI",
    "description": "MULTI FUNCTION DISPLAY UNIT",
    "manufacturer_info": "",
}


def test_hmi_is_a_whole_keyword_not_an_ohmite_or_project_substring():
    paths = [
        Path(name)
        for name in (
            "ABB MSM HMI Power Panel 4.3 inch Screen Mounting Information.pdf",
            "Ohmite D100 resistor.pdf",
            "KLEINSCHMIDT project.pdf",
            "HMI2 different device.pdf",
            "hmi_mounting.pdf",
            "HMI Instruction Manual.pdf",
        )
    ]
    matches = candidate_matches(HMI, paths, limit=None)
    assert {m["path"] for m in matches} == {str(paths[i]) for i in (0, 4, 5)}
    assert all(
        m["lookup_kind"] == "keyword" and m["matched_terms"] == ["HMI"]
        for m in matches
    )
    assert all(not recommended_pdf(m) for m in matches)
    assert {m["path"] for _, m in visible_pdf_choices(matches)} == {
        str(paths[0]),
        str(paths[4]),
    }
    assert all(
        pdf_choice_label(m) == "Mounting drawing; check model"
        for _, m in visible_pdf_choices(matches)
    )


@pytest.mark.parametrize(
    "description,filename",
    [
        ("HUMAN-MACHINE INTERFACE", "HMI panel mounting.pdf"),
        ("OPERATOR INTERFACE", "human machine interface.pdf"),
        ("PROGRAMMABLE LOGIC CONTROLLER", "PLC Mounting.pdf"),
        ("POWER SUPPLY", "Power-Supply dimensions.pdf"),
        ("PILOT LIGHT", "indicator light mounting.pdf"),
    ],
)
def test_specific_description_terms_find_reviewable_drawings(
    description, filename
):
    matches = candidate_matches(
        {"part_number": "W-100-200", "description": description},
        [Path(filename)],
    )
    assert len(matches) == 1
    assert matches[0]["lookup_kind"] == "keyword"
    assert not recommended_pdf(matches[0])


@pytest.mark.parametrize(
    "description,filename",
    [
        ("GROUND SWITCH", "Ground fault outlet.pdf"),
        ("CAPACITOR BANK", "Capacitor 4.7 uF.pdf"),
        ("CIRCUIT BREAKER T018P8", "8-MSM miniature circuit breaker.pdf"),
    ],
)
def test_shared_equipment_words_do_not_create_unrelated_suggestions(
    description, filename
):
    assert (
        candidate_matches(
            {"part_number": "X-001-078", "description": description},
            [Path(filename)],
        )
        == []
    )


def test_internal_identifier_search_checks_filename_and_numbered_subfolders():
    row = {"part_number": "73-253-913-001"}
    paths = [
        Path("library/73_253_913_001 mounting.pdf"),
        Path("library/73-253-913-001/rev G/drawing.pdf"),
        Path("library/73-253-913-0019/drawing.pdf"),
        Path("library/173-253-913-001.pdf"),
    ]
    matches = candidate_matches(row, paths)
    assert [m["path"] for m in matches] == [str(paths[0]), str(paths[1])]
    assert recommended_pdf(matches[0])
    assert matches[1]["lookup_kind"] == "folder"
    assert not recommended_pdf(matches[1])


def test_short_internal_codes_and_w_numbers_match_whole_identifier():
    paths = [
        Path("A123.pdf"),
        Path("A1234.pdf"),
        Path("ABW-12345/drawing.pdf"),
        Path("ABW-12345.pdf"),
    ]
    assert [
        m["path"] for m in candidate_matches({"part_number": "A123"}, paths)
    ] == [str(paths[0])]
    assert [m['path'] for m in candidate_matches({"part_number": "ABW-12345"}, paths)] == [str(paths[3]), str(paths[2])]


def test_hmi_code_also_searches_its_full_device_name():
    matches = candidate_matches(
        HMI, [Path("Human Machine Interface Mounting.pdf")]
    )
    assert len(matches) == 1
    assert matches[0]["matched_terms"] == ["HUMAN MACHINE INTERFACE"]
    assert not recommended_pdf(matches[0])


@pytest.mark.parametrize("description", ["FUSE HOLDER", "TRIP RELAY"])
def test_excluded_parts_never_generate_keyword_or_internal_suggestions(
    description,
):
    assert (
        candidate_matches(
            {**HMI, "description": description}, [Path("HMI.pdf")]
        )
        == []
    )


def test_complete_candidates_are_retained_but_only_three_leads_show_by_default():
    matches = candidate_matches(
        HMI, [Path(f"HMI mounting {i}.pdf") for i in range(20)], limit=None
    )
    assert len(matches) == 20
    assert [i for i, _ in visible_pdf_choices(matches)] == [0, 1, 2]
    assert len(visible_pdf_choices(matches, show_more=True)) == 20
    assert 17 in [
        i for i, _ in visible_pdf_choices(matches, pinned=[matches[17]["path"]])
    ]
    assert 17 in [
        i
        for i, _ in visible_pdf_choices(
            matches, query=Path(matches[17]["path"]).name
        )
    ]


def test_exact_model_suppresses_weaker_leads_and_keywords_never_auto_compare_or_open():
    row = {**HMI, "manufacturer_info": "ABB - PP43A1"}
    matches = candidate_matches(
        row, [Path("ABB PP43A1 drawing.pdf"), Path("HMI panel.pdf")]
    )
    assert len(matches) == 2
    assert len(visible_pdf_choices(matches)) == 1
    item = {"required": True, "bom": HMI, "candidates": matches[1:]}
    assert available_source(item) == (None, "CHECK MODEL")
    assert model_pdf_path(item["candidates"]) is None


def test_recursive_coverage_counts_all_roots_and_overlaps_without_duplicate_pdfs(
    tmp_path,
):
    first, second, missing = (
        tmp_path / "first",
        tmp_path / "second",
        tmp_path / "missing",
    )
    nested = first / "a" / "b"
    nested.mkdir(parents=True)
    second.mkdir()
    files = [nested / "HMI.pdf", second / "A123.PDF"]
    for file in files:
        file.touch()
    reports = []
    paths, errors = index_pdfs(
        [first, missing, second, nested], root_reports=reports
    )
    assert set(paths) == set(files)
    assert len(errors) == 1
    assert [r["status"] for r in reports] == [
        "searched",
        "unavailable",
        "searched",
        "searched",
    ]
    assert [r["pdfs_seen"] for r in reports] == [1, 0, 1, 0]
    assert reports[3]["covered_by"] == str(first)
    assert [r["new_pdfs"] for r in reports] == [1, 0, 1, 0]


def test_coverage_marks_permission_failures_partial_and_continues(
    tmp_path, monkeypatch
):
    def walk(root, onerror):
        onerror(PermissionError("Denied subfolder"))
        yield str(root), [], ["HMI.pdf"]

    monkeypatch.setattr("input.bom_lookup.os.walk", walk)
    reports = []
    paths, errors = index_pdfs([tmp_path], root_reports=reports)
    assert len(paths) == 1 and errors == ["Denied subfolder"]
    assert reports[0]["status"] == "partial"


def test_cancelled_walk_does_not_report_complete_search(tmp_path, monkeypatch):
    cancel = threading.Event()

    def walk(root, onerror):
        yield str(root), [], ["HMI.pdf"]
        cancel.set()
        yield str(root), [], ["HMI later.pdf"]

    monkeypatch.setattr("input.bom_lookup.os.walk", walk)
    reports = []
    paths, _ = index_pdfs(
        [tmp_path, tmp_path / "later"], cancel=cancel, root_reports=reports
    )
    assert len(paths) == 1
    assert len(reports) == 1 and reports[0]["status"] == "cancelled"


def test_parsed_hmi_bom_nested_search_save_reload_and_ui_show_the_lead(
    tmp_path,
):
    bom = tmp_path / "actual-bom.pdf"
    with pymupdf.open() as document:
        page = document.new_page(width=800, height=600)
        make_bom_headers(page)
        for x, y, value in (
            (310, 70, "ENGINEERING BILL OF MATERIAL"),
            (55, 172, "93"),
            (108, 172, "1"),
            (156, 172, "MULTI FUNCTION DISPLAY UNIT"),
            (360, 172, "HMI"),
            (459, 172, "HMI"),
        ):
            page.insert_text((x, y), value)
        document.save(bom)
    folder = tmp_path / "server" / "nested"
    folder.mkdir(parents=True)
    pdf = folder / "ABB MSM HMI Power Panel Mounting Information.pdf"
    pdf.touch()
    project = build_bom_inventory(bom, [tmp_path / "server"])
    assert project["indexed_pdfs"] == 1
    assert project["items"][0]["candidates"][0]["path"] == str(pdf)
    saved = tmp_path / "saved.json"
    saved.write_text(json.dumps(project))
    restored = json.loads(saved.read_text())
    validate_inventory(restored)
    assert restored["search_coverage"] == project["search_coverage"]
    root = tk.Tk()
    root.withdraw()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(),
            panel_path=tk.StringVar(),
            roots=tk.StringVar(),
            on_compare=Mock(),
        )
        tab.auto_compare.set(False)
        tab.project = project
        tab._populate()
        part_row = tab.tree.get_children("")[0]
        pdf_rows = tab.tree.get_children(part_row)
        assert len(pdf_rows) == 1
        assert tab.tree.item(pdf_rows[0], "text").startswith("Choose drawing")
        pdf_rows = tab.tree.get_children(pdf_rows[0])
        assert tab.tree.item(pdf_rows[0], "text") == pdf.name
        assert (
            "Searched 1 folders" in tab.status.get()
            and "1 PDFs" in tab.status.get()
        )
        tab._search_issues()
        assert str(folder.parent) in tab.details.get("1.0", "end")
        assert "1 PDFs (searched)" in tab.details.get("1.0", "end")
    finally:
        root.destroy()
