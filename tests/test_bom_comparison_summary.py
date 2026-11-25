"""Groups expose every actual PDF result without requiring individual clicks."""

from copy import deepcopy
from types import SimpleNamespace
import tkinter as tk
from unittest.mock import patch

import pytest

from comparison.bom_comparison_summary import comparison_summary, checked_count
from comparison.bom_auto_compare import compare_available_bom_pdfs
from comparison.bom_measurement_checks import summarize_checks
from test_bom_outline import pompano, make_tab
from test_bom_measurement_pass import plates, make_plate
from test_bom_auto_compare import auto_project
from test_bom_pdf_inventory import project_files


def check(path, status="PASS", details=None):
    return {
        "source_pdf": {"path": str(path)},
        "status": status,
        "matched_details": details or [],
        "comparison": {},
        "quality_status": "REVIEW",
    }


def add_checks(item, paths, statuses):
    item["candidates"] = [
        {"path": str(p), "score": 100, "reason": "Full model match"}
        for p in paths
    ]
    item["candidate_comparisons"] = [
        check(p, status, ["DETAIL A"] if status == "PASS" else [])
        for p, status in zip(paths, statuses)
    ]
    item["measurement_comparison"] = summarize_checks(
        item["candidate_comparisons"], "CHOOSE PDF"
    )


@pytest.fixture
def window():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def grouped(window, pompano, tmp_path):
    project, tree, _, _ = pompano
    tab = make_tab(window, project, tree)
    indexes = sorted(tab.group_locations["outline:NP7"]["indexes"])
    paths = [tmp_path / f"Checked {n}.pdf" for n in range(3)]
    add_checks(tab.project["items"][indexes[0]], paths[:2], ["PASS", "FAIL"])
    add_checks(tab.project["items"][indexes[1]], paths[2:], ["NEEDS OCR"])
    tab.project["items"][indexes[2]]["candidate_comparisons"] = [
        {
            "path": str(tmp_path / "Broken.pdf"),
            "status": "ERROR / REVIEW",
            "error": "Unreadable PDF",
        }
    ]
    tab._populate()
    return tab, indexes, paths


def test_count_includes_multi_pdf_checks_with_individual_results(grouped):
    tab, indexes, paths = grouped
    before = deepcopy(tab.project)
    summary = comparison_summary(tab.project, indexes + indexes)
    assert summary["total_parts"] == 12
    assert summary["checked_parts"] == 3 and summary["checked_pdfs"] == 4
    assert (
        summary["passed_pdfs"]
        == summary["scan_pdfs"]
        == summary["error_pdfs"]
        == 1
    )
    actual = {r["path"]: r for r in summary["rows"] if r["checked"]}
    assert actual[str(paths[0])]["status"] == "PASS"
    assert actual[str(paths[0])]["detail"] == "DETAIL A"
    assert (
        actual[str(paths[1])]["status"] == "FAIL"
        and actual[str(paths[1])]["detail"] == ""
    )
    assert actual[str(paths[2])]["result"] == "Dimensions need review"
    assert "scanned" in actual[str(paths[2])]["reason"]
    assert tab.tree.set("outline:NP7", "comparison") == checked_count(summary)
    assert tab.project == before


def test_counter_click_opens_group_results_even_with_another_row_selected(
    grouped,
):
    tab, _, _ = grouped
    tab.tree.selection_set("outline:NP2")
    with patch.object(
        tab.tree, "identify_region", return_value="cell"
    ), patch.object(
        tab.tree, "identify_row", return_value="outline:NP7"
    ), patch.object(
        tab.tree, "identify_column", return_value="#2"
    ):
        assert tab._comparison_click(SimpleNamespace(x=1, y=1)) == "break"
    window = tab._summary_window
    assert "NP7" in window.heading.get()
    assert "3/12 parts checked" in window.heading.get()
    assert "4 PDFs checked" in window.counts.get()
    assert len(window.tree.get_children()) == 4
    assert {
        window.tree.set(r, "result") for r in window.tree.get_children()
    } == {
        "Measurements match",
        "Measurement mismatch",
        "Dimensions need review",
    }
    assert (
        window.tree.set(window.tree.get_children()[0], "detail") == "DETAIL A"
    )


