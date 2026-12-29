"""One BOM project: material evidence, outline parts and PDF discovery."""

from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from bom_pdf_ui import BomPdfTab
from comparison.bom_auto_compare import comparison_request_key
from comparison.bom_comparison_summary import source_key
from comparison.bom_outline import attach_outline_tree
from comparison.pdf_choices import discovery_status
from comparison.bom_workflow import (
    connect_tree,
    item_index,
    report_matches,
    tree_matches,
)
from material_bom_ui import MaterialBomTab
from part_discovery_ui import PartDiscoveryTab
from pdf_open_ui import open_pdf
from search_folders_ui import SearchFolderEditor
from input.search_folders import parse_search_folders
from input.bom_sources import refresh_bom
from output.serialization import atomic_write
from bom_files_ui import BomFilesEditor


class BomWorkflowFrame(ttk.Frame):
    """Coordinates existing BOM tools and hands the finished report to Verification."""

    def __init__(self, parent):
        super().__init__(parent, padding=12)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        style = ttk.Style(self)
        style.configure('Discovery.Title.TLabel', font=('Segoe UI', 19, 'bold'), foreground='#173554')
        style.configure('Discovery.Muted.TLabel', font=('Segoe UI', 10), foreground='#526174')
        style.configure('Discovery.TButton', padding=(10, 6))
        style.configure('Discovery.Primary.TButton', font=('Segoe UI', 10, 'bold'), padding=(14, 7))
        style.configure('Discovery.Treeview', font=('Segoe UI', 10), rowheight=30, background='#ffffff', fieldbackground='#ffffff', foreground='#243449')
        style.configure('Discovery.Treeview.Heading', font=('Segoe UI', 9, 'bold'), padding=(8, 7))
        style.map('Discovery.Treeview', background=[('selected', '#1e40af')], foreground=[('selected', '#ffffff')])
        self._syncing = False
        self._sync_after = None
        self._pipeline_after = None
        self._pending_tree = False
        self._stage = None
        self._pipeline_notice = None
        self.report_path = None
        # Set by the app: (report path, replace=) -> True once it is loading.
        self.on_verify_report = None
        self._export_result = None
        self._report_inputs = ()
        self._selection = {}
        self._loading = False
        self._destroying = False
        self._suppress_selection = False
        self._selection_after = None
        self.status = tk.StringVar(
            value="Choose this project's files, then Run workflow."
        )
        self.selection_text = tk.StringVar(
            value="Select a part; switching tabs keeps it selected."
        )
        self.tabs = ttk.Notebook(self)
        self.tabs.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        self.material = MaterialBomTab(
            self.tabs, on_change=lambda: self.changed("material")
        )
        self.parts = PartDiscoveryTab(
            self.tabs,
            material_tab=self.material,
            on_compare=self.compare_tree,
            on_change=lambda edited: self.changed(
                "tree" if edited else "render"
            ),
            search_pdfs=False,
        )
        self.parts.pdf_discovery_only = True
        self.parts.show_more_pdfs.set(False)
        self.pdfs = BomPdfTab(
            self.tabs,
            bom_path=self.material.bom_path,
            panel_path=self.parts.panel_path,
            roots=self.parts.roots,
            outline_path=self.parts.outline_path,
            outline_page=self.parts.outline_page,
            material_tab=self.material,
            part_tree_provider=lambda: self.parts.tree_data,
            on_compare=lambda *_: self.compare(),
            on_change=lambda: self.changed("pdfs"),
            on_partial=self.refresh_measurements,
            pdf_discovery_only=True,
            on_load=self.loaded,
            is_comparing=lambda: self.material.running or self.parts.running,
        )
        self.pdfs.on_report_ready = self._report_ready
        for frame, label in (
            (self.material, "1. Material & BOM"),
            (self.pdfs, "2. Parts & PDFs"),
        ):
            self.tabs.add(frame, text=label)
        self._project_controls()
        # Shared inputs are entered once above the workflow views.
        for frame, rows in (
            (self.material, (0, 1)),
            (self.parts, (0, 1, 3)),
            (self.pdfs, (0, 1, 2, 3)),
        ):
            for row in rows:
                for widget in frame.grid_slaves(row=row):
                    widget.grid_remove()
        self._add_links()
        self.parts.build_button.configure(command=self.build_parts)
        for widget in self.parts.build_button.master.winfo_children():
            if isinstance(widget, ttk.Button) and widget.cget("text") == "Compare confirmed":
                widget.pack_forget()
        self.pdfs.load_button.configure(command=self.load, text="Load project")
        self.pdfs.load_button.pack_forget()
        for widget in self.pdfs.search_button.master.winfo_children():
            if isinstance(widget, ttk.Button) and widget.cget('text') == 'Save inventory':
                widget.pack_forget()
        self._declutter_steps()
        for tree in (self.material.table, self.parts.tree, self.pdfs.tree):
            tree.configure(style='Discovery.Treeview')
        for button in (self.parts.build_button, self.pdfs.search_button, *self.pdfs.review_buttons):
            button.configure(style='Discovery.TButton')
        # The lightweight finder is replaced by this project's shared PDF search.
        self.material._open_finder = lambda: self.find_pdfs()
        for child in self.material.grid_slaves(row=2)[0].winfo_children():
            if (
                isinstance(child, ttk.Button)
                and child.cget("text") == "Find BOM Reference PDFs"
            ):
                child.configure(text="Find part PDFs", command=self.find_pdfs)
        self.material.table.bind(
            "<<TreeviewSelect>>", self.material_selected, add="+"
        )
        self.parts.tree.bind("<<TreeviewSelect>>", self.tree_selected, add="+")
        self.pdfs.tree.bind("<<TreeviewSelect>>", self.pdf_selected, add="+")
        self.tabs.bind(
            "<<NotebookTabChanged>>", lambda _: self.focus_selection()
        )
        self._traces = []
        self._input_state = self.input_state()
        for name, variable in (
            ("material", self.material.material_path),
            ("material", self.material.pages),
            ("bom", self.material.bom_path),
            ("outline", self.parts.outline_path),
            ("outline", self.parts.outline_page),
            ("panel", self.parts.panel_path),
            ("layout", self.parts.layout_path),
        ):
            token = variable.trace_add(
                "write", lambda *_, key=name: self.inputs_changed(key)
            )
            self._traces.append((variable, token))
        self.bind("<Destroy>", self.destroyed, add="+")

    def _project_controls(self):
        toolbar = ttk.Frame(self)
        toolbar.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.run_button = ttk.Button(
            toolbar,
            text="Run workflow",
            command=self.run,
            style='Accent.TButton',
        )
        self.run_button.pack(side="left")
        ttk.Button(toolbar, text="Cancel", command=self.cancel).pack(
            side="left", padx=5
        )
        project_button = ttk.Menubutton(toolbar, text="Project")
        self.project_menu = tk.Menu(project_button, tearoff=False)
        for label, command in (
            ("Load project…", self.load),
            ("Save project", self.save),
            ("Import All Parts PDF…", self.import_report),
            (None, None),
            ("Read outline only", self.build_parts),
        ):
            if label is None:
                self.project_menu.add_separator()
            else:
                self.project_menu.add_command(label=label, command=command)
        project_button.configure(menu=self.project_menu)
        project_button.pack(side="left", padx=5)
        self.show_files = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            toolbar,
            text="Show project files",
            variable=self.show_files,
            command=self.toggle_files,
        ).pack(side="left", padx=10)
        report_status = ttk.Frame(toolbar)
        report_status.pack(
            side='bottom', fill='x', pady=(8, 0), before=self.run_button
        )
        self.open_report_button = ttk.Button(
            toolbar,
            text='Open last report',
            command=self.open_report,
            state='disabled',
        )
        self.open_report_button.pack(side='right', padx=(8, 0))
        self.verify_button = ttk.Button(
            toolbar,
            text='Verify parts',
            command=self.verify_report,
            state='disabled',
        )
        self.verify_button.pack(side='right', padx=(8, 0))
        self.export_report_button = ttk.Button(
            toolbar,
            text='Export All Parts PDF',
            command=self.export_report,
            state='disabled',
        )
        self.export_report_button.pack(side='right', padx=(8, 0))
        self.status_label = ttk.Label(
            report_status,
            textvariable=self.status,
            wraplength=510,
            style='Discovery.Muted.TLabel',
        )
        self.status_label.pack(side='left', fill='x', expand=True)
        self.files = ttk.LabelFrame(self, text='Project files', padding=(12, 8))
        self.files.grid(row=2, column=0, sticky="ew", pady=(0, 5))
        self.files.columnconfigure(1, weight=1)
        for row, label, variable, suffix in (
            (0, "Material list PDF", self.material.material_path, "pdf"),
            (
                1,
                "BOM PDFs (electrical / mechanical)",
                self.material.bom_path,
                "pdf",
            ),
            (2, "Outline PDF", self.parts.outline_path, "pdf"),
        ):
            ttk.Label(self.files, text=label).grid(
                row=row, column=0, sticky="w"
            )
            if variable is self.material.bom_path:
                self.bom_files = BomFilesEditor(self.files, variable)
                self.bom_files.grid(
                    row=row, column=1, columnspan=2, sticky='ew', padx=5, pady=1
                )
                continue
            ttk.Entry(self.files, textvariable=variable).grid(
                row=row, column=1, sticky="ew", padx=5, pady=1
            )
            ttk.Button(
                self.files,
                text="Browse",
                command=lambda v=variable, s=suffix: self.browse(v, s),
            ).grid(row=row, column=2, padx=4)
        ttk.Label(self.files, text="Material pages").grid(row=0, column=3)
        ttk.Entry(self.files, textvariable=self.material.pages, width=8).grid(
            row=0, column=4, padx=5
        )
        ttk.Label(self.files, text="Label page").grid(row=2, column=3)
        ttk.Entry(
            self.files, textvariable=self.parts.outline_page, width=8
        ).grid(row=2, column=4, padx=5)
        self.show_folders = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self.files,
            text="PDF search folders",
            variable=self.show_folders,
            command=self.toggle_folders,
        ).grid(row=3, column=3, columnspan=2)
        self.folders = SearchFolderEditor(self.files, self.parts.roots)
        self.folders.grid(row=4, column=0, columnspan=5, sticky="ew", pady=5)
        self.folders.grid_remove()

    def _add_links(self):
        footer = ttk.Frame(self)
        footer.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(
            footer, textvariable=self.selection_text, wraplength=700, style='Discovery.Muted.TLabel'
        ).pack(side="left", fill="x", expand=True)

    def _declutter_steps(self):
        """Hide controls the step views repeat; keep rare PDF actions one click away."""
        # Material pages is entered once under Project files; the top Cancel stops every step.
        toolbar = self.material.compare_button.master
        for widget in toolbar.winfo_children():
            if widget is self.material.cancel_button or (
                isinstance(widget, ttk.Label) and widget.cget('text') == 'Material pages'
            ) or (
                isinstance(widget, ttk.Entry)
                and str(widget.cget('textvariable')) == str(self.material.pages)
            ):
                widget.pack_forget()
        pdfs = self.pdfs
        # Refresh folders stays: the folder index never expires, so it is the only way to see new PDFs.
        for widget in (
            pdfs.online_button,
            pdfs.attach_online_button,
            pdfs.tag_map_button,
            pdfs.catalogue_button,
        ):
            widget.pack_forget()
        # Kind filter: the label and its drop-down.
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        kind = next(
            w for w in descendants(pdfs)
            if isinstance(w, ttk.Label) and w.cget('text') == 'Kind'
        )
        siblings = kind.master.pack_slaves()
        kind.pack_forget()
        siblings[siblings.index(kind) + 1].pack_forget()
        pdfs.index_status_label.pack_forget()
        pdfs.index_status_label.configure(style='Discovery.Muted.TLabel', wraplength=260)
        pdfs.index_status_label.pack(side='right', padx=(8, 0))

    def toggle_files(self):
        self.files.grid() if self.show_files.get() else self.files.grid_remove()

    def toggle_folders(self):
        self.folders.grid() if self.show_folders.get() else self.folders.grid_remove()

    def browse(self, variable, suffix):
        value = filedialog.askopenfilename(
            parent=self, filetypes=((suffix.upper(), f"*.{suffix}"),)
        )
        if value:
            variable.set(value)
            if (
                variable is self.material.material_path
                and not self.parts.outline_path.get().strip()
            ):
                self.parts.outline_path.set(value)

    def changed(self, source):
        if (
            self._syncing
            or self._loading
            or self._destroying
            or getattr(self.pdfs, "_loading_inventory", False)
        ):
            return
        self._pending_tree |= source == "tree"
        if self._sync_after is None:
            self._sync_after = self.after_idle(self.sync)

    def sync(self):
        self._sync_after = None
        if self._destroying:
            return
        self._syncing = True
        self.suppress_selection()
        try:
            project, report, tree = (
                self.pdfs.project,
                self.material.report,
                self.parts.tree_data,
            )
            if project and source_key(project["bom"]["path"]) == source_key(
                self.material.bom_path.get().strip()
            ):
                if report_matches(project, report):
                    project["material_report"] = deepcopy(report)
                elif "material_report" in project:
                    project.pop("material_report")
                local = project.get("outline_organization", {}).get("tree")
                if (self._pending_tree or not local) and tree_matches(
                    project, tree, report
                ):
                    if local is not tree:
                        self.pdfs.project = project = attach_outline_tree(
                            project, tree
                        )
                        local = project["outline_organization"]["tree"]
                    connect_tree(project, local, from_tree=self._pending_tree)
                if local and tree_matches(project, local, report):
                    connect_tree(project, local)
                    self.parts.tree_data = local
                    self.parts._populate()
                    if not self.parts.panel_details:
                        self.parts.panel_details = sorted(
                            {
                                name
                                for item in project["items"]
                                for check in item.get(
                                    "candidate_comparisons", []
                                )
                                for name in check.get("comparison", {}).get(
                                    "results", {}
                                )
                            }
                        )
                        self.parts.detail_menu.configure(
                            values=self.parts.panel_details
                        )
                if report_matches(project, report):
                    classification_changed = False
                    for result in report["results"]:
                        index = item_index(project, result.get("bom"))
                        if index is not None:
                            classification_changed |= (
                                result.get("classification")
                                != project["items"][index]["classification"]
                            )
                            result["classification"] = deepcopy(
                                project["items"][index]["classification"]
                            )
                    if classification_changed:
                        self.material._populate()
                self.pdfs._populate()
            self._selection_text()
            self._progress_text()
            self._update_export_button()
        except (ValueError, KeyError, TypeError) as error:
            self.status.set(f"Connection needs review: {error}")
        finally:
            self._pending_tree = False
            self._syncing = False

    def refresh_measurements(self, indexes):
        if (
            self._syncing
            or self._loading
            or self._destroying
            or self._pending_tree
        ):
            return
        self._syncing = True
        try:
            project = self.pdfs.project
            tree = project.get("outline_organization", {}).get("tree")
            if tree and tree_matches(project, tree, self.material.report):
                connect_tree(project, tree)
                self.parts.tree_data = tree
                self._progress_text()
        finally:
            self._syncing = False

    def input_state(self):
        return {
            "material": (
                source_key(self.material.material_path.get().strip()),
                self.material.pages.get().strip(),
            ),
            "bom": source_key(self.material.bom_path.get().strip()),
            "outline": (
                source_key(self.parts.outline_path.get().strip()),
                self.parts.outline_page.get().strip(),
            ),
            "panel": source_key(self.parts.panel_path.get().strip()),
            "layout": source_key(self.parts.layout_path.get().strip()),
        }

    def inputs_changed(self, kind):
        if (
            self._loading
            or self._destroying
            or getattr(self.pdfs, "_loading_inventory", False)
        ):
            return
        current = self.input_state()
        if self._input_state.get(kind) == current[kind]:
            return
        self._input_state = current
        self._export_result = None
        if self._stage:
            self.cancel()
            self.status.set(
                "Project inputs changed. Run the workflow again for the selected files."
            )
        self._selection = {}
        if kind in {"material", "bom", "outline", "panel", "layout"}:
            self.parts.cancel.set()
            self.parts.tree_data = None
            self.parts.panel_details = []
            self.parts._clear_tree()
            self.pdfs._saved_outline_tree = None
            if self.pdfs.project:
                self.pdfs.project.pop("outline_organization", None)
                self.pdfs.project.pop("material_report", None)
        if kind in {"material", "bom"}:
            self.material.cancel_event.set()
            self.material.report = None
            self.material._populate()
        if (
            kind == "bom"
            and self.pdfs.project
            and source_key(self.pdfs.project["bom"]["path"])
            != source_key(self.material.bom_path.get().strip())
        ):
            self.pdfs.cancel.set()
            self.pdfs.project = None
            self.pdfs._populate()
        if kind in {"material", "outline", "panel", "layout"}:
            self.pdfs._outline_attempt_key = None
        self.changed("inputs")

    def _progress_text(self):
        if self._stage:
            return
        if self.material.running:
            self.status.set("Comparing material list with BOM…")
        elif self.parts.running:
            self.status.set("Building outline parts…")
        elif self.pdfs.running:
            self.status.set("Finding part PDFs…")
        elif self._pipeline_notice:
            self.status.set(self._pipeline_notice)
        elif self.pdfs.project:
            project = self.pdfs.project
            items = [item for item in project['items'] if item['required']]
            available = sum(
                discovery_status(item) == 'PDF available' for item in items
            )
            unlinked = sum(
                'Unlinked items'
                in self.pdfs._item_issue_flags.get(item['id'], set())
                for item in items
            )
            self.status.set(
                f"PDFs: {available}/{len(items)} available; {len(items) - available} need review. "
                f"{unlinked} unlinked items; {len(project.get('source_issues', []))} source issues. "
                "Check measurements in Verification."
                if items else "No BOM items requiring PDFs are loaded."
            )

    def set_selection(self, *, item=None, material=None, node=None, pdf=""):
        if self._syncing or self._suppress_selection:
            return
        self._selection = {
            "item": item,
            "material": material,
            "node": node,
            "pdf": pdf,
        }
        self._selection_text()

    def _selection_text(self):
        index = self._selection.get("item")
        project = self.pdfs.project
        if project and index is not None and index < len(project["items"]):
            bom = project["items"][index]["bom"]
            self.selection_text.set(
                f"{bom['location'] or 'Device unlinked'} → BOM item {bom['item']} → {bom['part_number']}"
                + (
                    f" → {Path(self._selection['pdf']).name}"
                    if self._selection.get("pdf")
                    else ""
                )
            )
        elif (
            self._selection.get("material") is not None and self.material.report
        ):
            row = self.material.report["results"][self._selection["material"]]
            self.selection_text.set(
                f"{row['material']['device']}: {row['status']} — {row['reason']}"
            )
        else:
            self.selection_text.set(
                "Select a part; switching tabs keeps it selected."
            )

    def material_selected(self, _event=None):
        if self.tabs.select() != str(self.material):
            return
        selection = self.material.table.selection()
        index = (
            self.material.visible_results.get(selection[0])
            if selection
            else None
        )
        if index is not None and self.material.report:
            self.set_selection(
                material=index,
                item=item_index(
                    self.pdfs.project,
                    self.material.report["results"][index].get("bom"),
                ),
            )

    def tree_selected(self, _event=None):
        if self.tabs.select() != str(self.parts):
            return
        selected = self.parts._selection()
        if selected:
            _, node, candidate, pdf = selected
            self.set_selection(
                node=node["tag"],
                material=candidate["result_index"] if candidate else None,
                item=item_index(self.pdfs.project, candidate.get("bom"))
                if candidate
                else None,
                pdf=pdf["path"] if pdf else "",
            )

    def pdf_selected(self, _event=None):
        if self.tabs.select() != str(self.pdfs):
            return
        selection = self.pdfs.tree.selection()
        row = selection[0] if selection else None
        location = self.pdfs._selection_location()
        if location:
            index, pdf_index = location
            material = None
            if report_matches(self.pdfs.project, self.material.report):
                material = next(
                    (
                        i
                        for i, r in enumerate(self.material.report["results"])
                        if item_index(self.pdfs.project, r.get("bom")) == index
                    ),
                    None,
                )
            item = self.pdfs.project["items"][index]
            self.set_selection(
                item=index,
                material=material,
                node=self.pdfs.row_nodes.get(row),
                pdf=item["candidates"][pdf_index]["path"]
                if pdf_index is not None
                else "",
            )
        elif row in self.pdfs.row_nodes:
            self.set_selection(node=self.pdfs.row_nodes[row])

    def navigate(self, frame):
        if frame is self.parts:
            frame = self.pdfs
        self.tabs.select(frame)
        self.focus_selection()

    def suppress_selection(self):
        self._suppress_selection = True
        if self._selection_after is not None:
            self.after_cancel(self._selection_after)
        self._selection_after = self.after_idle(self.release_selection)

    def release_selection(self):
        self._selection_after = None
        self._suppress_selection = False

    def focus_selection(self):
        if not self._selection:
            return
        frame = self.tabs.nametowidget(self.tabs.select())
        target = None
        self._syncing = True
        self.suppress_selection()
        try:
            if (
                frame is self.material
                and self._selection.get("material") is not None
            ):
                self.material.issues_only.set(False)
                self.material.search_query.set("")
                self.material.part_type_filter.set("All")
                self.material._populate()
                target = next(
                    (
                        r
                        for r, i in self.material.visible_results.items()
                        if i == self._selection["material"]
                    ),
                    None,
                )
                table = self.material.table
            elif frame is self.parts and self.parts.tree_data:
                self.parts.search_text.set("")
                self.parts.part_type_filter.set("All")
                self.parts._populate()
                candidates = []
                for row, (kind, ni, ci, pi) in self.parts.tree_items.items():
                    node = self.parts.tree_data["nodes"][ni]
                    candidate = (
                        node["candidates"][ci] if ci is not None else None
                    )
                    exact_part = candidate and (
                        (
                            self._selection.get("material") is not None
                            and candidate["result_index"]
                            == self._selection["material"]
                        )
                        or (
                            self._selection.get("item") is not None
                            and item_index(
                                self.pdfs.project, candidate.get("bom")
                            )
                            == self._selection["item"]
                        )
                    )
                    if exact_part or (
                        self._selection.get("node") == node["tag"]
                        and ci is None
                    ):
                        score = 2 if ci is not None and pi is None else 1
                        if pi is not None and source_key(
                            candidate["pdf_candidates"][pi]["path"]
                        ) == source_key(self._selection.get("pdf")):
                            score = 3
                        candidates.append((score, row))
                target = max(candidates, default=(0, None))[1]
                table = self.parts.tree
            elif frame is self.pdfs and self.pdfs.project:
                for variable, value in ((self.pdfs.search, ''),
                                        (self.pdfs.part_type, 'All'),
                                        (self.pdfs.issue_filter, 'All')):
                    if variable.get() != value:
                        variable.set(value)
                self.pdfs._switch_filter = None
                target_pdf = self._selection.get("pdf")
                if target_pdf and not any(
                    pi is not None
                    and source_key(self.pdfs.project["items"][index]["candidates"][pi]["path"]) == source_key(target_pdf)
                    for index, pi in self.pdfs.locations.values()
                ):
                    self.pdfs.show_more_pdfs.set(True)
                self.pdfs._populate()
                choices = []
                for row, (index, pi) in self.pdfs.locations.items():
                    if index != self._selection.get("item"):
                        continue
                    score = 2 if pi is None else 1
                    if pi is not None and source_key(
                        self.pdfs.project["items"][index]["candidates"][pi][
                            "path"
                        ]
                    ) == source_key(self._selection.get("pdf")):
                        score = 3
                    choices.append((score, row))
                target = max(choices, default=(0, None))[1]
                if target is None and self._selection.get("node"):
                    target = next(
                        (
                            r
                            for r, n in self.pdfs.row_nodes.items()
                            if n == self._selection["node"]
                        ),
                        None,
                    )
                table = self.pdfs.tree
            if target:
                parent = table.parent(target)
                while parent:
                    table.item(parent, open=True)
                    parent = table.parent(parent)
                table.selection_set(target)
                table.focus(target)
                table.see(target)
            elif frame in {self.material, self.parts, self.pdfs}:
                self.selection_text.set(
                    "This part has no link in this step yet. Run the workflow or review its association."
                )
        finally:
            self._syncing = False

    def build_parts(self):
        self.navigate(self.parts)
        self.parts._start()

    def find_pdfs(self):
        self.navigate(self.pdfs)
        self.pdfs._find()

    def compare_tree(self, *_):
        self.sync()
        self.compare()

    def compare(self):
        self.status.set("Open the part PDFs, then verify measurements in the Verification tab.")
        self.navigate(self.pdfs)

    def run(self):
        window = getattr(self.pdfs, '_all_parts_window', None)
        if self._stage or any(
            t.running for t in (self.material, self.parts, self.pdfs)
        ) or (window is not None and window.winfo_exists() and window.running):
            self.status.set(
                "A step is running. Wait for it to finish or cancel it."
            )
            return
        self._pipeline_notice = None
        try:
            refresh_bom(self.material.bom_path)
        except (OSError, ValueError, RuntimeError) as error:
            self.status.set(str(error))
            self.show_files.set(True)
            self.toggle_files()
            return
        if not self.parts.outline_path.get().strip():
            self.parts.outline_path.set(
                self.material.material_path.get().strip()
            )
        if not all(
            Path(v).is_file()
            for v in (
                self.material.material_path.get().strip(),
                self.material.bom_path.get().strip(),
                self.parts.outline_path.get().strip(),
            )
        ) or not parse_search_folders(self.parts.roots.get()):
            self.show_files.set(True)
            self.toggle_files()
            self.status.set(
                "Choose the material list, actual BOM, outline and PDF search folders first."
            )
            return
        self._stage = "material"
        self.status.set("Step 1/4: compare material list with BOM…")
        self.material._start()
        self._pipeline_after = self.after(100, self.pipeline)

    def pipeline(self):
        self._pipeline_after = None
        if not self._stage or self._destroying:
            return
        if self._stage == "material" and not self.material.running:
            if not self.material.report:
                self.stop_pipeline(
                    "Material comparison needs attention. Check step 1."
                )
                return
            self._stage = "tree"
            self.status.set("Step 2/4: build parts from outline…")
            self.parts._start()
        elif self._stage == "tree" and not self.parts.running:
            if not self.parts.tree_data:
                self.stop_pipeline(
                    "Outline parts need attention. Check Parts & PDFs."
                )
                return
            self._stage = "pdfs"
            self.status.set("Step 3/4: prepare outline parts, NP components first…")
            self.pdfs.auto_compare.set(False)
            self.pdfs._find(defer_pdf_search=True)
        elif self._stage == "pdfs" and not self.pdfs.running:
            if not report_matches(self.pdfs.project, self.material.report):
                self.stop_pipeline(
                    "PDF search needs attention. Check Parts & PDFs."
                )
                return
            self.sync()
            pending = self.pdfs._maybe_organize()
            if not pending and not self.pdfs.running:
                window = self.pdfs._all_parts()
                if window is None:
                    self.stop_pipeline(
                        'All Parts report needs attention. Check the selected sources.'
                    )
                    return
                self._stage = 'report'
                self.status.set('Step 4/4: generate the linked All Parts PDF…')
                window._search(report=True)
        elif self._stage == 'report':
            window = getattr(self.pdfs, '_all_parts_window', None)
            if window is None or not window.winfo_exists():
                self.stop_pipeline(
                    'All Parts report was closed. Run the workflow again to generate it.'
                )
                return
            if not window.running:
                if not window.operation_ok:
                    self.stop_pipeline(
                        'All Parts report was not generated. '
                        + window.status.get()
                    )
                    return
                self._stage = None
                self.sync()
                self.navigate(self.pdfs)
                self.show_files.set(False)
                self.toggle_files()
                self._remember_report(window.report_path, window.result)
                self.stop_pipeline(
                    'All Parts PDF ready for manual verification: '
                    + self.report_path
                )
                if not self.verify_report(replace=False):
                    self.open_report()
                return
        self._pipeline_after = self.after(150, self.pipeline)

    def stop_pipeline(self, text):
        self._stage = None
        self._pipeline_notice = text
        self.status.set(text)

    def open_report(self):
        if self.report_path:
            open_pdf(self.report_path, self)

    def verify_report(self, *, replace=True):
        if not self.report_path or self.on_verify_report is None:
            return False
        if self.on_verify_report(self.report_path, replace=replace):
            return True
        self.status.set(
            'Parts not sent: Verification is busy, has results or has no panel '
            'DXF. Save your work there, then click Verify parts.'
        )
        return False

    def _remember_report(self, path, result):
        self.report_path = path
        self._report_inputs = tuple(
            dict.fromkeys(
                [source['path'] for source in result['sources']]
                + [
                    variable.get()
                    for variable in (
                        self.material.material_path,
                        self.material.bom_path,
                        self.parts.outline_path,
                        self.parts.panel_path,
                        self.parts.layout_path,
                    )
                    if variable.get()
                ]
                + [
                    path
                    for record in result['records']
                    for candidate in record['candidates']
                    for path in (
                        candidate['path'],
                        candidate.get('original_path'),
                    )
                    if path
                ]
            )
        )
        self.open_report_button.configure(state='normal')
        self.verify_button.configure(state='normal')
        self.export_report_button.configure(state='normal')

    def _update_export_button(self):
        window = getattr(self.pdfs, '_all_parts_window', None)
        busy = self._stage or any(
            t.running for t in (self.material, self.parts, self.pdfs)
        )
        busy = busy or (
            window is not None and window.winfo_exists() and window.running
        )
        available = self.report_path or (
            not busy
            and (self._export_result or (self.pdfs.project or {}).get('items'))
        )
        self.export_report_button.configure(
            state='normal' if available else 'disabled'
        )

    def _report_ready(self, window):
        if window.operation_ok:
            self._export_result = window.result
            self.report_path = window.report_path
            for button in (self.open_report_button, self.verify_button):
                button.configure(
                    state='normal' if self.report_path else 'disabled'
                )
            if window.report_path:
                self._remember_report(window.report_path, window.result)
                if not self._stage:
                    self._pipeline_notice = (
                        'All Parts PDF ready: ' + window.report_path
                    )
                    self.status.set(self._pipeline_notice)
        self._update_export_button()

    def export_report(self):
        window = None
        if not self.report_path:
            existing = getattr(self.pdfs, '_all_parts_window', None)
            if (
                self._stage
                or any(
                    t.running for t in (self.material, self.parts, self.pdfs)
                )
                or (
                    existing is not None
                    and existing.winfo_exists()
                    and existing.running
                )
            ):
                self.status.set(
                    'Finish or cancel the current operation before exporting.'
                )
                return
            if not self._export_result and not self.pdfs.project:
                self.status.set(
                    'Find part PDFs, load a project, or import an All Parts PDF first.'
                )
                return
            window = (
                existing
                if self._export_result
                and existing is not None
                and existing.winfo_exists()
                else self.pdfs._all_parts()
            )
            if window is None:
                return
            try:
                if self._export_result:
                    window.result = deepcopy(self._export_result)
                else:
                    from comparison.all_parts import collect_parts
                    from input.pdf_dimensions import file_digest
                    from all_parts_ui import json_row

                    project = self.pdfs.project
                    if (
                        file_digest(project['bom']['path'])
                        != project['bom']['sha256']
                    ):
                        raise ValueError(
                            'The BOM changed; find part PDFs again before exporting.'
                        )
                    material = (
                        project.get('material_report') or window.material_report
                    )
                    result = collect_parts(
                        window.bom_path,
                        material_report=material,
                        parts_lists=window.parts_lists,
                    )
                    result['report_roots'] = parse_search_folders(self.pdfs.roots.get())
                    by_row = {
                        json_row(item['bom']): item for item in project['items']
                    }
                    by_part = {}
                    for item in project['items']:
                        by_part.setdefault(
                            item['bom']['part_number'], []
                        ).append(item)
                    outline = iter((material or {}).get('results', []))
                    for record in result['records']:
                        item = by_row.get(json_row(record['bom']))
                        candidates = (item or {}).get('candidates', [])
                        if record['origin'] == 'Outline material list':
                            candidates = next(outline).get('pdf_candidates', [])
                        if not candidates and record['bom']['part_number']:
                            matching = by_part.get(
                                record['bom']['part_number'], []
                            )
                            if len(matching) == 1:
                                candidates = matching[0]['candidates']
                        record['candidates'] = deepcopy(candidates)
                    # Same outline scoping as Run workflow, after the
                    # material rows have taken their PDFs in order.
                    from comparison.all_parts import scope_outline_parts

                    scope_outline_parts(result, project)
                    result['report_title'] = 'All Parts'
                    result['outline_nodes'] = deepcopy(
                        project.get('outline_organization', {})
                        .get('tree', {})
                        .get('nodes', [])
                    )
                    window.result = result
                window._populate()
                self._export_result = window.result
            except (OSError, ValueError, RuntimeError) as error:
                messagebox.showerror(
                    'Cannot export All Parts PDF', str(error), parent=self
                )
                return
        source = Path(self.report_path) if self.report_path else None
        current = self.input_state()
        protected = (
            *self._report_inputs,
            current['material'][0],
            current['bom'],
            current['outline'][0],
            current['panel'],
            current['layout'],
            *(
                [s['path'] for s in window.result['sources']]
                + [
                    c['path']
                    for r in window.result['records']
                    for c in r['candidates']
                ]
                if window is not None
                else []
            ),
        )
        path = filedialog.asksaveasfilename(
            parent=self,
            title='Export the completed All Parts report',
            defaultextension='.pdf',
            initialfile=source.name if source else 'All Parts.pdf',
            filetypes=[('All Parts PDF', '*.pdf')],
        )
        if not path:
            return
        try:
            target = Path(path)
            if target.suffix.lower() != '.pdf':
                raise ValueError('Choose a PDF output file.')
            resolved = target.resolve()
            if any(
                resolved == Path(original).resolve()
                for original in protected
                if original
            ):
                raise ValueError(
                    'Choose an output separate from the source and part PDFs.'
                )
            if window is not None:
                window._start(
                    'export',
                    dict(result=deepcopy(window.result), target=str(target)),
                )
                self._update_export_button()
                return
            data = source.read_bytes()
            if resolved != source.resolve():
                atomic_write(target, lambda stream: stream.write(data))
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror(
                'Cannot export All Parts PDF', str(error), parent=self
            )
            return
        message = 'Saved All Parts PDF: ' + str(target)
        if not self._stage:
            self._pipeline_notice = message
            self.status.set(message)

    def cancel(self):
        self.material.cancel_event.set()
        self.parts.cancel.set()
        self.pdfs.cancel.set()
        window = getattr(self.pdfs, '_all_parts_window', None)
        if window is not None and window.winfo_exists():
            window.cancel.set()
        self.pdfs._manual_auto = False
        self.pdfs._restart_auto = False
        for name in ("_auto_after", "_outline_after"):
            token = getattr(self.pdfs, name)
            if token is not None:
                self.pdfs.after_cancel(token)
                setattr(self.pdfs, name, None)
        if self.pdfs.project:
            self.pdfs._auto_attempt_key = comparison_request_key(
                self.pdfs.project, self.parts.panel_path.get()
            )
            try:
                self.pdfs._outline_attempt_key = self.pdfs._organization_key(
                    self.pdfs._organization_arguments()
                )
            except (ValueError, TypeError):
                pass
        if self._pipeline_after is not None:
            self.after_cancel(self._pipeline_after)
            self._pipeline_after = None
        self.stop_pipeline(
            "Canceled. Completed PDF searches and reviews are retained."
        )

    def save(self):
        self.sync()
        if not self.pdfs.project:
            self.status.set(
                "Find part PDFs to create this project's inventory before saving."
            )
            return
        self.pdfs._save()

    def load(self):
        window = getattr(self.pdfs, '_all_parts_window', None)
        if any(t.running for t in (self.material, self.parts, self.pdfs)) or (window is not None and window.winfo_exists() and window.running):
            self.status.set(
                "Wait for the current step or cancel it before loading another project."
            )
            return
        # Traces fired during load must not discard the incoming project.
        self._loading = True
        try:
            self.pdfs._load()
        finally:
            self._loading = False
            self._input_state = self.input_state()
        self.changed("pdfs")

    def import_report(self):
        from all_parts_ui import AllPartsWindow

        window = getattr(self.pdfs, '_all_parts_window', None)
        if self._stage or any(t.running for t in (self.material, self.parts, self.pdfs)) or (window is not None and window.winfo_exists() and window.running):
            self.status.set('Finish or cancel the current operation before importing a report.')
            return
        if window is not None and window.winfo_exists():
            window.destroy()
        window = self.pdfs._all_parts_window = AllPartsWindow(self.pdfs, bom_path='', roots=[])
        window._buttons()
        window._import()

    def loaded(self, project):
        self.show_files.set(False)
        self.toggle_files()
        tree = project.get("outline_organization", {}).get("tree")
        report = project.get("material_report")
        self._selection = {}
        self.material.report = (
            report if report_matches(project, report) else None
        )
        source = (
            (report or {}).get("material_list")
            or (tree or {}).get("material_list")
            or {}
        )
        self.material.material_path.set(source.get("path", ""))
        self.material.pages.set(",".join(map(str, source.get("pages") or [1])))
        self.material.search_query.set("")
        self.material.part_type_filter.set("All")
        self.material._populate()
        self.parts.layout_path.set("")
        self.parts.detail_choice.set("")
        self.parts.equipment_choice.set("")
        self.parts.panel_sha256 = None
        self.parts.tree_data = (
            tree if tree_matches(project, tree, self.material.report) else None
        )
        self.parts.panel_details = []
        self.parts._clear_tree()
        self.parts.search_text.set("")
        self.parts.part_type_filter.set("All")

    def destroyed(self, event):
        if event.widget is not self:
            return
        self._destroying = True
        self.material.cancel_event.set()
        self.parts.cancel.set()
        self.pdfs.cancel.set()
        window = getattr(self.pdfs, '_all_parts_window', None)
        if window is not None and window.winfo_exists():
            window.cancel.set()
        for token in (
            self._sync_after,
            self._pipeline_after,
            self._selection_after,
        ):
            if token is not None:
                self.after_cancel(token)
        for variable, token in self._traces:
            variable.trace_remove("write", token)
