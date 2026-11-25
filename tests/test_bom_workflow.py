"""Connected BOM workflow preserves evidence, isolation, and the main verifier."""

from copy import deepcopy
import json
from pathlib import Path
import time
import threading
import tkinter as tk
from tkinter import ttk
from unittest.mock import Mock, patch

import pytest

from bom_workflow_ui import BomWorkflowFrame
from comparison.bom_auto_compare import compare_available_bom_pdfs
from comparison.bom_pdf_inventory import confirm_bom_pdf, validate_inventory
from comparison.bom_workflow import connect_tree, item_index, report_matches, tree_matches
from comparison.material_bom import compare_documents
from comparison.part_discovery import confirm_part_link, confirm_part_pdf
from comparison.part_classification import set_part_classification
from desktop_app import PanelPartApp
from project_samples import foreign_project, native_items


@pytest.fixture
def connected_project(tmp_path):
    project, panel, pdfs, wrong = foreign_project(tmp_path / "project")
    tree = project["outline_organization"]["tree"]
    material = tree["material_list"]["path"]
    report = compare_documents(
        material,
        project["bom"]["path"],
        cache_dir=tmp_path / "material-cache",
        recognize=lambda *_: native_items(material),
    )
    project["material_report"] = report
    project["panel"] = {"path": str(panel)}
    from input.pdf_search import inspect_part_drawings
    inspect_part_drawings(project["items"], tmp_path / "drawing-text.sqlite")
    assert report_matches(project, report)
    return project, panel, pdfs, wrong


def device_candidate(project):
    tree = project["outline_organization"]["tree"]
    node = next(n for n in tree["nodes"] if n["kind"] == "device_part")
    return tree, node, node["candidates"][0]