@pytest.mark.parametrize(
    "region,row,column",
    [
        ("heading", "outline:NP7", "#2"),
        ("cell", "", "#2"),
        ("tree", "outline:NP7", "#0"),
        ("cell", "outline:NP7", "#1"),
    ],
)
def test_other_tree_clicks_preserve_group_expand_and_pdf_behaviour(
    grouped, region, row, column
):
    tab, _, _ = grouped
    with patch.object(
        tab.tree, "identify_region", return_value=region
    ), patch.object(tab.tree, "identify_row", return_value=row), patch.object(
        tab.tree, "identify_column", return_value=column
    ):
        assert tab._comparison_click(SimpleNamespace(x=1, y=1)) is None
    assert tab._summary_window is None


def test_summary_button_and_filters_show_all_waiting_parts(grouped):
    tab, _, _ = grouped
    tab.tree.selection_set("outline:NP7")
    tab.summary_button.invoke()
    window = tab._summary_window
    window.filter.set("Not checked")
    window._populate()
    assert len(window.tree.get_children()) == 9
    assert all(not row["checked"] for row in window.rows.values())
    window.filter.set("All")
    window._populate()
    assert len(window.rows) == 13
    assert len({row["item_index"] for row in window.rows.values()}) == 12


def test_streamed_updates_refresh_open_summary_and_reuse_window(
    grouped, tmp_path
):
    tab, indexes, _ = grouped
    tab._show_comparison_summary("outline:NP7")
    window = tab._summary_window
    add_checks(
        tab.project["items"][indexes[3]], [tmp_path / "New pass.pdf"], ["PASS"]
    )
    selected = window.tree.get_children()[0]
    window.tree.selection_set(selected)
    tab.running = True
    tab._populate()
    assert "4/12 parts checked" in window.heading.get()
    assert (
        "5 PDFs checked" in window.counts.get()
        and "Comparing" in window.counts.get()
    )
    assert len(window.rows) == 5
    assert window.tree.selection() == (selected,)
    tab._show_comparison_summary("outline:NP7")
    assert tab._summary_window is window
    window.destroy()
    tab._show_comparison_summary("outline:NP7")
    assert (
        tab._summary_window is not window and len(tab._summary_window.rows) == 5
    )


def test_changed_dxf_clears_summary_instead_of_retaining_old_pass(grouped):
    tab, _, _ = grouped
    tab._show_comparison_summary("outline:NP7")
    tab.panel_path.set("Changed panel.dxf")
    assert "0/12 parts checked" in tab._summary_window.heading.get()
    assert not tab._summary_window.rows


def test_other_bom_does_not_reuse_summary_indexes(grouped):
    tab, _, _ = grouped
    tab._show_comparison_summary("outline:NP7")
    tab.project["bom"]["sha256"] = "different"
    tab._refresh_comparison_summary()
    assert "BOM changed" in tab._summary_window.heading.get()
    assert not tab._summary_window.rows


def test_filtered_device_group_deduplicates_shared_bom_references(grouped):
    tab, _, _ = grouped
    tab.search.set("R2-1")
    tab.tree.selection_set("outline:NP7")
    tab.summary_button.invoke()
    assert tab._summary_window.summary["total_parts"] == 2
    assert (
        len({r["item_index"] for r in tab._summary_window.summary["rows"]}) == 2
    )


def test_summary_includes_checked_pdf_hidden_by_suggestion_filter(
    grouped, tmp_path
):
    tab, indexes, _ = grouped
    item = tab.project["items"][indexes[0]]
    hidden = tmp_path / "Other model manual.pdf"
    item["candidates"].append(
        {"path": str(hidden), "score": 10, "reason": "Model family"}
    )
    item["candidate_comparisons"].append(check(hidden, "NO DIMENSIONS"))
    tab.show_more_pdfs.set(False)
    tab._populate()
    assert str(hidden) not in {
        tab.project["items"][i]["candidates"][c]["path"]
        for i, c in tab.locations.values()
        if c is not None
    }
    tab._show_comparison_summary("outline:NP7")
    assert str(hidden) in {r["path"] for r in tab._summary_window.rows.values()}


