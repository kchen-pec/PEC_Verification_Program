"""Review outline labels, part candidates, PDFs, and cutout handoff."""

import json
from collections import Counter
import ntpath
from copy import deepcopy
from pathlib import Path
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from comparison.part_discovery import (
    DEVICE_CALLOUT_PATTERN,
    build_part_tree,
    confirm_part_link,
    confirm_part_pdf,
    confirm_equipment_parent,
    device_identity_key,
    is_cs_tag,
    read_nameplates,
    ready_parts,
    refine_outline_locations,
    validate_layout_map,
)
from comparison.drawing_evidence import resolve_drawing_evidence
from comparison.bom_comparison_summary import source_key
from drawing_evidence_ui import DrawingEvidencePane
from search_folders_ui import SearchFolderEditor
from pdf_open_ui import model_pdf_path, open_pdf, open_clicked_model
from comparison.pdf_choices import (
    discovery_review,
    discovery_status,
    is_excluded_part,
    visible_pdf_choices,
    pdf_choice_label,
    pdf_display_name,
    simple_status,
)
from input.search_folders import format_search_folders, parse_search_folders
from grouping.details import extract_detail_measurements
from utils.worker_queue import WorkerQueue
from input.bom_lookup import DEFAULT_SEARCH_ROOTS, index_pdfs
from input.dxf import extract_dxf
from input.pdf_dimensions import file_digest
from comparison.part_classification import (
    PART_TYPES,
    ensure_tree_classifications,
    set_part_classification,
)


def node_matches_query(node, query):
    """Search a device tag directly before considering shared BOM locations."""
    query = query.strip().casefold()
    if not query:
        return True
    if DEVICE_CALLOUT_PATTERN.fullmatch(query.upper()):
        return (
            node.get("display_tag", node["tag"])
            .upper()
            .startswith(query.upper())
        )
    terms = [node.get("display_tag", node["tag"]), node["nameplate"]["text"]]
    for candidate in node["candidates"]:
        terms.extend(str(value) for value in candidate["material"].values())
        terms.extend(str(value) for value in (candidate["bom"] or {}).values())
    return query in " ".join(terms).casefold()


def visible_tree_nodes(tree, query, part_type="All"):
    """Keep the equipment ancestor when searching for one of its devices."""
    nodes = tree["nodes"]
    ensure_tree_classifications(tree)
    parents = {
        n["tag"]: i for i, n in enumerate(nodes) if n.get("kind") == "nameplate"
    }
    text_matches = {
        i for i, n in enumerate(nodes) if node_matches_query(n, query)
    }
    eligible = {
        i
        for i, n in enumerate(nodes)
        if (part_type == "All" or n["classification"]["category"] == part_type)
        and not is_excluded_part({"description": n["nameplate"]["text"]})
        and not (
            n.get("kind") == "device_part"
            and all(
                is_excluded_part(c["material"]) or is_excluded_part(c["bom"])
                for c in n["candidates"]
            )
        )
    }
    matches = text_matches & eligible
    for i, n in enumerate(nodes):
        parent = parents.get(n.get("parent_tag"))
        if parent is not None and parent in text_matches and i in eligible:
            matches.add(i)
    for i in list(matches):
        parent = parents.get(nodes[i].get("parent_tag"))
        if parent is not None and not is_excluded_part(
            {"description": nodes[parent]["nameplate"]["text"]}
        ):
            matches.add(parent)
    return [(i, n) for i, n in enumerate(nodes) if i in matches]