def wait_ui(root, condition, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if condition():
            root.update()
            return
        time.sleep(0.01)
    raise AssertionError("Connected workflow did not finish")


@pytest.fixture
def workflow(connected_project, monkeypatch):
    monkeypatch.setattr('all_parts_ui.download_missing_pdfs', lambda result, *a, **kw: result)
    root = tk.Tk()
    root.withdraw()
    frame = BomWorkflowFrame(root)
    project, panel, _, _ = connected_project
    frame.pdfs.auto_compare.set(False)
    frame._loading = True
    try:
        frame.material.bom_path.set(project["bom"]["path"])
        frame.parts.panel_path.set(str(panel))
        frame.parts.roots.set("\n".join(project["search_folders"]))
        frame.parts.outline_path.set(
            project["outline_organization"]["tree"]["outline"]["path"]
        )
        frame.parts.outline_page.set("3")
        frame.pdfs.project = deepcopy(project)
        frame.loaded(frame.pdfs.project)
    finally:
        frame._loading = False
        frame._input_state = frame.input_state()
    frame.sync()
    root.update()
    yield root, frame
    frame.cancel()
    wait_ui(
        root,
        lambda: not any(
            t.running for t in (frame.material, frame.parts, frame.pdfs)
        ),
    )
    root.destroy()


def test_pdf_reviews_share_identity_without_confirming_cutout(
    connected_project,
):
    project, _, pdfs, _ = connected_project
    tree, node, candidate = device_candidate(project)
    confirm_bom_pdf(project["items"][0], pdfs[0], "1", "Exact model reviewed")
    connect_tree(project, tree)
    assert candidate["confirmed_pdf"]["path"] == str(pdfs[0])
    assert not node["part_link_confirmed"] and not node["confirmed_pdf"]
    confirm_part_link(
        node,
        candidate,
        "DETAIL Q",
        "Reviewed placement",
        valid_details=["DETAIL Q"],
    )
    connect_tree(project, tree)
    assert node["confirmed_pdf"]["path"] == str(pdfs[0])
    assert node["status"] == "READY TO COMPARE"


def test_tree_pdf_review_and_manual_pdf_flow_to_same_bom_row(
    connected_project, tmp_path
):
    project, _, pdfs, _ = connected_project
    tree, node, candidate = device_candidate(project)
    connect_tree(project, tree)
    confirm_part_link(node, candidate, "DETAIL Q", "Reviewed placement")
    confirm_part_pdf(node, candidate, str(pdfs[0]), "1", "Exact model identity")
    connect_tree(project, tree, from_tree=True)
    assert project["items"][0]["confirmed_pdf"] == node["confirmed_pdf"]
    assert validate_inventory(project)


def test_repeated_part_numbers_are_joined_by_complete_bom_row(
    connected_project,
):
    project, *_ = connected_project
    other = deepcopy(project["items"][0])
    other["id"] = "second"
    other["bom"]["item"] = "1043"
    other["bom"]["location"] = "S402"
    project["items"].append(other)
    assert item_index(project, other["bom"]) == 1
    assert item_index(project, dict(other["bom"], location="S403")) is None
    project["items"].append(deepcopy(other))
    assert item_index(project, other["bom"]) is None


def test_a_copied_bom_in_another_project_cannot_join_tree(connected_project):
    project, *_ = connected_project
    tree, *_ = device_candidate(project)
    project["bom"]["path"] = "C:/different-project/same-content.pdf"
    with pytest.raises(ValueError, match="different BOM"):
        connect_tree(project, tree)
    assert not report_matches(project, project["material_report"])


def test_same_source_with_changed_material_rows_cannot_reuse_old_tree(
    connected_project,
):
    project, *_ = connected_project
    tree, _, candidate = device_candidate(project)
    report = deepcopy(project["material_report"])
    assert tree_matches(project, tree, report)
    report["results"][candidate["result_index"]]["material"]["device"] = "S402"
    assert not tree_matches(project, tree, report)


@pytest.mark.parametrize(
    "fault", ["other-bom", "bad-result", "bad-count", "bad-page"]
)
def test_bad_saved_material_report_is_rejected(connected_project, fault):
    project, *_ = connected_project
    report = project["material_report"]
    if fault == "other-bom":
        report["actual_bom"]["path"] = "C:/wrong/bom.pdf"
    elif fault == "bad-result":
        report["results"][0]["status"] = "APPROVED"
    elif fault == "bad-count":
        report["counts"]["MATCH"] = 200
    else:
        report["material_list"]["pages"] = [0]
    with pytest.raises(ValueError):
        validate_inventory(project)


def test_navigation_keeps_same_material_part_pdf_and_check(workflow):
    root, frame = workflow
    frame.navigate(frame.material)
    root.update()
    frame.material.issues_only.set(False)
    frame.material._populate()
    row = next(
        r for r, index in frame.material.visible_results.items() if index == 0
    )
    frame.material.table.selection_set(row)
    root.update()
    assert frame._selection["item"] == 0
    for view in (frame.parts, frame.pdfs, frame.material):
        frame.navigate(view)
        root.update()
        if view is frame.parts:
            view = frame.pdfs
        table = frame.material.table if view is frame.material else view.tree
        assert (
            table.selection()
        ), f"No corresponding row in {type(view).__name__}"
        assert frame._selection["item"] == 0


def test_combined_parts_pdf_view_keeps_highlighting_visible(workflow):
    root, frame = workflow
    assert [frame.tabs.tab(tab, 'text') for tab in frame.tabs.tabs()] == [
        '1. Material & BOM', '2. Parts & PDFs'
    ]
    frame.navigate(frame.pdfs)
    for detailed in (False, True, False):
        frame.pdfs.show_details.set(detailed)
        frame.pdfs._toggle_details()
        root.update()
        assert str(frame.pdfs.evidence) in frame.pdfs.split.panes()
    row = next(row for row in frame.pdfs.row_nodes
               if row in frame.pdfs.locations)
    frame.pdfs.tree.selection_set(row)
    with patch.object(frame.pdfs.evidence, 'show_evidence') as show:
        frame.pdfs._selected(None)
    assert show.called
    assert set(show.call_args.args[0]) == {'Outline', 'Material list'}
    assert len(show.call_args.args[0]['Material list']['entries']) == 1
    read_outline = next(
        widget for container in frame.winfo_children()
        for widget in container.winfo_children()
        if isinstance(widget, ttk.Button) and widget.cget('text') == 'Read outline'
    )
    with patch.object(frame.parts, '_start') as start:
        read_outline.invoke()
    start.assert_called_once()
    assert frame.tabs.select() == str(frame.pdfs)


def test_selected_pdf_navigates_to_that_pdf_result(workflow, connected_project):
    root, frame = workflow
    project, panel, pdfs, _ = connected_project
    frame.pdfs.project = compare_available_bom_pdfs(project, panel)
    frame.sync()
    root.update()
    frame.set_selection(item=0, material=0, pdf=str(pdfs[1]))
    for view in (frame.parts, frame.pdfs):
        frame.navigate(view)
        root.update()
        view = frame.pdfs
        row = view.tree.selection()[0]
        if view is frame.pdfs:
            index, pi = view.locations[row]
            assert frame.pdfs.project["items"][index]["candidates"][pi][
                "path"
            ] == str(pdfs[1])
        else:
            assert view._selection()[3]["path"] == str(pdfs[1])
        assert frame._selection["pdf"] == str(pdfs[1])


def test_inventory_pdf_choice_and_results_show_on_tree(
    workflow, connected_project
):
    root, frame = workflow
    project, panel, pdfs, wrong = connected_project
    frame.pdfs.project = compare_available_bom_pdfs(project, panel)
    frame.sync()
    root.update()
    assert 'check' not in frame.parts.tree['columns']
    assert 'comparison' in frame.pdfs.tree['displaycolumns']
    assert frame.pdfs.tree.heading('comparison', 'text') == 'Review'
    assert not hasattr(frame, 'checks')
    assert all(any(c['path'] == str(pdf) for c in frame.pdfs.project['items'][0]['candidates']) for pdf in pdfs)
    assert any(c['path'] == str(wrong) for c in frame.pdfs.project['items'][0]['candidates'])


def test_manual_classification_is_shared_with_material_and_pdfs(workflow):
    root, frame = workflow
    tree, node, candidate = device_candidate(frame.pdfs.project)
    set_part_classification(
        tree, node, candidate, "Mechanical", "Reviewed mounting hardware"
    )
    frame.changed("tree")
    root.update()
    assert (
        frame.pdfs.project["items"][0]["classification"]["category"]
        == "Mechanical"
    )
    assert (
        frame.material.report["results"][0]["classification"]["category"]
        == "Mechanical"
    )
    assert (
        frame.parts.tree_data["nodes"][1]["classification"]["category"]
        == "Mechanical"
    )


def test_project_save_load_keeps_report_tree_and_review(
    workflow, connected_project, tmp_path
):
    root, frame = workflow
    _, _, pdfs, _ = connected_project
    confirm_bom_pdf(
        frame.pdfs.project["items"][0],
        pdfs[0],
        "1",
        "Reviewed model and revision",
    )
    frame.sync()
    saved = tmp_path / "whole-project.json"
    with patch(
        "bom_pdf_ui.filedialog.asksaveasfilename", return_value=str(saved)
    ):
        frame.save()
    data = validate_inventory(json.loads(saved.read_text()))
    assert data["material_report"]["results"] and data["outline_organization"]
    frame.material.material_path.set("")
    with patch(
        "bom_pdf_ui.filedialog.askopenfilename", return_value=str(saved)
    ):
        frame.load()
    root.update()
    assert frame.material.report["results"][0]["material"]["device"] == "S401"
    assert frame.parts.tree_data and frame.parts.outline_page.get() == "3"
    assert frame.pdfs.project["items"][0]["confirmed_pdf"]["path"] == str(
        pdfs[0]
    )


def test_loading_another_project_clears_material_and_tree(
    workflow, connected_project, tmp_path
):
    root, frame = workflow
    other, panel, *_ = foreign_project(tmp_path / "other")
    other.pop("outline_organization")
    other["panel"] = {"path": str(panel)}
    saved = tmp_path / "other.json"
    saved.write_text(json.dumps(other))
    with patch(
        "bom_pdf_ui.filedialog.askopenfilename", return_value=str(saved)
    ):
        frame.load()
    root.update()
    assert (
        frame.material.report is None and not frame.material.material_path.get()
    )
    assert frame.parts.tree_data is None and not frame.parts.outline_path.get()
    assert frame.parts.panel_path.get() == str(panel)
    assert frame.pdfs.project["bom"]["path"] == other["bom"]["path"]


def test_save_load_before_outline_grouping_keeps_project_inputs(
    workflow, tmp_path
):
    root, frame = workflow
    expected_path = frame.parts.outline_path.get()
    expected_material = frame.material.material_path.get()
    frame.pdfs.project.pop("outline_organization")
    frame.parts.tree_data = None
    saved = tmp_path / "ungrouped-project.json"
    with patch(
        "bom_pdf_ui.filedialog.asksaveasfilename", return_value=str(saved)
    ):
        frame.save()
    frame.parts.outline_path.set("")
    frame.parts.outline_page.set("1")
    with patch(
        "bom_pdf_ui.filedialog.askopenfilename", return_value=str(saved)
    ):
        frame.load()
    assert frame.parts.outline_path.get() == expected_path
    assert frame.parts.outline_page.get() == "3"
    assert frame.material.material_path.get() == expected_material
    assert frame.material.report


@pytest.mark.parametrize("path_style", ("native", "browse", "mixed"))
def test_run_full_pipeline_generates_linked_report_and_leaves_main_verifier_alone(
    connected_project, tmp_path, monkeypatch, path_style
):
    downloads = Mock(side_effect=AssertionError('Reports must use the database'))
    monkeypatch.setattr('all_parts_ui.download_missing_pdfs', downloads)
    project, panel, pdfs, wrong = connected_project
    material_path = project["material_report"]["material_list"]["path"]
    outline_path = project["outline_organization"]["tree"]["outline"]["path"]
    original_compare = compare_documents
    monkeypatch.setattr(
        "material_bom_ui.compare_documents",
        lambda material, bom, **kwargs: original_compare(
            material,
            bom,
            recognize=lambda *_: native_items(material),
            cache_dir=tmp_path / "material-ocr",
            **kwargs,
        ),
    )
    from comparison.part_discovery import read_nameplates

    monkeypatch.setattr(
        "part_discovery_ui.read_nameplates",
        lambda path, **kwargs: read_nameplates(
            path,
            recognize=lambda _: native_items(path, 3),
            cache_dir=tmp_path / "outline-ocr",
            **kwargs,
        ),
    )
    monkeypatch.setattr(
        "part_discovery_ui.index_pdfs",
        Mock(
            side_effect=AssertionError(
                "Tree must reuse canonical inventory search"
            )
        ),
    )
    from input.bom_lookup import index_pdfs

    search = Mock(wraps=index_pdfs)
    monkeypatch.setattr("input.pdf_folder_index.index_pdfs", search)
    app = PanelPartApp()
    app.withdraw()
    errors = []
    app.report_callback_exception = lambda *args: errors.append(args)
    try:
        frame = app.bom_workflow
        opened = Mock()
        monkeypatch.setattr('bom_workflow_ui.open_pdf', opened)
        monkeypatch.setattr(frame, 'winfo_viewable', lambda: False)
        app.panel_path = Path("C:/independent-verifier-panel.dxf")
        app.part_paths = [Path("C:/independent-verifier-part.pdf")]
        app.panel_label.configure(text="Keep my Verification panel")
        app.parts_label.configure(text="Keep my Verification parts")
        app.status_label.configure(text="Keep my Verification results")
        app.workflow_tabs.select(frame)

        def displayed_path(path, *, panel=False):
            if path_style == "browse" or path_style == "mixed" and panel:
                return Path(path).as_posix()
            return str(path)

        frame.material.material_path.set(displayed_path(material_path))
        frame.material.bom_path.set(displayed_path(project["bom"]["path"]))
        frame.parts.outline_path.set(displayed_path(outline_path, panel=True))
        frame.parts.outline_page.set("03" if path_style == "mixed" else "3")
        frame.parts.panel_path.set(displayed_path(panel, panel=True))
        frame.parts.roots.set("\n".join(project["search_folders"]))
        frame.run()
        wait_ui(app, lambda: frame._stage is None, timeout=25)
        assert not errors
        assert frame.tabs.select() == str(frame.pdfs), frame.status.get()
        assert search.call_count == 1
        downloads.assert_not_called()
        report = frame.pdfs._all_parts_window.report_path
        assert Path(report).is_file()
        opened.assert_called_once_with(report, frame)
        assert frame.report_path == report
        assert frame.open_report_button.instate(['!disabled'])
        assert frame.export_report_button.instate(['!disabled'])
        frame.sync()
        assert 'All Parts PDF ready' in frame.status.get()
        frame.open_report_button.invoke()
        assert opened.call_count == 2
        from comparison.all_parts import import_parts_pdf

        restored = import_parts_pdf(report, tmp_path / "imported")
        assert {r["origin"] for r in restored["records"]} == {"BOM"}
        assert {
            r["origin"] for r in frame.pdfs._all_parts_window.result["records"]
        } == {
            "BOM",
            "Outline material list",
        }
        assert len(frame.material.report["results"]) == 1
        assert not frame.pdfs.show_more_pdfs.get()
        assert not frame.pdfs.auto_compare.get()
        assert not any(
            item.get("measurement_comparison")
            for item in frame.pdfs.project["items"]
        )
        assert all(
            any(
                c["path"] == str(pdf)
                for c in frame.pdfs.project["items"][0]["candidates"]
            )
            for pdf in pdfs
        )
        assert (
            frame.parts.tree_data
            is frame.pdfs.project["outline_organization"]["tree"]
        )
        frame.parts.on_compare(str(panel), [], frame.parts.tree_data)
        wait_ui(
            app,
            lambda: not frame.pdfs.running and frame.pdfs._auto_after is None,
        )
        assert app.workflow_tabs.select() == str(frame)
        assert app.panel_path == Path("C:/independent-verifier-panel.dxf")
        assert app.part_paths == [Path("C:/independent-verifier-part.pdf")]
        assert app.panel_label.cget("text") == "Keep my Verification panel"
        assert app.parts_label.cget("text") == "Keep my Verification parts"
        assert app.status_label.cget("text") == "Keep my Verification results"
        assert not app.results and not app.comparison_running
    finally:
        app.bom_workflow.cancel()
        wait_ui(
            app,
            lambda: not any(
                t.running for t in (frame.material, frame.parts, frame.pdfs)
            ),
        )
        app.destroy()


def test_canceled_pipeline_does_not_start_later_steps(workflow):
    root, frame = workflow
    frame._stage = "material"
    frame.material.running = True
    frame.cancel()
    frame.material.running = False
    with patch.object(frame.parts, "_start") as start, patch.object(
        frame.pdfs, "_find"
    ) as find:
        frame.pipeline()
    assert frame._stage is None
    start.assert_not_called()
    find.assert_not_called()


def test_inputs_changed_during_run_stop_pipeline_and_clear_links(workflow):
    root, frame = workflow
    frame._stage = "tree"
    frame.parts.outline_page.set("2")
    root.update()
    assert frame._stage is None and frame.parts.tree_data is None
    assert "outline_organization" not in frame.pdfs.project
    assert frame.material.report


def test_changed_material_input_discards_late_worker_report(
    workflow, connected_project
):
    root, frame = workflow
    frame.material._request_sources = frame.material._source_inputs()
    frame.material.running = True
    frame.material.pages.set("2")
    frame.material.events.put(
        ("done", deepcopy(connected_project[0]["material_report"]))
    )
    frame.material._poll()
    root.update()
    assert frame.material.report is None and not frame.material.running
    assert frame.parts.tree_data is None


def test_tree_filter_does_not_restore_an_old_pdf_review(
    workflow, connected_project
):
    root, frame = workflow
    _, _, pdfs, _ = connected_project
    tree, node, candidate = device_candidate(frame.pdfs.project)
    confirm_part_link(node, candidate, "DETAIL Q", "Reviewed placement")
    confirm_bom_pdf(
        frame.pdfs.project["items"][0], pdfs[0], "1", "Reviewed first PDF"
    )
    connect_tree(frame.pdfs.project, tree)
    assert node["confirmed_pdf"]
    frame.pdfs.project["items"][0]["confirmed_pdf"] = None
    frame.parts.search_text.set("S401")
    root.update()
    assert not frame.pdfs.project["items"][0]["confirmed_pdf"]
    assert not node["confirmed_pdf"]


def test_cancel_stops_a_queued_automatic_check(workflow):
    root, frame = workflow
    frame.pdfs.auto_compare.set(True)
    frame.pdfs._queue_auto_compare(force=True)
    frame.cancel()
    with patch.object(frame.pdfs, "_start") as start:
        deadline = time.monotonic() + 0.45
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
    start.assert_not_called()
    assert not frame.pdfs.running


def test_replaced_source_pdf_discards_late_material_report(
    workflow, connected_project
):
    root, frame = workflow
    report = deepcopy(connected_project[0]["material_report"])
    frame.material._request_sources = frame.material._source_inputs()
    frame.material.running = True
    Path(frame.material.material_path.get()).write_bytes(
        b"Changed drawing content"
    )
    frame.material.events.put(("done", report))
    frame.material._poll()
    assert frame.material.report is None and not frame.material.running
    assert "changed while reading" in frame.material.summary.get()


def test_rebuilding_same_sources_keeps_reviewed_placement_and_pdf(
    workflow, connected_project
):
    root, frame = workflow
    _, panel, pdfs, _ = connected_project
    tree, node, candidate = device_candidate(frame.pdfs.project)
    from input.pdf_dimensions import file_digest

    tree["panel"] = {"path": str(panel), "sha256": file_digest(panel)}
    confirm_part_link(
        node, candidate, "DETAIL Q", "Reviewed physical placement"
    )
    confirm_bom_pdf(
        frame.pdfs.project["items"][0], pdfs[0], "1", "Reviewed exact model"
    )
    connect_tree(frame.pdfs.project, tree)
    outline = deepcopy(tree["outline"])
    outline["plates"] = [
        n["nameplate"] for n in tree["nodes"] if n["kind"] == "nameplate"
    ]
    with patch("part_discovery_ui.read_nameplates", return_value=outline):
        frame.parts._worker(
            Path(outline["path"]),
            3,
            panel,
            None,
            [],
            frame.material.report,
            threading.Event(),
            deepcopy(tree),
        )
    events = []
    while not frame.parts.events.empty():
        events.append(frame.parts.events.get_nowait())
    done = next(e for e in events if e[0] == "done")
    rebuilt_node = next(
        n for n in done[1]["nodes"] if n["kind"] == "device_part"
    )
    assert (
        rebuilt_node["part_link_confirmed"] and rebuilt_node["layout_verified"]
    )
    assert rebuilt_node["detail"] == "DETAIL Q"
    assert rebuilt_node["confirmed_pdf"]["path"] == str(pdfs[0])


def test_changed_panel_rebuild_does_not_reuse_cutout_review(
    workflow, connected_project
):
    root, frame = workflow
    _, panel, *_ = connected_project
    tree, node, candidate = device_candidate(frame.pdfs.project)
    tree["panel"] = {"path": str(panel), "sha256": "f" * 64}
    confirm_part_link(node, candidate, "DETAIL Q", "Reviewed older panel")
    outline = deepcopy(tree["outline"])
    outline["plates"] = [
        n["nameplate"] for n in tree["nodes"] if n["kind"] == "nameplate"
    ]
    with patch("part_discovery_ui.read_nameplates", return_value=outline):
        frame.parts._worker(
            Path(outline["path"]),
            3,
            panel,
            None,
            [],
            frame.material.report,
            threading.Event(),
            deepcopy(tree),
        )
    events = []
    while not frame.parts.events.empty():
        events.append(frame.parts.events.get_nowait())
    rebuilt = next(e[1] for e in events if e[0] == "done")
    rebuilt_node = next(
        n for n in rebuilt["nodes"] if n["kind"] == "device_part"
    )
    assert (
        not rebuilt_node["part_link_confirmed"]
        and not rebuilt_node["layout_verified"]
    )
    assert not rebuilt_node["confirmed_pdf"]


def test_rescan_retains_manual_part_type(connected_project):
    project, *_ = connected_project
    from comparison.bom_pdf_inventory import build_bom_inventory

    reviewed = dict(
        project["items"][0]["classification"],
        category="Mechanical",
        method="Manual review",
        verified=True,
    )
    project["items"][0]["classification"] = reviewed
    rescanned = build_bom_inventory(
        project["bom"]["path"],
        project["search_folders"],
        automatic_text=False,
        previous=project,
    )
    assert rescanned["items"][0]["classification"] == reviewed


def test_older_worker_snapshot_cannot_erase_a_type_review(connected_project):
    project, *_ = connected_project
    tree, node, candidate = device_candidate(project)
    set_part_classification(
        tree,
        node,
        candidate,
        "Mechanical",
        "User correction while reading PDFs",
    )
    original = deepcopy(candidate["classification"])
    connect_tree(project, tree)
    assert project["items"][0]["classification"] == original
    assert candidate["classification"] == original


@pytest.mark.parametrize("reviewed", [True, False])
def test_tree_shows_and_opens_pdf_chosen_in_inventory_without_placement(
    workflow, connected_project, reviewed
):
    root, frame = workflow
    _, _, pdfs, _ = connected_project
    if reviewed:
        confirm_bom_pdf(
            frame.pdfs.project["items"][0],
            pdfs[1],
            "1",
            "Exact model reviewed in PDF step",
        )
    else:
        from comparison.bom_auto_compare import select_auto_pdf

        select_auto_pdf(frame.pdfs.project["items"][0], pdfs[1], "1")
    frame.sync()
    root.update()
    frame.set_selection(item=0, material=0)
    frame.navigate(frame.parts)
    root.update()
    assert frame.tabs.select() == str(frame.pdfs)
    selected_node = device_candidate(frame.pdfs.project)[1]
    assert (
        not selected_node["part_link_confirmed"]
        and not selected_node["confirmed_pdf"]
    )
    rows = [
        row
        for row, (_, ni, ci, pi) in frame.parts.tree_items.items()
        if pi is not None
        and frame.parts.tree_data["nodes"][ni]["candidates"][ci][
            "pdf_candidates"
        ][pi]["path"]
        == str(pdfs[1])
    ]
    assert rows and all(
        frame.parts.tree.set(row, "status")
        == "PDF available"
        for row in rows
    )
    source = frame.pdfs.project["items"][0]["confirmed_pdf" if reviewed else "auto_pdf"]
    assert source["path"] == str(pdfs[1])
    frame.parts.tree.selection_set(rows[0])
    with patch("part_discovery_ui.open_pdf") as opened:
        assert frame.parts._open_pdf()
    opened.assert_called_once_with(str(pdfs[1]), frame.parts)


def test_tree_settings_do_not_restore_measurement_column(workflow):
    _, frame = workflow
    for detailed in (True, False):
        frame.parts.show_details.set(detailed)
        frame.parts._toggle_details()
        assert "check" not in frame.parts.tree["displaycolumns"]