def test_summary_double_click_opens_clicked_source_and_keeps_review_state(
    grouped,
):
    tab, _, paths = grouped
    for path in paths:
        path.write_bytes(b"PDF fixture")
    tab._show_comparison_summary("outline:NP7")
    window = tab._summary_window
    rows = window.tree.get_children()
    window.tree.selection_set(rows[0])
    before = deepcopy(tab.project)
    with patch.object(
        window.tree, "identify_region", return_value="cell"
    ), patch.object(window.tree, "identify_row", return_value=rows[1]), patch(
        "pdf_open_ui.os.startfile"
    ) as viewer:
        assert window._double_click(SimpleNamespace(x=1, y=1)) == "break"
        viewer.assert_called_once_with(str(paths[1]))
    assert tab.project == before


def test_empty_summary_and_legacy_single_result(grouped):
    tab, indexes, paths = grouped
    assert comparison_summary(None)["rows"] == []
    item = tab.project["items"][indexes[0]]
    item.pop("candidate_comparisons")
    item["measurement_comparison"] = check(paths[0], "PASS", ["DETAIL A"])
    summary = comparison_summary(tab.project, [indexes[0]])
    assert summary["checked_parts"] == summary["checked_pdfs"] == 1
    assert [r["status"] for r in summary["rows"]] == ["PASS", "NOT CHECKED"]


def test_summary_excludes_user_excluded_parts_and_fuses(grouped):
    tab, indexes, _ = grouped
    tab.project["items"][indexes[0]]["required"] = False
    summary = comparison_summary(tab.project, indexes)
    assert summary["total_parts"] == 11 and summary["checked_parts"] == 2
    all_rows = comparison_summary(tab.project)["rows"]
    assert all(
        "FUSE" not in r["part"].upper() and "RELAY" not in r["part"].upper()
        for r in all_rows
    )


def test_pending_second_pdf_is_visible_without_copying_first_pass(
    grouped, tmp_path
):
    tab, indexes, paths = grouped
    item = tab.project["items"][indexes[0]]
    item["candidate_comparisons"] = [check(paths[0], "PASS")]
    summary = comparison_summary(tab.project, [indexes[0]])
    assert summary["checked_parts"] == summary["checked_pdfs"] == 1
    assert [(r["pdf"], r["status"]) for r in summary["rows"]] == [
        (paths[0].name, "PASS"),
        (paths[1].name, "NOT CHECKED"),
    ]


def test_real_extraction_two_versions_keep_distinct_results_in_summary(plates):
    project, panel, paths = plates
    make_plate(paths[1], height="7.40")
    result = compare_available_bom_pdfs(project, panel)
    summary = comparison_summary(result)
    assert summary["checked_parts"] == summary["total_parts"] == 1
    assert summary["checked_pdfs"] == 2 and summary["passed_pdfs"] == 1
    first, second = summary["rows"]
    assert (
        first["path"] == str(paths[0])
        and first["status"] == "PASS"
        and first["detail"] == "DETAIL A"
    )
    assert (
        second["path"] == str(paths[1])
        and second["status"] != "PASS"
        and second["detail"] == ""
    )


def test_duplicate_windows_paths_count_once_and_pending_rows_do_not_collide(
    grouped,
):
    tab, indexes, paths = grouped
    item = tab.project["items"][indexes[0]]
    item["candidates"].append(
        dict(item["candidates"][1], path=str(paths[1]).upper())
    )
    item["candidate_comparisons"] = [
        check(paths[0], "PASS"),
        check(str(paths[0]).upper(), "PASS"),
    ]
    tab._show_comparison_summary("outline:NP7")
    window = tab._summary_window
    window.filter.set("All")
    window._populate()
    rows = [r for r in window.rows.values() if r["item_index"] == indexes[0]]
    assert len(rows) == 2 and sum(r["checked"] for r in rows) == 1


def test_switch_filtered_group_summary_uses_the_visible_bom_location(
    pompano, window
):
    project, tree, _, _ = pompano
    tab = make_tab(window, project, tree)
    tab._choose_switch("NP7")
    tab.switch_tag.set("01")
    tab._lookup_switch()
    tab._show_comparison_summary("switch:outline")
    summary = tab._summary_window.summary
    assert summary["total_parts"] == 1
    assert {r["location"] for r in summary["rows"]} == {"01"}
    assert tab.tree.set("switch:outline", "comparison") == checked_count(
        summary
    )