class PartDiscoveryTab(ttk.Frame):
    """Evidence tree with explicit part and PDF identity confirmation."""

    def __init__(
        self,
        parent,
        *,
        material_tab,
        on_compare,
        on_change=None,
        search_pdfs=True,
    ):
        super().__init__(parent, padding=8)
        self.material_tab = material_tab
        self.on_compare = on_compare
        self.on_change = on_change
        self.search_pdfs = search_pdfs
        self.columnconfigure(1, weight=1)
        self.rowconfigure(7, weight=1)
        self.outline_path = tk.StringVar()
        self.outline_page = tk.StringVar(value="1")
        self.panel_path = tk.StringVar()
        self.layout_path = tk.StringVar()
        self.roots = tk.StringVar(
            value=format_search_folders(DEFAULT_SEARCH_ROOTS)
        )
        self.search_text = tk.StringVar()
        self.detail_choice = tk.StringVar()
        self.equipment_choice = tk.StringVar()
        self.part_type_filter = tk.StringVar(value="All")
        self.part_type_choice = tk.StringVar(value="Review")
        self.show_more_pdfs = tk.BooleanVar(value=False)
        self.show_details = tk.BooleanVar(value=False)
        self.status = tk.StringVar(
            value="Compare the material list and BOM, then build the part tree."
        )
        self.tree_data = None
        self.panel_details = []
        self.panel_sha256 = None
        self.tree_items = {}
        self.events = WorkerQueue()
        self.cancel = threading.Event()
        self.running = False

        for row, label, variable, filetypes in (
            (0, "Outline PDF", self.outline_path, (("PDF", "*.pdf"),)),
            (1, "Panel DXF", self.panel_path, (("DXF", "*.dxf"),)),
            (
                2,
                "Reviewed layout map (optional)",
                self.layout_path,
                (("JSON", "*.json"),),
            ),
        ):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w")
            ttk.Entry(self, textvariable=variable).grid(
                row=row, column=1, sticky="ew", padx=6, pady=2
            )
            ttk.Button(
                self,
                text="Browse",
                command=lambda v=variable, t=filetypes: self._browse(v, t),
            ).grid(row=row, column=2, pady=2)
        self.layout_widgets = tuple(self.grid_slaves(row=2))
        ttk.Label(self, text="Outline page").grid(row=0, column=3, sticky="w")
        ttk.Entry(self, textvariable=self.outline_page, width=5).grid(
            row=0, column=4, sticky="w", padx=6
        )
        ttk.Label(self, text="PDF search folders").grid(
            row=3, column=0, sticky="w"
        )
        self.folder_editor = SearchFolderEditor(self, self.roots)
        self.folder_editor.grid(
            row=3, column=1, columnspan=4, sticky="ew", padx=6, pady=2
        )

        ttk.Label(self, text="Search tag or part").grid(
            row=4, column=0, sticky="w"
        )
        ttk.Entry(self, textvariable=self.search_text).grid(
            row=4, column=1, sticky="ew", padx=6, pady=2
        )
        type_filter_frame = ttk.Frame(self)
        type_filter_frame.grid(row=4, column=2, columnspan=3, sticky="w")
        ttk.Label(type_filter_frame, text="Part type").pack(side="left", padx=4)
        ttk.Combobox(
            type_filter_frame,
            textvariable=self.part_type_filter,
            values=("All", *PART_TYPES),
            state="readonly",
            width=12,
        ).pack(side="left")

        ttk.Checkbutton(
            type_filter_frame,
            text="Show more PDFs",
            variable=self.show_more_pdfs,
            command=self._populate,
        ).pack(side="left", padx=6)
        ttk.Checkbutton(
            type_filter_frame,
            text="Details / settings",
            variable=self.show_details,
            command=self._toggle_details,
        ).pack(side="left")

        toolbar = ttk.Frame(self)
        toolbar.grid(row=5, column=0, columnspan=5, sticky="ew", pady=5)
        self.build_button = ttk.Button(
            toolbar, text="Build parts", command=self._start
        )
        self.build_button.pack(side="left")
        self.cancel_button = ttk.Button(
            toolbar, text="Cancel", command=lambda: self.cancel.set(), state="disabled"
        )
        self.cancel_button.pack(side="left", padx=4)
        self.equipment_controls = equipment_controls = ttk.Frame(self)
        ttk.Label(equipment_controls, text="Panel detail").pack(
            side="left", padx=(0, 4)
        )
        self.detail_menu = ttk.Combobox(
            equipment_controls,
            textvariable=self.detail_choice,
            state="readonly",
            width=15,
        )
        self.detail_menu.pack(side="left")
        ttk.Button(
            equipment_controls,
            text="Confirm part link",
            command=self._confirm_link,
        ).pack(side="left", padx=4)
        ttk.Button(toolbar, text="Open PDF", command=self._open_pdf).pack(
            side="left", padx=4
        )
        ttk.Button(toolbar, text="Add PDF", command=self._add_pdf).pack(
            side="left", padx=4
        )
        ttk.Button(toolbar, text="Review PDF", command=self._confirm_pdf).pack(
            side="left", padx=4
        )
        ttk.Button(
            toolbar, text="Compare confirmed", command=self._compare
        ).pack(side="right")
        ttk.Button(toolbar, text="Save tree", command=self._save).pack(
            side="right", padx=4
        )

        equipment_controls.grid(
            row=6, column=0, columnspan=5, sticky="ew", pady=3
        )
        ttk.Label(equipment_controls, text="Equipment group").pack(side="left")
        self.equipment_menu = ttk.Combobox(
            equipment_controls,
            textvariable=self.equipment_choice,
            state="readonly",
            width=28,
        )
        self.equipment_menu.pack(side="left", padx=6)
        ttk.Button(
            equipment_controls,
            text="Confirm equipment",
            command=self._confirm_equipment,
        ).pack(side="left")
        ttk.Label(equipment_controls, text="Part type").pack(
            side="left", padx=(12, 4)
        )
        ttk.Combobox(
            equipment_controls,
            textvariable=self.part_type_choice,
            values=PART_TYPES,
            state="readonly",
            width=12,
        ).pack(side="left")
        ttk.Button(
            equipment_controls, text="Set type", command=self._set_part_type
        ).pack(side="left", padx=4)
        evidence_split = ttk.Panedwindow(self, orient="horizontal")
        evidence_split.grid(row=7, column=0, columnspan=5, sticky="nsew")
        frame = ttk.Frame(evidence_split, width=650)
        evidence_split.add(frame, weight=3)
        self.evidence = DrawingEvidencePane(evidence_split)
        evidence_split.add(self.evidence, weight=2)

        def place_evidence(event):
            if event.width > 100:
                evidence_split.sashpos(0, int(event.width * 0.54))
                evidence_split.unbind("<Configure>")

        evidence_split.bind("<Configure>", place_evidence)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            frame,
            columns=("status", "type", "detail", "device", "bom", "pdf"),
            show="tree headings",
            selectmode="browse",
        )
        for name, title, width in (
            ("#0", "Outline label / candidate", 270),
            ("status", "Status", 140),
            ("type", "Part type", 105),
            ("detail", "Cutout detail", 120),
            ("device", "Material device", 180),
            ("bom", "Actual BOM", 190),
            ("pdf", "PDF", 300),
        ):
            self.tree.heading(name, text=title)
            self.tree.column(name, width=width, anchor="w")
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", self._selected)
        self.tree.bind("<Double-1>", self._double_click)
        vertical = ttk.Scrollbar(
            frame, orient="vertical", command=self.tree.yview
        )
        vertical.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=vertical.set)
        horizontal = ttk.Scrollbar(
            frame, orient="horizontal", command=self.tree.xview
        )
        horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.configure(xscrollcommand=horizontal.set)
        ttk.Label(self, textvariable=self.status, wraplength=1100).grid(
            row=8, column=0, columnspan=5, sticky="w", pady=(5, 0)
        )
        self.details = tk.Text(self, height=7, wrap="word", state="disabled")
        self.details.grid(row=9, column=0, columnspan=5, sticky="ew")
        self.search_text.trace_add("write", lambda *_: self._populate())
        self.part_type_filter.trace_add("write", lambda *_: self._populate())
        self._toggle_details()

    def _toggle_details(self):
        detailed = self.show_details.get()
        self.tree.configure(
            displaycolumns=("status", "type", "detail", "device", "bom", "pdf")
            if detailed
            else ("status", "type")
        )
        self.tree.heading("#0", text="Equipment / part / PDF")
        if "check" in self.tree["columns"]:
            self.tree.configure(
                displaycolumns=(*self.tree["displaycolumns"], "check")
            )
        self.tree.heading("type", text="Kind")
        for widget in (
            self.equipment_controls,
            self.details,
            *self.layout_widgets,
        ):
            widget.grid() if detailed else widget.grid_remove()

    def _browse(self, variable, filetypes):
        path = filedialog.askopenfilename(parent=self, filetypes=filetypes)
        if path:
            variable.set(path)

    def _start(self):
        if self.running:
            return
        report = self.material_tab.report
        outline = Path(
            self.outline_path.get().strip()
            or self.material_tab.material_path.get().strip()
        )
        panel = (
            None
            if getattr(self, "pdf_discovery_only", False)
            else Path(self.panel_path.get().strip())
        )
        layout = self.layout_path.get().strip()
        if (
            report is None
            or not outline.is_file()
            or (panel is not None and not panel.is_file())
        ):
            messagebox.showerror(
                "Missing inputs",
                "Run the material/BOM comparison, then choose the outline PDF and panel DXF.",
                parent=self,
            )
            return
        try:
            page = int(self.outline_page.get())
            if page < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Invalid page",
                "Enter a positive outline page number.",
                parent=self,
            )
            return
        if layout and not Path(layout).is_file():
            messagebox.showerror(
                "Missing map", "Choose a readable layout map JSON.", parent=self
            )
            return
        try:
            layout_data = (
                validate_layout_map(
                    json.loads(Path(layout).read_text(encoding="utf-8"))
                )
                if layout
                else None
            )
        except (OSError, ValueError) as error:
            messagebox.showerror("Invalid layout map", str(error), parent=self)
            return
        previous_tree = deepcopy(self.tree_data)
        self._request_sources = self._source_inputs()
        self.tree_data = None
        self.cancel = threading.Event()
        self.running = True
        self.build_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.status.set(
            "Reading outline labels..."
            if getattr(self, "pdf_discovery_only", False)
            else "Reading outline labels and panel cutouts..."
        )
        self._clear_tree()
        roots = (
            parse_search_folders(self.roots.get()) if self.search_pdfs else []
        )
        threading.Thread(
            target=self._worker,
            args=(
                outline,
                page,
                panel,
                layout_data,
                roots,
                report,
                self.cancel,
                previous_tree,
            ),
            daemon=True,
        ).start()
        self.after(100, self._poll)

    def _source_inputs(self):
        report = self.material_tab.report or {}
        return (
            source_key(self.outline_path.get().strip()),
            source_key(self.panel_path.get().strip()),
            self.outline_page.get().strip(),
            source_key(self.layout_path.get().strip()),
            report.get("material_list", {}).get("sha256"),
            report.get("actual_bom", {}).get("sha256"),
        )

    def _worker(
        self,
        outline,
        page,
        panel,
        layout_data,
        roots,
        report,
        cancel,
        previous_tree=None,
    ):
        try:
            plate_data = read_nameplates(
                outline,
                page_number=page,
                progress=lambda message: self.events.put(("progress", message)),
                cancel_event=cancel,
            )
            if plate_data is None or cancel.is_set():
                self.events.put(("cancel",))
                return
            plate_data = refine_outline_locations(
                plate_data,
                report,
                progress=lambda message: self.events.put(("progress", message)),
                cancel_event=cancel,
            )
            if plate_data is None or cancel.is_set():
                self.events.put(("cancel",))
                return
            panel_source = (
                extract_dxf(panel) if panel is not None else {"parts": []}
            )
            panel_data = (
                extract_detail_measurements(panel_source)
                if panel is not None
                else {"details": {}}
            )
            panel_marks = {
                part["part_instance"]
                for part in panel_source.get("parts", [])
                if part.get("part_instance")
            }
            if layout_data:
                validate_layout_map(
                    layout_data,
                    outline=plate_data,
                    valid_details=panel_data["details"],
                    panel_marks=panel_marks,
                )
            coverage = []
            if roots:
                self.events.put(
                    ("progress", "Searching PDF filenames on the server...")
                )
                paths, errors = index_pdfs(
                    roots,
                    root_reports=coverage,
                    cancel=cancel,
                    progress=lambda count, root: self.events.put(
                        ("progress", f"Indexed {count} PDFs in {root}...")
                    ),
                )
            else:
                paths, errors = [], []
            if cancel.is_set():
                self.events.put(("cancel",))
                return
            tree = build_part_tree(
                plate_data,
                report,
                layout_map=layout_data,
                pdf_paths=paths,
                panel_marks=panel_marks,
            )
            if panel is not None:
                tree["panel"] = {
                    "path": str(panel),
                    "sha256": file_digest(panel),
                }
            if previous_tree and previous_tree.get("bom_path") == tree.get(
                "bom_path"
            ):
                from comparison.bom_outline import _restore_reviewed_links
                from comparison.bom_workflow import same_source

                # Equipment reviews still apply to the same outline. Cutout
                # placement needs the same panel file and content as well.
                if panel is not None and not same_source(
                    previous_tree.get("panel"), tree.get("panel")
                ):
                    for prior_node in previous_tree["nodes"]:
                        prior_node.update(
                            layout_verified=False,
                            part_link_confirmed=False,
                            selected_result_index=None,
                            confirmed_pdf=None,
                        )
                _restore_reviewed_links(tree, previous_tree)
            tree["pdf_search_errors"] = errors
            tree["pdf_search_coverage"] = coverage
            tree["indexed_pdfs"] = len(paths)
            self.events.put(("done", tree, sorted(panel_data["details"])))
        except Exception as error:
            self.events.put(("error", str(error)))

    def _poll(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "progress":
                    self.status.set(event[1])
                elif event[0] == "done":
                    current = self._source_inputs()
                    if current != self._request_sources:
                        self.tree_data = None
                        self._clear_tree()
                        self.status.set(
                            "Inputs changed. Build the current project's parts again."
                        )
                        self._finish()
                        continue
                    self.tree_data = event[1]
                    self.panel_details = event[2]
                    self.detail_menu.configure(values=self.panel_details)
                    self._populate()
                    self._finish()
                elif event[0] == "cancel":
                    self.status.set("Part discovery canceled.")
                    self._finish()
                elif event[0] == "error":
                    self.status.set(event[1])
                    messagebox.showerror(
                        "Part discovery failed", event[1], parent=self
                    )
                    self._finish()
        except queue.Empty:
            pass
        if self.running:
            self.after(100, self._poll)

    def _finish(self):
        self.running = False
        if not self.winfo_exists():
            return
        self.build_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self._notify_change(edited=True)

    def _clear_tree(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.tree_items.clear()
        self.evidence.clear()
        self._set_details("")

    def _populate(self):
        previous = (
            self.tree_items.get(self.tree.selection()[0])
            if self.tree.selection()
            else None
        )
        self._clear_tree()
        if self.tree_data is None:
            return
        query = self.search_text.get().strip()
        shown = visible_tree_nodes(
            self.tree_data, query, self.part_type_filter.get()
        )
        self.equipment_menu.configure(
            values=[
                f"{n['tag']}: {n['nameplate']['text']}"
                for n in self.tree_data["nodes"]
                if n.get("kind") == "nameplate"
                and n.get("role") not in {"warning", "information"}
            ]
        )
        device_groups = {}
        equipment_items = {}
        legend_tags = {
            n["tag"]
            for _, n in shown
            if n.get("kind") == "nameplate"
            and n["nameplate"].get("source", {}).get("legend_order") is not None
        }
        unassigned_root = None
        for node_index, node in shown:
            device_part = node.get("kind") == "device_part"
            parent_id = ""
            if device_part:
                equipment_id = (
                    equipment_items.get(node["display_tag"])
                    if node["display_tag"] in legend_tags
                    else ""
                    if is_cs_tag(node["display_tag"])
                    else equipment_items.get(node.get("parent_tag"))
                )
                if equipment_id is None:
                    if unassigned_root is None:
                        unassigned_root = self.tree.insert(
                            "",
                            "end",
                            text="Equipment unassigned / review",
                            open=False,
                        )
                    equipment_id = unassigned_root
                group_key = (node.get("parent_tag"), device_identity_key(node))
                if group_key not in device_groups:
                    count = sum(
                        n.get("kind") == "device_part"
                        and device_identity_key(n) == device_identity_key(node)
                        and n.get("parent_tag") == node.get("parent_tag")
                        for _, n in shown
                    )
                    device_groups[group_key] = self.tree.insert(
                        equipment_id,
                        "end",
                        text=f"{node['display_tag']} ({count} material/BOM parts)",
                        open=False,
                        values=(
                            simple_status(
                                node.get("equipment_association", {}).get(
                                    "status", "REVIEW"
                                )
                            ),
                            "",
                            "",
                            node["display_tag"],
                            "",
                            "",
                        ),
                    )
                parent_id = device_groups[group_key]
                self.tree_items.setdefault(
                    parent_id, ("device_group", node_index, None, None)
                )
            bom_item = (
                (node["candidates"][0]["bom"] or {}).get("part_number", "")
                if device_part
                else ""
            )
            label = (
                f"{node['nameplate']['text']} [{bom_item}]"
                if device_part
                else f"{node['tag']}: {node['nameplate']['text']}"
            )
            parent = self.tree.insert(
                parent_id,
                "end",
                text=label,
                open=False,
                values=(
                    simple_status(node["status"]),
                    node["classification"]["category"],
                    node["detail"] or "",
                    "",
                    "",
                    "",
                ),
            )
            self.tree_items[parent] = ("plate", node_index, None, None)
            if not device_part:
                equipment_items[node["tag"]] = parent
            for candidate_index, candidate in enumerate(node["candidates"]):
                if not getattr(self, "pdf_discovery_only", False) and (
                    is_excluded_part(candidate["material"])
                    or is_excluded_part(candidate["bom"])
                ):
                    continue
                if (
                    self.part_type_filter.get() != "All"
                    and candidate["classification"]["category"]
                    != self.part_type_filter.get()
                ):
                    continue
                bom = candidate["bom"] or {}
                child = self.tree.insert(
                    parent,
                    "end",
                    text=candidate["material"]["description"],
                    open=False,
                    values=(
                        simple_status(
                            "PART LINK"
                            if node["part_link_confirmed"]
                            and node["selected_result_index"]
                            == candidate["result_index"]
                            else candidate["bom_status"]
                        ),
                        candidate["classification"]["category"],
                        node["detail"] or "",
                        candidate["material"]["device"],
                        f"{bom.get('item', '')} {bom.get('part_number', '')}",
                        "",
                    ),
                )
                self.tree_items[child] = (
                    "candidate",
                    node_index,
                    candidate_index,
                    None,
                )
                reviewed_pdf = candidate.get("confirmed_pdf") or (
                    node.get("confirmed_pdf")
                    if node["selected_result_index"]
                    == candidate["result_index"]
                    else None
                )
                chosen_pdf = reviewed_pdf or candidate.get("auto_pdf")
                choices = visible_pdf_choices(
                    candidate["pdf_candidates"],
                    show_more=self.show_more_pdfs.get(),
                    pinned=[(chosen_pdf or {}).get("path")],
                    query=query,
                    shortlist=candidate.get("pdf_shortlist"),
                    part_drawings_only=getattr(
                        self, "pdf_discovery_only", False
                    ),
                    bom=candidate.get("bom") or candidate["material"],
                )
                name_counts = Counter(
                    ntpath.basename(c["path"]).casefold()
                    for c in candidate["pdf_candidates"]
                )
                pdf_context = dict(
                    candidate,
                    bom=candidate.get("bom")
                    or dict(candidate["material"], part_number=""),
                    candidates=candidate["pdf_candidates"],
                    source_conflicts=[candidate["bom_status"]]
                    if candidate["bom_status"]
                    in {"DIFFERENCE", "REVIEW", "NOT FOUND"}
                    else [],
                )
                for pdf_index, pdf in choices:
                    pdf_item = self.tree.insert(
                        child,
                        "end",
                        text=pdf_display_name(
                            pdf,
                            candidate["pdf_candidates"],
                            name_counts=name_counts,
                        ),
                        values=(
                            "; ".join(
                                filter(
                                    None,
                                    (
                                        discovery_status(
                                            pdf_context, candidate=pdf
                                        ),
                                        discovery_review(
                                            pdf_context, candidate=pdf
                                        ),
                                    ),
                                )
                            )
                            if getattr(self, "pdf_discovery_only", False)
                            else "Reviewed"
                            if reviewed_pdf
                            and reviewed_pdf["path"] == pdf["path"]
                            else "Selected PDF"
                            if chosen_pdf and chosen_pdf["path"] == pdf["path"]
                            else pdf_choice_label(pdf),
                            "",
                            "",
                            "",
                            "",
                            pdf["path"],
                        ),
                    )
                    self.tree_items[pdf_item] = (
                        "pdf",
                        node_index,
                        candidate_index,
                        pdf_index,
                    )
                hidden = len(candidate["pdf_candidates"]) - len(choices)
                if hidden:
                    self.tree.insert(
                        child,
                        "end",
                        text=f"{hidden} other PDFs filtered out"
                        if getattr(self, "pdf_discovery_only", False)
                        else f"{hidden} other PDFs — Show more PDFs to view",
                    )
        if unassigned_root is not None:
            self.tree.move(unassigned_root, "", "end")
        ready = len(ready_parts(self.tree_data))
        nameplate_count = sum(
            node.get("kind", "nameplate") == "nameplate"
            for node in self.tree_data["nodes"]
        )
        device_count = sum(
            n.get("kind") == "device_part"
            for _, n in visible_tree_nodes(self.tree_data, "")
        )
        self.status.set(
            f"{nameplate_count} equipment labels · {device_count} parts · {ready} ready to compare. Select a part to see its drawing."
        )
        if "indexed_pdfs" in self.tree_data:
            self.status.set(
                self.status.get()
                + f" Searched {len(self.tree_data.get('pdf_search_coverage', []))} folders · {self.tree_data['indexed_pdfs']:,} PDFs."
            )
        if previous:
            selected = next(
                (
                    row
                    for row, position in self.tree_items.items()
                    if position == previous
                ),
                None,
            )
            if selected:
                self.tree.selection_set(selected)
                self._selected(None)
        self._notify_change()

    def _notify_change(self, *, edited=False):
        if self.on_change:
            self.on_change(edited)

    def _selection(self):
        selection = self.tree.selection()
        if not selection or self.tree_data is None:
            return None
        location = self.tree_items.get(selection[0])
        if location is None:
            return None
        kind, node_index, candidate_index, pdf_index = location
        node = self.tree_data["nodes"][node_index]
        candidate = (
            node["candidates"][candidate_index]
            if candidate_index is not None
            else None
        )
        pdf = (
            candidate["pdf_candidates"][pdf_index]
            if pdf_index is not None
            else None
        )
        return kind, node, candidate, pdf

    def _selected(self, _event):
        selected = self._selection()
        if selected is None:
            return
        kind, node, candidate, pdf = selected
        self.evidence.show_evidence(
            resolve_drawing_evidence(
                self.tree_data,
                node,
                candidate,
                assembly=kind == "device_group",
                report=self.material_tab.report,
            )
        )
        classification = (
            candidate["classification"] if candidate else node["classification"]
        )
        self.part_type_choice.set(classification["category"])
        self.detail_choice.set(node["detail"] or "")
        parent = next(
            (
                n
                for n in self.tree_data["nodes"]
                if n["tag"] == node.get("parent_tag")
            ),
            None,
        )
        self.equipment_choice.set(
            f"{parent['tag']}: {parent['nameplate']['text']}" if parent else ""
        )
        if node.get("kind") == "device_part":
            callout = node["outline_callout"]
            evidence = (
                f"Printed on outline page {callout['source']['page']}"
                if callout
                else "Material-list inventory; exact outline location not found"
            )
            lines = [
                f"{node['display_tag']}: {node['nameplate']['text']}",
                f"{evidence} | Cutout: {node['detail'] or 'unlinked'} | {node['status']}",
            ]
            association = node.get("equipment_association", {})
            lines.append(
                f"Equipment: {node.get('parent_tag') or 'unassigned'} | {association.get('status', 'REVIEW')} | {association.get('reason', '')}"
            )
            section = association.get("section")
            if section:
                lines.append(
                    f"Material section: {section['text']} (page {section['source']['page']})"
                )
            if not node.get("parent_tag") and node.get("parent_candidates"):
                lines.append(
                    "Possible equipment: "
                    + ", ".join(node["parent_candidates"])
                )
        else:
            lines = [
                f"{node['tag']}: {node['nameplate']['text']}",
                f"Outline page {node['nameplate']['source']['page']} | Cutout: {node['detail'] or 'unlinked'} | {node['status']}",
            ]
        lines.append(
            f"Part type: {classification['category']} | {classification['reason']} ({classification['method']})"
        )
        if node["layout_source"]:
            lines.append(f"Layout evidence: {node['layout_source']}")
        if candidate:
            material = candidate["material"]
            bom = candidate["bom"] or {}
            lines.extend(
                (
                    f"Material page {material['source']['page']}: {material['device']} | {material['manufacturer_info']}",
                    f"Material description: {material['description']}",
                    f"Actual BOM item {bom.get('item', 'unlinked')} | {bom.get('part_number', '')} | {bom.get('manufacturer_info', '')}",
                    f"Association: {', '.join(candidate['reasons'])}; material/BOM: {candidate['bom_status']}",
                )
            )
        if pdf:
            lines.extend(
                (
                    f"PDF candidate: {pdf['path']}",
                    f"Filename evidence: {pdf['reason']}",
                )
            )
        if node["confirmed_pdf"]:
            lines.append(f"Confirmed PDF: {node['confirmed_pdf']['path']}")
        elif candidate and candidate.get("confirmed_pdf"):
            lines.append(
                f"PDF identity reviewed: {candidate['confirmed_pdf']['path']}; placement still needs review"
            )
        elif candidate and candidate.get("auto_pdf"):
            lines.append(
                f"Selected PDF: {candidate['auto_pdf']['path']}; identity and placement need review"
            )
        self._set_details("\n".join(lines))

    def _set_details(self, value):
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", value)
        self.details.configure(state="disabled")

    def _confirm_equipment(self):
        selected = self._selection()
        if selected is None or selected[1].get("kind") != "device_part":
            messagebox.showinfo(
                "Select a device",
                "Select an inventory part or its candidate.",
                parent=self,
            )
            return
        note = simpledialog.askstring(
            "Confirm equipment",
            "What outline or material-list evidence links this device to the selected equipment?",
            parent=self,
        )
        if note is None:
            return
        try:
            confirm_equipment_parent(
                self.tree_data,
                selected[1],
                self.equipment_choice.get().partition(":")[0],
                note,
            )
        except ValueError as error:
            messagebox.showerror(
                "Cannot confirm equipment", str(error), parent=self
            )
            return
        self._populate()
        self._notify_change(edited=True)

    def _set_part_type(self):
        selected = self._selection()
        if selected is None:
            return
        kind, node, candidate, _ = selected
        if (
            candidate is None
            and node.get("kind") == "device_part"
            and kind != "device_group"
        ):
            candidate = node["candidates"][0]
        if candidate is None:
            messagebox.showinfo(
                "Select a part",
                "Select a material/BOM part row to set its type.",
                parent=self,
            )
            return
        note = simpledialog.askstring(
            "Set part type",
            "Why is this material part electrical, mechanical or both?",
            parent=self,
        )
        if note is None:
            return
        try:
            set_part_classification(
                self.tree_data,
                node,
                candidate,
                self.part_type_choice.get(),
                note,
            )
        except ValueError as error:
            messagebox.showerror(
                "Cannot set part type", str(error), parent=self
            )
            return
        self._populate()
        self._notify_change(edited=True)

    def _confirm_link(self):
        selected = self._selection()
        if selected is None or selected[2] is None:
            messagebox.showinfo(
                "Select a part",
                "Select a material/BOM candidate row.",
                parent=self,
            )
            return
        _, node, candidate, _ = selected
        note = simpledialog.askstring(
            "Confirm part link",
            "Why does this part belong at the selected outline label and cutout?",
            parent=self,
        )
        if note is None:
            return
        try:
            confirm_part_link(
                node,
                candidate,
                self.detail_choice.get(),
                note,
                valid_details=self.panel_details,
            )
        except ValueError as error:
            messagebox.showerror(
                "Cannot confirm part link", str(error), parent=self
            )
            return
        self._populate()
        self._notify_change(edited=True)

    def _open_pdf(self):
        selected = self._selection()
        if selected is None:
            return False
        kind, node, candidate, pdf = selected
        if pdf:
            path = pdf["path"]
        else:
            if kind == "device_group":
                return False
            if candidate is None:
                if (
                    node.get("kind") != "device_part"
                    or len(node["candidates"]) != 1
                ):
                    return False
                candidate = node["candidates"][0]
            preferred = (
                candidate.get("confirmed_pdf")
                or (
                    node.get("confirmed_pdf")
                    if node["selected_result_index"]
                    == candidate["result_index"]
                    else None
                )
                or candidate.get("auto_pdf")
            )
            path = model_pdf_path(
                candidate["pdf_candidates"],
                preferred,
                part_drawings_only=getattr(self, "pdf_discovery_only", False),
                bom=candidate.get("bom") or candidate["material"],
            )
        if path:
            open_pdf(path, self)
        else:
            self.tree.item(self.tree.selection()[0], open=True)
            self.status.set(
                "Choose a PDF below this part. Use Show more PDFs or Add PDF if needed."
            )
        return True

    def _double_click(self, event):
        return open_clicked_model(self.tree, event, self._open_pdf)

    def _add_pdf(self):
        selected = self._selection()
        if selected is None or selected[2] is None:
            messagebox.showinfo(
                "Select a part",
                "Select a material/BOM candidate before adding its PDF.",
                parent=self,
            )
            return
        candidate = selected[2]
        if candidate["bom"] is None:
            messagebox.showinfo(
                "BOM item needed",
                "This material row has no linked actual BOM item yet.",
                parent=self,
            )
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="Choose candidate part PDF",
            filetypes=(("PDF", "*.pdf"),),
        )
        if path and path not in {
            item["path"] for item in candidate["pdf_candidates"]
        }:
            candidate["pdf_candidates"].append(
                {
                    "path": path,
                    "score": 0,
                    "reason": "Manually selected PDF",
                    "manual": True,
                }
            )
            self._populate()
            self._notify_change(edited=True)

    def _confirm_pdf(self):
        selected = self._selection()
        if selected is None or selected[3] is None:
            messagebox.showinfo(
                "Select a PDF", "Select a PDF candidate row.", parent=self
            )
            return
        _, node, candidate, pdf = selected
        if not node["part_link_confirmed"]:
            self.show_details.set(True)
            self._toggle_details()
            self.detail_menu.focus_set()
            self.status.set(
                "Choose the panel detail and Confirm part link, then review this PDF."
            )
            return
        pages = simpledialog.askstring(
            "Applicable PDF pages",
            "Enter only the pages that describe this exact model (for example 2,5):",
            initialvalue="1",
            parent=self,
        )
        if pages is None:
            return
        note = simpledialog.askstring(
            "Confirm PDF identity",
            "What in the PDF confirms the exact model and variant?",
            parent=self,
        )
        if note is None:
            return
        try:
            from input.pdf_folder_index import default_index_directory

            confirm_part_pdf(
                node,
                candidate,
                pdf["path"],
                pages,
                note,
                project_key=self.tree_data.get("bom_sha256", ""),
                store=default_index_directory().parent / "reviewed-pdfs.sqlite",
            )
        except (
            ValueError,
            OSError,
            RuntimeError,
            sqlite3.DatabaseError,
        ) as error:
            messagebox.showerror("Cannot confirm PDF", str(error), parent=self)
            return
        self._populate()
        self._notify_change(edited=True)

    def _compare(self):
        if self.tree_data is None:
            return
        ready = ready_parts(self.tree_data)
        if not ready:
            messagebox.showinfo(
                "No confirmed parts",
                "Confirm a part link and its PDF first.",
                parent=self,
            )
            return
        panel = self.tree_data["panel"]
        report = self.material_tab.report
        if (
            report is None
            or report["material_list"]["sha256"]
            != self.tree_data["material_sha256"]
            or report["actual_bom"]["sha256"] != self.tree_data["bom_sha256"]
        ):
            messagebox.showerror(
                "Inputs changed",
                "The material/BOM comparison changed; rebuild the tree.",
                parent=self,
            )
            return
        try:
            if file_digest(panel["path"]) != panel["sha256"]:
                raise ValueError("The panel DXF changed; rebuild the tree")
            for item in ready:
                pdf = item["pdf"]
                if file_digest(pdf["path"]) != pdf["sha256"]:
                    raise ValueError(
                        f"The confirmed PDF changed: {pdf['path']}"
                    )
        except (OSError, ValueError) as error:
            messagebox.showerror("Source changed", str(error), parent=self)
            return
        self.on_compare(panel["path"], ready, self.tree_data)

    def _save(self):
        if self.tree_data is None:
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".json",
            filetypes=(("JSON", "*.json"),),
            title="Save part discovery evidence tree",
        )
        if path:
            try:
                Path(path).write_text(
                    json.dumps(self.tree_data, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
            except OSError as error:
                messagebox.showerror(
                    "Cannot save tree", str(error), parent=self
                )
