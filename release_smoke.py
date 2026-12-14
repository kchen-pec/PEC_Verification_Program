"""Run the real desktop BOM workflow for Windows release validation."""

import json
from pathlib import Path
import time
import traceback

from comparison.bom_pdf_inventory import validate_inventory
from comparison.bom_auto_compare import comparison_request_key
from input.search_folders import format_search_folders
from comparison.switch_links import confirm_switch_link, resolve_switch_link
from comparison.pdf_choices import simple_status, part_reference
from comparison.bom_workflow import item_index


def start_workflow_smoke(app, manifest_path):
    """Run PDF discovery through ordinary workers, leaving Verification untouched."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    destination = Path(manifest["result_path"])
    started = time.monotonic()
    frame = app.bom_workflow
    app.withdraw()
    # A hidden validation window cannot dismiss a modal error dialog.
    # Record the same error and allow the ordinary worker to finish.
    from tkinter import messagebox
    import bom_workflow_ui

    dialogs = []
    opened_reports = []
    original_error = messagebox.showerror
    original_open_pdf = bom_workflow_ui.open_pdf
    # Sending the report on could open a file dialog nobody can close.
    original_verify = frame.on_verify_report
    frame.on_verify_report = None
    bom_workflow_ui.open_pdf = lambda path, parent: opened_reports.append(str(path))
    messagebox.showerror = lambda title, text, **_: dialogs.append(
        {"title": title, "text": str(text)}
    )

    def verifier_state():
        return {
            "panel": str(app.panel_path),
            "parts": [str(p) for p in app.part_paths],
            "results": app.results,
            "panel_label": app.panel_label.cget("text"),
            "parts_label": app.parts_label.cget("text"),
            "status": app.status_label.cget("text"),
            "mode": app.comparison_mode,
            "assignments": app.component_assignments,
        }

    baseline = json.dumps(verifier_state(), sort_keys=True)

    def finish(ok, **details):
        messagebox.showerror = original_error
        bom_workflow_ui.open_pdf = original_open_pdf
        frame.on_verify_report = original_verify
        destination.write_text(
            json.dumps(
                {
                    "ok": ok,
                    "title": app.title(),
                    "elapsed_seconds": round(time.monotonic() - started, 2),
                    "input_path_style": manifest.get(
                        "input_path_style", "native"
                    ),
                    "status": frame.status.get(),
                    "material_status": frame.material.summary.get(),
                    "part_status": frame.parts.status.get(),
                    "pdf_status": frame.pdfs.status.get(),
                    "dialogs": dialogs,
                    "opened_reports": opened_reports,
                    **details,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        frame.cancel()
        app.destroy()

    app.report_callback_exception = lambda kind, error, trace: finish(
        False, error="".join(traceback.format_exception(kind, error, trace))
    )
    try:
        inventory = json.loads(
            Path(manifest["inventory_path"]).read_text(encoding="utf-8")
        )
        outline = manifest["outline_path"]

        def input_path(path):
            if manifest.get("input_path_style") == "browse":
                return str(path).replace("\\", "/")
            return str(path)

        frame.material.material_path.set(
            input_path(manifest.get("material_path") or outline)
        )
        frame.material.pages.set(str(manifest.get("material_pages", "1")))
        frame.material.bom_path.set(input_path(inventory["bom"]["path"]))
        frame.parts.outline_path.set(input_path(outline))
        frame.parts.outline_page.set(str(manifest["outline_page"]))
        frame.parts.panel_path.set(input_path(manifest["panel_path"]))
        frame.parts.roots.set(
            format_search_folders(inventory["search_folders"])
        )
        app.workflow_tabs.select(frame)
        frame.run()
    except Exception:
        finish(False, error=traceback.format_exc())
        return

    def poll():
        if time.monotonic() - started > manifest.get("timeout_seconds", 600):
            finish(
                False, error="Connected workflow timed out", stage=frame._stage
            )
            return
        if (
            frame._stage
            or frame._suppress_selection
            or any(t.running for t in (frame.material, frame.parts, frame.pdfs))
        ):
            app.after(100, poll)
            return
        try:
            project = frame.pdfs.project
            report_path = frame.pdfs._all_parts_window.report_path
            assert report_path and Path(report_path).is_file(), frame.status.get()
            assert opened_reports == [str(report_path)], opened_reports
            assert (
                project and frame.material.report and frame.parts.tree_data
            ), frame.status.get()
            assert frame.tabs.select() == str(frame.pdfs), frame.status.get()
            assert len(frame.tabs.tabs()) == 2
            assert frame.pdfs.pdf_discovery_only and not frame.pdfs.auto_compare.get()
            assert project.get("material_report")
            assert (
                frame.parts.tree_data is project["outline_organization"]["tree"]
            )
            assert json.dumps(verifier_state(), sort_keys=True) == baseline
            assert not project.get("automatic_comparison")
            assert not any(i.get("measurement_comparison") or i.get("candidate_comparisons") for i in project["items"])
            rows = []
            for index, pdf_index in frame.pdfs.locations.values():
                if pdf_index is not None:
                    pdf = project["items"][index]["candidates"][pdf_index]
                    assert pdf.get("dimensional_pdf") or part_reference(pdf, project["items"][index]["bom"]) or (pdf.get("manual") and not pdf.get("drawing_rejection"))
                    rows.append({"item_index": index, "path": pdf["path"],
                                 "pdf": Path(pdf["path"]).name, "dimension_pages": pdf.get("dimension_pages", [])})
            expected = manifest["expected_pdfs"]
            visible = {r["pdf"] for r in rows}
            assert set(expected) <= visible, visible
            hidden = manifest.get("expected_hidden_pdfs", [])
            assert not set(hidden) & visible, visible
            # Legacy part-tree navigation resolves to the combined view.
            linked, material_index = next(
                (r, mi) for r in rows
                for mi, result in enumerate(frame.material.report["results"])
                if item_index(project, result.get("bom")) == r["item_index"]
            )
            frame.set_selection(
                item=linked["item_index"],
                material=material_index,
                pdf=linked["path"],
            )
            navigation = {}
            for label, view in (
                ("material", frame.material),
                ("tree", frame.parts),
                ("pdfs", frame.pdfs),
            ):
                frame.navigate(view)
                if view is frame.parts:
                    view = frame.pdfs
                table = view.table if view is frame.material else view.tree
                navigation[label] = bool(table.selection())
                assert navigation[label], label
            assert json.dumps(verifier_state(), sort_keys=True) == baseline
            assert app.workflow_tabs.select() == str(frame)
            verification = next(tab for tab in app.workflow_tabs.tabs()
                                if app.workflow_tabs.tab(tab, "text") == "Verification")
            app.workflow_tabs.select(verification)
            assert app.workflow_tabs.select() == verification
            assert json.dumps(verifier_state(), sort_keys=True) == baseline
            app.workflow_tabs.select(frame)
            finish(
                True,
                bom_rows=len(project["items"]),
                material_rows=len(frame.material.report["results"]),
                material_counts=frame.material.report["counts"],
                outline_nodes=len(frame.parts.tree_data["nodes"]),
                indexed_pdfs=project["indexed_pdfs"],
                pdf_rows=len(rows),
                expected_results=[r for r in rows if r["pdf"] in expected],
                navigation=navigation,
                verifier_unchanged=True,
                sources_shared=True,
                hidden_pdfs=hidden,
            )
        except Exception:
            finish(False, error=traceback.format_exc())

    app.after(100, poll)


def start_bom_smoke(app, manifest_path):
    """Hidden command-line harness; use normal workers, Tk callbacks and tree rows."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    destination = Path(manifest["result_path"])
    started = time.monotonic()
    tab = app.bom_pdf_tab
    expected = manifest["expected_pdfs"]
    first_pass = {}
    pass_while_running = False
    content_progress_seen = False
    switch_results = None
    default_switch_groups = {}
    comparison_summaries = None
    app.withdraw()

    def finish(ok, **details):
        destination.write_text(
            json.dumps(
                {
                    "ok": ok,
                    "title": app.title(),
                    "elapsed_seconds": round(time.monotonic() - started, 2),
                    "first_pass_seconds": first_pass,
                    "pass_while_running": pass_while_running,
                    **details,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        app.destroy()

    def callback_error(kind, error, trace):
        finish(
            False, error="".join(traceback.format_exception(kind, error, trace))
        )

    app.report_callback_exception = callback_error
    try:
        project = json.loads(
            Path(manifest["inventory_path"]).read_text(encoding="utf-8")
        )
        validate_inventory(project)
        tab.bom_path.set(project["bom"]["path"])
        tab.panel_path.set(manifest["panel_path"])
        tab.roots.set(format_search_folders(project["search_folders"]))
        tab.search_text.set(bool(project.get("native_text_search", False)))
        tab.outline_path.set(manifest.get("outline_path", ""))
        tab.outline_page.set(str(manifest.get("outline_page", 12)))
        tab.read_scans.set(bool(manifest.get("read_scans", False)))
        tab.project = project
        tab.auto_compare.set(True)
        tab.show_more_pdfs.set(bool(manifest.get("show_more_pdfs", True)))
        tab._populate()
        if manifest.get("run_search"):
            tab._find()
        else:
            tab._recompare()
    except Exception:
        finish(False, error=traceback.format_exc())
        return

    def poll():
        nonlocal pass_while_running, content_progress_seen, switch_results
        nonlocal comparison_summaries
        content_progress_seen |= "Searching PDF contents" in tab.status.get()
        rows = {}

        def collect(parent=""):
            nonlocal pass_while_running
            for row in tab.tree.get_children(parent):
                name = tab.tree.item(row, "text")
                if name in expected or name in manifest.get(
                    "expected_nonpass_pdfs", []
                ):
                    rows[name] = {
                        "status": tab.tree.set(row, "status"),
                        "detail": tab.tree.set(row, "comparison"),
                    }
                    if rows[name]["status"] == "PASS":
                        first_pass.setdefault(
                            name, round(time.monotonic() - started, 2)
                        )
                        pass_while_running |= tab.running
                collect(row)

        collect()
        summary = (tab.project or {}).get("automatic_comparison")
        if (
            summary
            and not tab.running
            and summary["request_key"]
            == comparison_request_key(tab.project, tab.panel_path.get())
        ):
            ok = all(
                name in rows
                and rows[name]["status"] == "PASS"
                and manifest.get("expected_detail", "DETAIL A")
                in rows[name]["detail"]
                for name in expected
            )
            matches = {}
            for number, filenames in manifest.get(
                "expected_matches", {}
            ).items():
                item = next(
                    i
                    for i in tab.project["items"]
                    if i["bom"]["part_number"] == number
                )
                names = {Path(c["path"]).name for c in item["candidates"]}
                matches[number] = {name: name in names for name in filenames}
                ok &= all(matches[number].values())
            ok &= (
                not manifest.get("run_search")
                or content_progress_seen
                or tab.project.get("text_search_coverage", {}).get(
                    "pdfs_read", 0
                )
                > 0
            )
            if comparison_summaries is None:
                comparison_summaries = {}
                try:
                    groups = set(manifest.get("summary_groups", []))
                    for row, (index, candidate) in tab.locations.items():
                        if (
                            candidate is not None
                            and Path(
                                tab.project["items"][index]["candidates"][
                                    candidate
                                ]["path"]
                            ).name
                            in expected
                        ):
                            while tab.tree.parent(row):
                                row = tab.tree.parent(row)
                            groups.add(row)
                    for group in sorted(groups):
                        assert tab.tree.exists(group), group
                        tab.tree.selection_set(group)
                        tab.summary_button.invoke()
                        window = tab._summary_window
                        checks = {}
                        for index in tab._summary_indexes(group):
                            item = tab.project["items"][index]
                            if not item["required"]:
                                continue
                            for check in item.get("candidate_comparisons", []):
                                path = (check.get("source_pdf") or {}).get(
                                    "path"
                                ) or check.get("path")
                                if path:
                                    checks[index, path] = check
                        actual = {
                            (r["item_index"], r["path"]): r
                            for r in window.rows.values()
                        }
                        assert set(actual) == set(checks), (
                            group,
                            set(actual) ^ set(checks),
                        )
                        assert window.summary["checked_parts"] == len(
                            {index for index, _ in checks}
                        )
                        assert window.summary["checked_pdfs"] == len(checks)
                        assert (
                            tab.tree.set(group, "comparison")
                            in window.heading.get()
                        )
                        for key, check in checks.items():
                            assert actual[key]["status"] == check["status"]
                            assert window.tree.set(
                                actual[key]["key"], "result"
                            ) == simple_status(check["status"])
                            assert window.tree.set(
                                actual[key]["key"], "detail"
                            ) == ", ".join(check.get("matched_details", []))
                        comparison_summaries[group] = {
                            "heading": window.heading.get(),
                            "counts": window.counts.get(),
                            "checked_parts": window.summary["checked_parts"],
                            "checked_pdfs": window.summary["checked_pdfs"],
                            "rows": [
                                {
                                    "pdf": r["pdf"],
                                    "result": r["result"],
                                    "detail": r["detail"],
                                }
                                for r in actual.values()
                            ],
                        }
                    assert set(expected) <= {
                        r["pdf"]
                        for s in comparison_summaries.values()
                        for r in s["rows"]
                        if r["result"] == "PASS"
                        and r["detail"]
                        == manifest.get("expected_detail", "DETAIL A")
                    }
                    assert set(manifest.get("expected_nonpass_pdfs", [])) <= {
                        r["pdf"]
                        for s in comparison_summaries.values()
                        for r in s["rows"]
                        if r["result"] != "PASS"
                    }
                    tab._summary_window.destroy()
                except Exception:
                    finish(
                        False,
                        error=traceback.format_exc(),
                        comparison_summaries=comparison_summaries,
                    )
                    return
            if manifest.get("expected_switches") and switch_results is None:
                switch_results = {}
                try:
                    # Check the screen users first see, before selecting or confirming a tag.
                    assert not tab.project["outline_organization"].get(
                        "switch_bindings"
                    )
                    for case in manifest["expected_switches"]:
                        group = "outline:" + case["np_tag"]
                        assert tab.tree.exists(group), case
                        part_rows = []
                        pdf_rows = []

                        def inspect(parent):
                            for row in tab.tree.get_children(parent):
                                if (
                                    tab.tree.set(row, "part")
                                    == case["part_number"]
                                ):
                                    part_rows.append(row)
                                if tab.tree.item(row, "text") == case["pdf"]:
                                    pdf_rows.append(row)
                                inspect(row)

                        inspect(group)
                        assert part_rows and pdf_rows, (
                            case,
                            part_rows,
                            pdf_rows,
                        )
                        assert "PDFs found" in tab.tree.set(group, "status")
                        for row in part_rows:
                            assert tab.tree.item(row, "open")
                            assert tab.tree.item(tab.tree.parent(row), "open")
                        default_switch_groups[case["np_tag"]] = {
                            "part_number": case["part_number"],
                            "pdf": case["pdf"],
                            "status": tab.tree.set(group, "status"),
                            "before_confirmation": True,
                        }
                    for case in manifest["expected_switches"]:
                        tab._choose_switch(case["np_tag"])
                        tab.switch_tag.set(case["device_tag"])
                        tab._lookup_switch()
                        visible = {
                            tab.project["items"][i]["bom"]["part_number"]
                            for i, _ in tab.locations.values()
                        }
                        names = {
                            Path(
                                tab.project["items"][i]["candidates"][c]["path"]
                            ).name
                            for i, c in tab.locations.values()
                            if c is not None
                        }
                        assert visible == {case["part_number"]}, (case, visible)
                        assert case["pdf"] in names, (case, names)
                        link = resolve_switch_link(
                            tab.project, case["np_tag"], case["device_tag"]
                        )
                        assert link["model_conflict"] == case["model_conflict"]
                        assert len(link["switch_indexes"]) == 1
                        part_index = link["switch_indexes"][0]
                        source_path = next(
                            c["path"]
                            for c in tab.project["items"][part_index][
                                "candidates"
                            ]
                            if Path(c["path"]).name == case["pdf"]
                        )
                        import pymupdf

                        with pymupdf.open(source_path) as pdf:
                            assert not pdf.needs_pass and len(pdf) > 0
                            native_chars = sum(len(p.get_text()) for p in pdf)
                        confirm_switch_link(
                            tab.project,
                            case["np_tag"],
                            case["device_tag"],
                            "Release test: reviewed mapping in temporary in-memory inventory",
                        )
                        assert (
                            resolve_switch_link(
                                tab.project, case["np_tag"], case["device_tag"]
                            )["outline_status"]
                            == "REVIEWED"
                        )
                        switch_results[case["device_tag"]] = {
                            "part_number": case["part_number"],
                            "pdf": case["pdf"],
                            "model_conflict": link["model_conflict"],
                            "native_chars": native_chars,
                        }
                    validate_inventory(json.loads(json.dumps(tab.project)))
                    tab._clear_switch()
                    tab._show_switches()
                except Exception:
                    finish(
                        False,
                        error=traceback.format_exc(),
                        switch_links=switch_results,
                    )
                    return
                app.after(100, poll)
                return
            if switch_results is not None:
                preview = tab.evidence.panes["Outline"]["preview"]
                if preview.source_image is None:
                    if time.monotonic() - started > manifest.get(
                        "timeout_seconds", 90
                    ):
                        finish(
                            False,
                            error="Switch outline preview timed out",
                            switch_links=switch_results,
                        )
                    else:
                        app.after(100, poll)
                    return
                markers = {m["key"] for m in preview.hotspots}
                expected_labels = {
                    c["np_tag"] for c in manifest["expected_switches"]
                }
                ok &= expected_labels <= markers
                # The release runs hidden. Exercise the same callback used by hit testing.
                if preview.on_hotspot:
                    preview.on_hotspot(
                        manifest["expected_switches"][0]["np_tag"]
                    )
                    ok &= tab.switch_choice.get().startswith(
                        manifest["expected_switches"][0]["np_tag"] + ":"
                    )
                else:
                    ok = False
                tab._clear_switch()
            finish(
                ok,
                rows=rows,
                summary=summary,
                status=tab.status.get(),
                bom_rows=len(tab.project["items"]),
                automatic_ocr=tab.project.get("automatic_ocr", False),
                searched_pdfs=tab.project["indexed_pdfs"],
                search_coverage=tab.project.get("search_coverage"),
                text_coverage=tab.project.get("text_search_coverage"),
                expected_matches=matches,
                content_progress_seen=content_progress_seen,
                switch_links=switch_results,
                default_switch_groups=default_switch_groups,
                comparison_summaries=comparison_summaries,
                outline_markers=sorted(markers)
                if switch_results is not None
                else [],
            )
        elif time.monotonic() - started > manifest.get("timeout_seconds", 90):
            tab.cancel.set()
            finish(
                False,
                error="Timed out",
                rows=rows,
                status=tab.status.get(),
                running=tab.running,
                job=tab._job_kind,
            )
        else:
            app.after(100, poll)

    app.after(100, poll)
