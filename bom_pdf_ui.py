"""BOM-driven supplier PDF collection and panel DXF comparison."""

from copy import deepcopy
from collections import Counter
from datetime import datetime
import math
import json
import hashlib
import ntpath
from pathlib import Path
import queue
import sqlite3
import tempfile
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

from comparison.bom_pdf_inventory import (
    validate_inventory,
    build_bom_inventory,
    inventory_summary,
    item_status,
    add_pdf_candidate,
    confirm_bom_pdf,
    set_item_scope,
    prepare_bom_comparison,
)
from comparison.part_classification import PART_TYPES
from comparison.bom_measurement_checks import next_action
from comparison.bom_auto_compare import (
    available_source,
    compare_available_bom_pdfs,
    comparison_request_key,
    comparison_evidence_text,
    select_auto_pdf,
)
from input.pdf_dimensions import PdfExtractionCancelled
from comparison.bom_outline import organize_from_outline, outline_groups, set_outline_group, bind_bom_item
from comparison.parts_view import ISSUE_FILTERS, unique_part_rows, unlinked_status, item_issues, reference_item, LABEL_ONLY_STATUS, LABEL_ONLY_NOTE
from comparison.drawing_evidence import resolve_drawing_evidence
from comparison.part_discovery import DEVICE_CALLOUT_PATTERN, device_tags, is_cs_tag, component_pdf_required
from comparison.switch_links import (
    outline_switches,
    location_tags,
    is_control_switch,
    resolve_switch_link,
    confirm_switch_link,
    clear_switch_link,
    validate_switch_sources,
)
from drawing_evidence_ui import DrawingEvidencePane
from comparison.bom_comparison_summary import comparison_summary, checked_count, source_key
from comparison_summary_ui import ComparisonSummaryWindow
from search_folders_ui import SearchFolderEditor
from pdf_open_ui import model_pdf_path, open_pdf, open_clicked_model
from input.pdf_search import inspect_part_drawings
from input.pdf_folder_index import default_index_directory
from comparison.drawing_catalogue import discovery_reason
from comparison.pdf_choices import (
    is_excluded_part,
    apply_part_exclusions,
    visible_pdf_choices,
    preferred_pdf_count,
    pdf_choice_label,
    pdf_display_name,
    simple_status,
    discovery_status,
    discovery_review,
)
from input.search_folders import format_search_folders, parse_search_folders
from input.bom_sources import refresh_bom, row_source
from bom_files_ui import BomFilesEditor
from utils.deferred_tree import DeferredTreeRows
from utils.worker_queue import WorkerQueue


class BomPdfTab(ttk.Frame):
    """Every actual BOM item remains visible, including missing part drawings."""

    def __init__(
        self,
        parent,
        *,
        bom_path,
        panel_path,
        roots,
        on_compare,
        is_comparing=lambda: False,
        outline_path=None,
        outline_page=None,
        material_tab=None,
        part_tree_provider=lambda: None,
        on_change=None,
        on_load=None,
        on_partial=None,
        pdf_discovery_only=False,
    ):
        super().__init__(parent, padding=8)
        self.bom_path, self.panel_path, self.roots = bom_path, panel_path, roots
        self.on_compare, self.is_comparing = on_compare, is_comparing
        self.outline_path = (
            outline_path if outline_path is not None else tk.StringVar()
        )
        self.outline_page = (
            outline_page
            if outline_page is not None
            else tk.StringVar(value="1")
        )
        self.material_tab = material_tab
        self.part_tree_provider = part_tree_provider
        self.on_change = on_change
        self.on_load = on_load
        self.on_partial = on_partial
        self.pdf_discovery_only = pdf_discovery_only
        self.outline_group_choice = tk.StringVar()
        self._outline_after = None
        self._outline_attempt_key = None
        self._outline_job_key = None
        self._diagram_pending = False
        self.outline_error = ""
        self.group_locations = {}
        self._summary_window = None
        self._summary_scope = None
        self.row_nodes = {}
        self.part_references = {}
        self._groups = []
        self._item_issue_flags = {}
        self.issue_filter = tk.StringVar(value="All")
        self.index_status = tk.StringVar(value="Last refresh: unknown")
        self.switch_choice = tk.StringVar()
        self.switch_tag = tk.StringVar()
        self.switch_summary = tk.StringVar(
            value="Choose an outline switch to find its BOM part and PDF."
        )
        self._switch_filter = None
        self.project = None
        self.running = False
        self.cancel = threading.Event()
        self.events = WorkerQueue()
        self.locations = {}
        self._pdf_choice_cache = {}
        self.search = tk.StringVar()
        self.part_type = tk.StringVar(value="All")
        self.pages = tk.StringVar(value="1")
        self.note = tk.StringVar()
        self.review_model = tk.StringVar()
        self.review_revision = tk.StringVar()
        self.review_store = (
            default_index_directory().parent / "reviewed-pdfs.sqlite"
        )
        self.search_text = tk.BooleanVar(value=False)
        self.auto_compare = tk.BooleanVar(value=not pdf_discovery_only)
        self.read_scans = tk.BooleanVar(value=False)
        self.show_more_pdfs = tk.BooleanVar(value=False)
        self.show_details = tk.BooleanVar(value=False)
        self._auto_after = None
        self._poll_after = None
        self._auto_attempt_key = None
        self._job_key = None
        self._manual_auto = False
        self._job_manual = False
        self._restart_auto = False
        self.status = tk.StringVar(
            value="Choose the actual BOM. Find PDFs for every BOM item."
            if pdf_discovery_only
            else "Choose the actual BOM and panel DXF. Find PDFs for every BOM item."
        )
        self.columnconfigure(1, weight=1)
        self.rowconfigure(7, weight=1)
        for row, label, variable, suffix in (
            (0, "BOM PDFs (electrical / mechanical)", bom_path, "pdf"),
            (1, "Panel DXF", panel_path, "dxf"),
        ):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w")
            if variable is bom_path:
                self.bom_files = BomFilesEditor(self, variable)
                self.bom_files.grid(
                    row=row, column=1, columnspan=2, sticky="ew", padx=6, pady=3
                )
                continue
            ttk.Entry(self, textvariable=variable).grid(
                row=row, column=1, sticky="ew", padx=6, pady=3
            )
            ttk.Button(
                self,
                text="Browse",
                command=lambda v=variable, s=suffix: self._browse(v, s),
            ).grid(row=row, column=2)
        ttk.Label(self, text="Outline PDF").grid(row=2, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.outline_path).grid(
            row=2, column=1, sticky="ew", padx=6, pady=3
        )
        outline_controls = ttk.Frame(self)
        outline_controls.grid(row=2, column=2, sticky="w")
        ttk.Button(
            outline_controls,
            text="Browse",
            command=lambda: self._browse(self.outline_path, "pdf"),
        ).pack(side="left")
        ttk.Label(outline_controls, text="Label page").pack(side="left", padx=4)
        ttk.Entry(
            outline_controls, textvariable=self.outline_page, width=4
        ).pack(side="left")
        ttk.Label(self, text="PDF search folders").grid(
            row=3, column=0, sticky="w"
        )
        self.folder_editor = SearchFolderEditor(self, roots)
        self.folder_editor.grid(
            row=3, column=1, columnspan=2, sticky="ew", padx=6, pady=3
        )
        options = ttk.Frame(self)
        options.grid(row=4, column=0, columnspan=3, sticky="ew", pady=4)
        self.text_search_option = ttk.Checkbutton(
            options,
            text="Recheck all PDF contents (slower)",
            variable=self.search_text,
        )
        self.scan_option = ttk.Checkbutton(
            options,
            text="Read scanned PDFs (slower)",
            variable=self.read_scans,
            command=self._scans_toggled,
        )
        ttk.Checkbutton(
            options,
            text="Compare measurements automatically",
            variable=self.auto_compare,
            command=self._auto_toggled,
        ).pack(side="left")
        ttk.Checkbutton(
            options,
            text="Show more PDFs",
            variable=self.show_more_pdfs,
            command=self._populate,
        ).pack(side="left", padx=12)
        ttk.Checkbutton(
            options,
            text="Details / settings",
            variable=self.show_details,
            command=self._toggle_details,
        ).pack(side="left")
        toolbar = ttk.Frame(self)
        toolbar.grid(row=5, column=0, columnspan=3, sticky="ew", pady=4)
        self.search_button = ttk.Button(
            toolbar, text="Find part PDFs", command=self._find
        )
        self.search_button.pack(side="left")
        ttk.Button(
            toolbar, text="All parts & PDFs", command=self._all_parts
        ).pack(side="left", padx=4)
        self.refresh_folders_button = ttk.Button(
            toolbar,
            text="Refresh folders",
            command=lambda: self._find(refresh_folders=True),
        )
        self.refresh_folders_button.pack(side="left", padx=4)
        self.index_status_label = ttk.Label(
            toolbar, textvariable=self.index_status, wraplength=125
        )
        self.index_status_label.pack(side="left", padx=(0, 6))
        self.online_button = ttk.Button(
            toolbar, text="Find missing online", command=self._find_online
        )
        self.online_button.pack(side="left", padx=4)
        self.attach_online_button = ttk.Button(
            toolbar, text="Attach web link", command=self._attach_online
        )
        self.attach_online_button.pack(side="left", padx=4)
        self.organize_button = ttk.Button(
            toolbar, text="Organize parts", command=self._organize
        )
        self.organize_button.pack(side="left", padx=4)
        ttk.Button(
            toolbar,
            text="Cross-reference everything",
            command=self._cross_reference_components,
        ).pack(side="left", padx=4)
        self.cancel_button = ttk.Button(
            toolbar,
            text="Cancel",
            command=self._cancel_operation,
            state="disabled",
        )
        self.cancel_button.pack(side="left", padx=4)
        self.load_button = ttk.Button(
            toolbar, text="Load inventory", command=self._load
        )
        self.load_button.pack(side="left", padx=4)
        self.catalogue_button = ttk.Menubutton(
            toolbar, text="Drawing catalogue"
        )
        catalogue_menu = tk.Menu(self.catalogue_button, tearoff=False)
        for label, action in (
            ("Import engineering drawing list (CSV)", "import"),
            ("Export drawing list / request missing PDFs (CSV)", "export"),
            ("Test search against known drawings (CSV)", "test"),
        ):
            catalogue_menu.add_command(
                label=label,
                command=lambda action=action: self._catalogue_action(action),
            )
        self.catalogue_button.configure(menu=catalogue_menu)
        self.catalogue_button.pack(side="left", padx=4)
        ttk.Button(toolbar, text="Save inventory", command=self._save).pack(
            side="left", padx=4
        )
        self.compare_button = ttk.Button(
            toolbar,
            text="Compare reviewed parts",
            command=self._compare,
            state="disabled",
        )
        self.compare_button.pack(side="right")
        ttk.Button(
            toolbar,
            text="Recompare available",
            command=self._recompare,
        ).pack(side="right", padx=4)
        self.issues_button = ttk.Button(
            toolbar, text="Search issues", command=self._search_issues
        )
        filters_area = ttk.Frame(self)
        filters_area.grid(row=6, column=0, columnspan=3, sticky="ew", pady=4)
        filters = ttk.Frame(filters_area)
        filters.pack(fill="x")
        self.status_label = ttk.Label(
            filters_area, textvariable=self.status, wraplength=1150
        )
        self.status_label.pack(fill="x", pady=(4, 0))
        issue_controls = ttk.Frame(filters_area)
        issue_controls.pack(fill="x", before=self.status_label, pady=(3, 0))
        ttk.Label(issue_controls, text="Issues").pack(side="left")
        self.issue_menu = ttk.Combobox(
            issue_controls,
            textvariable=self.issue_filter,
            values=ISSUE_FILTERS,
            state="readonly",
            width=22,
        )
        self.issue_menu.pack(side="left", padx=5)
        self.next_issue_button = ttk.Button(
            issue_controls, text="Next issue", command=self._next_issue
        )
        self.next_issue_button.pack(side="left", padx=4)
        self.bom_match_button = ttk.Button(
            issue_controls,
            text="Choose BOM match",
            command=self._choose_bom_match,
        )
        self.bom_match_button.pack(side="left", padx=4)
        self.tag_map_button = ttk.Button(
            issue_controls,
            text="Load tag/detail map",
            command=self._load_tag_detail_map,
        )
        self.tag_map_button.pack(side="left", padx=4)
        self.switch_controls = switch_controls = ttk.Frame(filters_area)
        switch_controls.pack(fill="x", before=self.status_label, pady=(5, 0))
        ttk.Label(switch_controls, text="Outline switch").pack(side="left")
        self.switch_menu = ttk.Combobox(
            switch_controls,
            textvariable=self.switch_choice,
            state="readonly",
            width=38,
        )
        self.switch_menu.pack(side="left", padx=5)
        self.switch_menu.bind(
            "<<ComboboxSelected>>", lambda e: self._choose_switch()
        )
        ttk.Label(switch_controls, text="Device tag").pack(side="left")
        self.switch_tag_menu = ttk.Combobox(
            switch_controls, textvariable=self.switch_tag, width=11
        )
        self.switch_tag_menu.pack(side="left", padx=5)
        self.switch_tag_menu.bind(
            "<<ComboboxSelected>>", lambda e: self._lookup_switch()
        )
        self.switch_tag_menu.bind("<Return>", lambda e: self._lookup_switch())
        ttk.Button(
            switch_controls, text="Find tag", command=self._lookup_switch
        ).pack(side="left")
        self.confirm_switch_button = ttk.Button(
            switch_controls, text="Confirm link", command=self._confirm_switch
        )
        self.confirm_switch_button.pack(side="left", padx=4)
        ttk.Button(
            switch_controls, text="Clear link", command=self._clear_switch_link
        ).pack(side="left")
        ttk.Button(
            switch_controls, text="Show switches", command=self._show_switches
        ).pack(side="left")
        ttk.Button(
            switch_controls, text="All parts", command=self._clear_switch
        ).pack(side="left", padx=4)
        self.switch_summary_label = ttk.Label(
            filters_area, textvariable=self.switch_summary, wraplength=1150
        )
        self.switch_summary_label.pack(
            fill="x", before=self.status_label, pady=(3, 0)
        )
        ttk.Label(filters, text="Search parts").pack(side="left")
        ttk.Entry(filters, textvariable=self.search, width=28).pack(
            side="left", padx=5
        )
        ttk.Label(filters, text="Kind").pack(side="left", padx=5)
        ttk.Combobox(
            filters,
            textvariable=self.part_type,
            values=("All", *PART_TYPES),
            state="readonly",
            width=12,
        ).pack(side="left")
        self.group_controls = group_controls = ttk.Frame(filters)
        ttk.Label(group_controls, text="Outline group").pack(
            side="left", padx=5
        )
        self.outline_group_menu = ttk.Combobox(
            group_controls,
            textvariable=self.outline_group_choice,
            state="readonly",
            width=25,
        )
        self.outline_group_menu.pack(side="left")
        self.group_button = ttk.Button(
            group_controls, text="Set group", command=self._set_outline_group
        )
        self.group_button.pack(side="left", padx=4)
        self.split = split = ttk.Panedwindow(self, orient="horizontal")
        split.grid(row=7, column=0, columnspan=3, sticky="nsew")
        frame = ttk.Frame(split, width=720)
        split.add(frame, weight=4)
        self.evidence = DrawingEvidencePane(split)
        split.add(self.evidence, weight=2)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            frame,
            columns=(
                "status",
                "comparison",
                "part",
                "type",
                "location",
                "manufacturer",
                "pdf",
                "reason",
            ),
            show="tree headings",
            selectmode="browse",
        )
        for column, label, width in (
            ("#0", "Equipment / part / PDF", 300),
            ("status", "Next action", 175),
            ("comparison", "Cutout check", 165),
            ("part", "Part number", 135),
            ("type", "Kind", 90),
            ("location", "Device / location", 140),
            ("manufacturer", "Manufacturer / model", 250),
            ("pdf", "PDF", 400),
            ("reason", "Reason", 330),
        ):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, anchor="w")
        self.tree.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(
            frame, orient="vertical", command=self.tree.yview
        )
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(
            frame, orient="horizontal", command=self.tree.xview
        )
        horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.configure(
            yscrollcommand=vertical.set, xscrollcommand=horizontal.set
        )
        self.tree.bind("<<TreeviewSelect>>", self._selected)
        self.deferred_pdfs = DeferredTreeRows(self.tree)
        self.tree.bind("<Double-1>", self._double_click)
        self.tree.bind("<ButtonRelease-1>", self._comparison_click)
        self.tree.bind(
            "<ButtonRelease-1>", self._trace_selected_drawing, add=True
        )
        for key in ("Up", "Down", "Home", "End"):
            self.tree.bind(
                f"<KeyRelease-{key}>", self._trace_selected_drawing, add=True
            )
        self.review_controls = review = ttk.Frame(self)
        review.grid(row=8, column=0, columnspan=3, sticky="ew", pady=5)
        review.columnconfigure(3, weight=1)
        ttk.Label(review, text="PDF pages").grid(row=0, column=0)
        ttk.Entry(review, textvariable=self.pages, width=12).grid(
            row=0, column=1, padx=5
        )
        ttk.Label(review, text="Review note / rejection reason").grid(
            row=0, column=2
        )
        ttk.Entry(review, textvariable=self.note).grid(
            row=0, column=3, sticky="ew", padx=5
        )
        ttk.Label(review, text="Model").grid(row=1, column=0)
        ttk.Entry(review, textvariable=self.review_model, width=25).grid(
            row=1, column=1, padx=5, sticky="ew"
        )
        ttk.Label(review, text="Revision (blank if unspecified)").grid(
            row=1, column=2
        )
        ttk.Entry(review, textvariable=self.review_revision).grid(
            row=1, column=3, padx=5, sticky="ew"
        )
        actions = ttk.Frame(self)
        actions.grid(row=9, column=0, columnspan=3, sticky="ew")
        self.review_buttons = []
        for text, command in (
            ("Open PDF", self._open),
            ("Add PDF", self._add),
            ("Use selected PDF", self._use_pdf),
            ("Review PDF", self._review_pdf),
            ("Exclude / include item", self._scope),
            ("Reject PDF", self._reject_pdf),
        ):
            button = ttk.Button(actions, text=text, command=command)
            button.pack(side="left", padx=(0, 5))
            self.review_buttons.append(button)
        self.summary_button = ttk.Button(
            actions,
            text="Comparison summary",
            command=self._show_comparison_summary,
        )
        self.summary_button.pack(side="left", padx=(0, 5))
        self.details = tk.Text(self, height=8, wrap="word", state="disabled")
        self.details.grid(row=11, column=0, columnspan=3, sticky="ew")
        self._traces = [
            (variable, variable.trace_add("write", callback))
            for variable, callback in (
                (self.search, lambda *_: self._populate()),
                (self.part_type, lambda *_: self._populate()),
                (self.issue_filter, lambda *_: self._populate()),
                (self.bom_path, lambda *_: self._inputs_changed()),
                (self.panel_path, lambda *_: self._inputs_changed()),
                (self.outline_path, lambda *_: self._outline_changed()),
                (self.outline_page, lambda *_: self._outline_changed()),
                (self.roots, lambda *_: self._folders_changed()),
            )
        ]
        self.bind(
            "<Destroy>",
            self._destroyed,
            add="+",
        )
        self._toggle_details()
        if self.pdf_discovery_only:
            self.search_button.configure(text="Refresh PDFs")
            self.tree.column("#0", width=320, minwidth=220)
            self.tree.column("location", width=110)
            self.tree.column("manufacturer", width=210)
            self.tree.heading("#0", text="Part / drawing")
            self.tree.heading("status", text="Drawing status")
            self.tree.heading("comparison", text="Review")
            self.status_label.configure(style="Discovery.Muted.TLabel")
            for container in (options, toolbar, actions):
                for widget in container.winfo_children():
                    if isinstance(
                        widget, (ttk.Button, ttk.Checkbutton)
                    ) and widget.cget("text") in {
                        "Compare measurements automatically",
                        "Show more PDFs",
                        "Compare reviewed parts",
                        "Recompare available",
                        "Cross-reference everything",
                        "Comparison summary",
                        "Use selected PDF",
                        "Exclude / include item",
                    }:
                        widget.pack_forget()

    def _excluded(self, row):
        return not self.pdf_discovery_only and is_excluded_part(row)

    def _toggle_details(self):
        detailed = self.show_details.get()
        self.tree.configure(
            displaycolumns=(
                "status",
                "comparison",
                "part",
                "type",
                "location",
                "manufacturer",
                "pdf",
                "reason",
            )
            if detailed
            else ("status", "comparison", "reason", "part", "type")
        )
        if self.pdf_discovery_only:
            self.tree.configure(
                displaycolumns=(
                    "status",
                    "comparison",
                    "part",
                    "type",
                    "location",
                    "manufacturer",
                    "pdf",
                    "reason",
                )
                if detailed
                else (
                    "status",
                    "comparison",
                    "part",
                    "location",
                    "manufacturer",
                    "reason",
                )
            )
            for widget in (self.switch_controls, self.switch_summary_label):
                if detailed:
                    widget.pack(fill="x", before=self.status_label, pady=(3, 0))
                else:
                    widget.pack_forget()
            panes = tuple(map(str, self.split.panes()))
            if str(self.evidence) not in panes:
                self.split.add(self.evidence, weight=2)
            self.organize_button.pack(
                side="left", padx=4
            ) if detailed else self.organize_button.pack_forget()
        for widget in (self.review_controls, self.details):
            widget.grid() if detailed else widget.grid_remove()
        for widget, options in (
            (self.group_controls, {"side": "left"}),
            (self.text_search_option, {"side": "right", "padx": 10}),
            (self.scan_option, {"side": "right", "padx": 10}),
            (self.issues_button, {"side": "right", "padx": 4}),
        ):
            widget.pack(**options) if detailed and not (
                self.pdf_discovery_only and widget is self.scan_option
            ) else widget.pack_forget()
        self.review_buttons[3].configure(
            text="Confirm PDF" if detailed else "Review PDF"
        )

    def _review_pdf(self):
        if not self.show_details.get():
            self.show_details.set(True)
            self._toggle_details()
            self.status.set(
                "Check the PDF pages and add a review note, then click Confirm PDF."
            )
            return
        self._confirm()

    def _destroyed(self, event):
        if event.widget is self:
            self.cancel.set()
            self.deferred_pdfs.clear()
            self._pdf_choice_cache.clear()
            if self._summary_window and self._summary_window.winfo_exists():
                self._summary_window.destroy()
            for token in (
                self._auto_after,
                self._poll_after,
                self._outline_after,
            ):
                if token is not None:
                    self.after_cancel(token)
            self._auto_after = self._poll_after = None
            self._outline_after = None
            for variable, token in self._traces:
                variable.trace_remove("write", token)
            self._traces.clear()

    def _cross_reference_components(self):
        if not self.project or not self.project.get("outline_organization"):
            messagebox.showinfo(
                "Outline needed",
                "Find the BOM parts and organize the outline first.",
                parent=self,
            )
            return
        if Path(self.bom_path.get().strip()) != Path(
            self.project["bom"]["path"]
        ):
            messagebox.showinfo(
                "BOM changed",
                "Find the selected BOM parts and organize the outline again.",
                parent=self,
            )
            return
        if self.running:
            messagebox.showinfo(
                "Working",
                "Wait for the current inventory task to finish.",
                parent=self,
            )
            return
        from component_cross_reference_ui import ComponentCrossReferenceWindow

        ComponentCrossReferenceWindow(
            self, self.project, self.panel_path.get().strip()
        )

    def _browse(self, variable, suffix):
        path = filedialog.askopenfilename(
            parent=self, filetypes=((suffix.upper(), f"*.{suffix}"),)
        )
        if path:
            variable.set(path)

    def _inputs_changed(self):
        self._auto_attempt_key = None
        if (
            self._switch_filter
            and self.project
            and Path(self.bom_path.get().strip())
            != Path(self.project["bom"]["path"])
        ):
            self._switch_filter = None
            self.switch_summary.set(
                "Actual BOM changed. Find its PDFs again before linking switches."
            )
        if self.project:
            self.project.pop("automatic_comparison", None)
            for item in self.project["items"]:
                item.pop("measurement_comparison", None)
                item.pop("candidate_comparisons", None)
            self.project.pop("comparison_in_progress", None)
        self._populate()

    def _folders_changed(self):
        if self.project and not self.running:
            self.status.set(
                "Folder list changed. Click Find part PDFs to search these folders."
            )

    def _search_inputs_match(self, project):
        normalize = lambda paths: [source_key(p) for p in paths]
        return (
            Path(self.bom_path.get().strip()) == Path(project["bom"]["path"])
            and normalize(parse_search_folders(self.roots.get()))
            == normalize(project["search_folders"])
            and self.search_text.get()
            == bool(project.get("native_text_search", False))
        )

    def _outline_changed(self):
        self._outline_attempt_key = None
        self.outline_error = ""
        if self.project:
            organization = self.project.pop("outline_organization", None)
            if organization:
                self._saved_outline_tree = organization["tree"]
        self._populate()
        self._queue_organize()

    def _organization_arguments(self):
        report = getattr(self.material_tab, "report", None)
        material_var = getattr(self.material_tab, "material_path", None)
        pages_var = getattr(self.material_tab, "pages", None)
        local = (self.project.get("outline_organization") or {}).get("tree")
        existing = (
            local
            or getattr(self, "_saved_outline_tree", None)
            or self.part_tree_provider()
        )
        material_source = (
            material_var.get().strip()
            if material_var and material_var.get().strip()
            else (existing or {}).get("material_list", {}).get("path")
            or self.outline_path.get().strip()
        )
        if report and (
            source_key(report.get("material_list", {}).get("path"))
            != source_key(material_source)
            or report.get("actual_bom", {}).get("sha256")
            != self.project["bom"]["sha256"]
        ):
            report = None
        return {
            "project": deepcopy(self.project),
            "outline_path": self.outline_path.get().strip(),
            "outline_page": int(self.outline_page.get()),
            "material_path": material_source,
            "material_pages": pages_var.get() if pages_var else "1",
            "material_report": deepcopy(report),
            "existing_tree": deepcopy(existing),
        }

    @staticmethod
    def _organization_key(arguments):
        data = {k: v for k, v in arguments.items() if k != "project"}
        data["bom"] = arguments["project"]["bom"]
        # Compare source and parent links, independently of cutout/PDF reviews.
        tree = data.get("existing_tree")
        if tree:
            data["existing_tree"] = {
                "outline": tree.get("outline"),
                "material_sha256": tree.get("material_sha256"),
                "bom_sha256": tree.get("bom_sha256"),
                "parents": [
                    (
                        n["tag"],
                        n.get("parent_tag"),
                        n.get("equipment_association"),
                    )
                    for n in tree["nodes"]
                ],
            }
        return hashlib.sha256(
            json.dumps(data, sort_keys=True).encode()
        ).hexdigest()

    def _queue_organize(self):
        if self._outline_after is not None:
            self.after_cancel(self._outline_after)
        self._outline_after = self.after(350, self._maybe_organize)

    def _organize(self):
        if not self.project or not self.outline_path.get().strip():
            messagebox.showinfo(
                "Outline inputs",
                "Find the actual BOM PDFs and choose the outline PDF first.",
                parent=self,
            )
            return
        try:
            if int(self.outline_page.get()) < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Outline page",
                "Enter a positive outline label page number.",
                parent=self,
            )
            return
        self._outline_attempt_key = None
        self._maybe_organize()

    def _maybe_organize(self):
        if self._outline_after is not None:
            self.after_cancel(self._outline_after)
        self._outline_after = None
        if not self.project or not self.outline_path.get().strip():
            return False
        if Path(self.bom_path.get().strip()) != Path(
            self.project["bom"]["path"]
        ):
            return False
        if self.running or self.is_comparing():
            self._outline_after = self.after(500, self._maybe_organize)
            return True
        try:
            arguments = self._organization_arguments()
            if arguments["outline_page"] < 1:
                return False
        except ValueError:
            return False
        key = self._organization_key(arguments)
        if key == self._outline_attempt_key:
            return False
        self._outline_attempt_key = self._outline_job_key = key
        self._start("organize", arguments)
        return True

    def _set_outline_group(self):
        selected = self.tree.selection()
        row = selected[0] if selected else None
        if (
            not row
            or not self.project
            or not self.project.get("outline_organization")
        ):
            return
        index = self.locations[row][0] if row in self.locations else None
        node_tag = self.row_nodes.get(row)
        group = self.group_locations.get(row)
        reviewed_bom_device = bool(
            group and group.get("device", {}).get("bom_match")
        )
        if reviewed_bom_device:
            node_tag = group["group"]["node_tag"]
        if group and group["kind"] == "equipment":
            messagebox.showinfo(
                "Select a part",
                "Select a device or BOM part to change its outline group.",
                parent=self,
            )
            return
        parent = self.outline_group_choice.get().partition(":")[0]
        note = simpledialog.askstring(
            "Outline group evidence",
            "What outline or material-list evidence puts this device or part in the selected group?",
            parent=self,
        )
        if note is None:
            return
        try:
            indexes = (
                group["indexes"]
                if group
                and group["kind"] == "device"
                and (not node_tag or reviewed_bom_device)
                else [index]
            )
            for item_index in indexes:
                set_outline_group(
                    self.project, item_index, parent, note, node_tag=node_tag
                )
            self._populate()
            moved = next(
                (
                    r
                    for r, tag in self.row_nodes.items()
                    if tag == node_tag
                    and node_tag
                    and self.group_locations.get(r, {}).get("kind") == "device"
                ),
                None,
            )
            if moved is None and index is not None:
                moved = next(
                    (
                        r
                        for r, location in self.locations.items()
                        if location == (index, None)
                    ),
                    None,
                )
            if moved:
                self.tree.selection_set(moved)
                self.tree.see(moved)
                self._selected(None)
        except ValueError as error:
            messagebox.showerror("Cannot set group", str(error), parent=self)

    def _queue_auto_compare(self, *, force=False):
        if self.pdf_discovery_only:
            return
        if force:
            self._auto_attempt_key = None
        if self._auto_after is not None:
            self.after_cancel(self._auto_after)
        self._auto_after = self.after(300, self._maybe_auto_compare)

    def _auto_toggled(self):
        self._manual_auto = False
        self._queue_auto_compare(force=True)
        if not self.auto_compare.get() and self.running and self._job_key:
            self.cancel.set()

    def _scans_toggled(self):
        if self.project:
            self.project["automatic_ocr"] = self.read_scans.get()
        if self.running and self._job_key:
            self._restart_auto = True
            self.cancel.set()
        self._queue_auto_compare(force=True)

    def _recompare(self):
        self._manual_auto = True
        self._queue_auto_compare(force=True)

    def _maybe_auto_compare(self):
        if self.pdf_discovery_only:
            return False
        if self._auto_after is not None:
            self.after_cancel(self._auto_after)
        self._auto_after = None
        if (
            not (self.auto_compare.get() or self._manual_auto)
            or not self.project
        ):
            return
        if self.running or self.is_comparing():
            self._auto_after = self.after(500, self._maybe_auto_compare)
            return
        if self._maybe_organize():
            return
        panel = self.panel_path.get().strip()
        if not panel or Path(panel).suffix.lower() != ".dxf":
            return
        if Path(self.bom_path.get().strip()) != Path(
            self.project["bom"]["path"]
        ):
            return
        self.project["automatic_ocr"] = self.read_scans.get()
        key = comparison_request_key(self.project, panel)
        if key == self._auto_attempt_key:
            return
        self._auto_attempt_key = key
        self._job_key = key
        self._job_manual = self._manual_auto
        self._manual_auto = False
        self._start(
            "auto", {"project": deepcopy(self.project), "panel_path": panel}
        )

    def _material_search_key(self):
        report = (
            getattr(self.material_tab, "report", None)
            or (self.project or {}).get("material_report")
            or {}
        )
        source = report.get("material_list") or {}
        return (
            source_key(source.get("path")),
            source.get("sha256"),
            tuple(source.get("pages", [])),
            self.material_tab.material_path.get()
            if self.material_tab
            else None,
            self.material_tab.pages.get() if self.material_tab else None,
        )

    def _all_parts(self):
        if self.running:
            return
        from all_parts_ui import AllPartsWindow

        try:
            refresh_bom(self.bom_path)
            path = self.bom_path.get().strip()
            roots = parse_search_folders(self.roots.get())
            if not Path(path).is_file() or not roots:
                raise ValueError(
                    "Choose the actual BOM PDF and at least one PDF search folder."
                )
            material = self.material_tab
            material_input = (
                (
                    material.material_path.get().strip(),
                    material.pages.get().strip(),
                )
                if material is not None and material.material_path.get().strip()
                else None
            )
            window = self.__dict__.get("_all_parts_window")
            if window is not None and window.winfo_exists():
                if (
                    window.bom_path == path
                    and window.roots == roots
                    and window.material_input == material_input
                ):
                    window.material_report = deepcopy(
                        getattr(material, "report", None)
                        or (self.project or {}).get("material_report")
                    )
                    window.lift()
                    return window
                if window.running:
                    raise ValueError(
                        "Finish or cancel the All Parts operation first."
                    )
                window.destroy()
            self._all_parts_window = AllPartsWindow(
                self,
                bom_path=path,
                roots=roots,
                material_report=getattr(material, "report", None)
                or (self.project or {}).get("material_report"),
                material_input=material_input,
            )
            self._all_parts_window.parts_lists = list(
                (self.project or {}).get("all_parts_lists", [])
            )
            if self._all_parts_window.parts_lists:
                self._all_parts_window.extra_label.set(
                    "; ".join(
                        Path(p).name for p in self._all_parts_window.parts_lists
                    )
                )
            return self._all_parts_window
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror("All parts & PDFs", str(error), parent=self)

    def _find(self, *, refresh_folders=False, defer_pdf_search=False):
        if (
            self.__dict__.get("_all_parts_window") is not None
            and self._all_parts_window.winfo_exists()
            and self._all_parts_window.running
        ):
            self.status.set(
                "All parts & PDFs is searching. Finish or cancel that search first."
            )
            return
        if self.running:
            return
        try:
            refresh_bom(self.bom_path)
        except (OSError, ValueError, RuntimeError) as error:
            self.status.set(str(error))
            return
        self._auto_attempt_key = None
        path = self.bom_path.get().strip()
        roots = parse_search_folders(self.roots.get())
        if not Path(path).is_file() or not roots:
            messagebox.showerror(
                "Missing inputs",
                "Choose the actual BOM PDF and at least one search folder.",
                parent=self,
            )
            return
        if self.pdf_discovery_only and not defer_pdf_search and (
            not (self.project or {}).get('outline_organization')
        ):
            self.status.set('Run the workflow to read the current outline before finding its part PDFs.')
            return
        cache = default_index_directory().parent / "bom-pdf-text.sqlite"
        self._search_material_request = deepcopy(self._material_search_key())
        self._start(
            "search",
            {
                "bom_path": path,
                "roots": roots,
                "search_text": self.search_text.get(),
                "cache_path": cache,
                "folder_index_directory": default_index_directory(),
                "review_store": self.review_store,
                "refresh_folders": refresh_folders,
                "defer_pdf_search": defer_pdf_search,
                "previous": deepcopy(self.project),
                "pdf_discovery_only": self.pdf_discovery_only,
                "material_report": deepcopy(
                    getattr(self.material_tab, "report", None)
                    or (self.project or {}).get("material_report")
                ),
            },
        )

    def _catalogue_action(self, action):
        if self.running:
            return
        if not self.project or Path(self.bom_path.get().strip()) != Path(
            self.project["bom"]["path"]
        ):
            self.status.set(
                "Find part PDFs for the current BOM before using its drawing catalogue."
            )
            return
        choose = (
            filedialog.asksaveasfilename
            if action == "export"
            else filedialog.askopenfilename
        )
        options = dict(
            parent=self,
            title={
                "import": "Import engineering drawing links (requires review)",
                "export": "Export drawing catalogue and missing-part request list",
                "test": "Choose engineer-confirmed drawing answers",
            }[action],
            filetypes=(("CSV", "*.csv"),),
        )
        if action == "export":
            options.update(
                defaultextension=".csv", initialfile="drawing-catalogue.csv"
            )
        path = choose(**options)
        if path:
            self._start(
                "catalogue_" + action,
                dict(
                    project=deepcopy(self.project),
                    path=path,
                    store=self.review_store,
                ),
            )

    def _choose_bom_match(self):
        if self.running or not self.project:
            return
        selected = self.tree.selection()
        row = selected[0] if selected else ""
        context = self.group_locations.get(row)
        while context is None and row:
            row = self.tree.parent(row)
            context = self.group_locations.get(row)
        if not context or not context["group"]["tag"]:
            self.status.set(
                "Select an NP equipment row, then choose its matching BOM item."
            )
            return
        if not context["group"].get("component_pdf_required", True):
            self.status.set(LABEL_ONLY_STATUS + ". " + LABEL_ONLY_NOTE)
            return
        from bom_match_ui import BomMatchPicker

        project = self.project
        tag = context["group"]["tag"]
        description = (
            context.get("material", {}).get("description")
            or context["group"]["label"]
        )

        def apply(index, note):
            if self.running or self.project is not project:
                raise ValueError(
                    "Project changed while choosing a match. Reopen the BOM match picker."
                )
            bind_bom_item(project, tag, index, note)
            self._populate()
            self.status.set(
                f"BOM item {project['items'][index]['bom']['item']} linked to {tag}. Verify physical placement and measurements separately."
            )

        return BomMatchPicker(self, project, description, apply, tag=tag)

    def _trace_selected_drawing(self, _event=None):
        if self.running:
            self._diagram_pending = True
            return
        if not self.project or not self.project.get("outline_organization"):
            return
        selected = self.tree.selection()
        context = self.group_locations.get(selected[0]) if selected else None
        if not context or context.get("kind") != "equipment":
            return
        group = context["group"]
        if not group.get("tag") or not group.get(
            "component_pdf_required", True
        ):
            return
        from comparison.drawing_part_links import current_drawing_search

        tree = self.project["outline_organization"]["tree"]
        node = next(
            (node for node in tree["nodes"] if node["tag"] == group["tag"]),
            None,
        )
        if node is None or current_drawing_search(tree, node):
            return
        self._start(
            "diagram", {"project": deepcopy(self.project), "tag": node["tag"]}
        )

    def _load_tag_detail_map(self):
        if (
            self.running
            or not self.project
            or not self.project.get("outline_organization")
        ):
            self.status.set(
                "Find part PDFs and organize this project outline before loading a tag/detail map."
            )
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="Choose project tag/detail map",
            filetypes=(("JSON", "*.json"),),
        )
        if path:
            self._tag_map_request = (
                self.project["bom"]["sha256"],
                deepcopy(
                    self.project["outline_organization"]["tree"]["outline"]
                ),
            )
            self._start(
                "tag_map", {"project": deepcopy(self.project), "map_path": path}
            )

    def _next_issue(self):
        rows = []

        def collect(parent=""):
            for row in self.tree.get_children(parent):
                location = self.locations.get(row)
                context = self.group_locations.get(row, {})
                if location is not None and location[1] is None:
                    item = self.project["items"][location[0]]
                    if self._item_issue_flags.get(item["id"]):
                        rows.append(row)
                elif context.get("kind") == "material" or (
                    context.get("kind") == "equipment"
                    and not context.get("indexes")
                    and context["group"].get("component_pdf_required", True)
                ):
                    rows.append(row)
                collect(row)

        if not self.project:
            return
        collect()
        if not rows:
            self.status.set("No issues match the current search and filters.")
            return
        selected = self.tree.selection()
        current = selected[0] if selected else None
        while current and current not in rows:
            current = self.tree.parent(current)
        row = (
            rows[(rows.index(current) + 1) % len(rows)]
            if current in rows
            else rows[0]
        )
        self.tree.selection_set(row)
        self.tree.focus(row)
        self.tree.see(row)
        self.show_details.set(True)
        self._toggle_details()
        self._selected(None)

    def _find_online(self):
        if self.running:
            return
        if not self.project:
            messagebox.showinfo(
                "Find missing online",
                "Run Find part PDFs first so the BOM and local references are available.",
                parent=self,
            )
            return
        from comparison.online_pdf import browser_search_reference, missing_local_pdf, equipment_search_rows
        import webbrowser

        selected = self.tree.selection()
        if not selected:
            self.status.set(
                "Select the part or equipment row to search online."
            )
            return
        location = self._selection_location()
        context = self.group_locations.get(selected[0]) or {}
        if not context.get("group", {}).get("component_pdf_required", True):
            self.status.set(LABEL_ONLY_STATUS + ". " + LABEL_ONLY_NOTE)
            return
        indexes = context.get("indexes", set())
        if location is None and len(indexes) == 1:
            location = (next(iter(indexes)), None)
        if location is None:
            material = context.get("material") or {}
            description = (
                material.get("description")
                or context.get("device", {}).get("label")
                or context.get("group", {}).get("label", "")
            )
            if not description or (
                context.get("kind") == "equipment"
                and not context.get("group", {}).get("tag")
            ):
                self.status.set(
                    "Select a specific part or labeled equipment row to search online."
                )
                return
            matches = (
                [material]
                if material.get("manufacturer_info")
                else equipment_search_rows(self.project, description)
            )
            if len(matches) != 1:
                self.status.set(
                    f"{description}: multiple manufacturer/remarks matches; select the specific BOM or material part."
                    if matches
                    else f"{description}: no manufacturer/remarks match found. Select the matching BOM or material row to narrow the search."
                )
                if matches:
                    self._details(
                        "Possible search references (ownership remains unconfirmed):\n"
                        + "\n".join(
                            f"{row.get('manufacturer_info', '')} | Remarks: {row.get('remarks') or row.get('location') or row.get('device', '')} | {row.get('description', '')}"
                            for row in matches
                        )
                    )
                return
            try:
                reference = browser_search_reference(
                    dict(
                        matches[0],
                        part_number=matches[0].get("part_number", ""),
                    )
                )
            except ValueError as error:
                self.status.set(str(error))
                return
            webbrowser.open(reference["url"])
            self.status.set(
                f"Searching {description} using manufacturer {matches[0]['manufacturer_info']} and remarks/location. Outline ownership remains unconfirmed."
            )
            return
        index = location[0]
        item = self.project["items"][index]
        if not missing_local_pdf(item):
            self.status.set(
                "This part already has a local PDF. Select a missing part to search online."
            )
            return
        try:
            reference = browser_search_reference(item["bom"])
        except ValueError as error:
            self.status.set(str(error))
            return
        for missing in self.project["items"]:
            if (
                missing["required"]
                and missing_local_pdf(missing)
                and missing.get("online_reference", {}).get("kind")
                not in {"pdf", "product_page"}
            ):
                try:
                    missing["online_reference"] = browser_search_reference(
                        missing["bom"]
                    )
                except ValueError:
                    continue
        webbrowser.open(reference["url"])
        self._populate()
        self.status.set(
            "Search opened in your browser. Select this part and use Attach web link for the matching PDF or product page."
        )

    def _attach_online(self):
        if self.running or not self.project:
            return
        location = self._selection_location()
        if location is None:
            self.status.set(
                "Select the missing part before attaching a web reference."
            )
            return
        item = self.project["items"][location[0]]
        url = simpledialog.askstring(
            "Attach online part reference",
            "Paste the public HTTPS URL of the exact part PDF or manufacturer/distributor product page:",
            parent=self,
        )
        if url:
            self._start(
                "online",
                {
                    "project": deepcopy(self.project),
                    "item_id": item["id"],
                    "url": url.strip(),
                },
            )

    def _start(self, kind, arguments):
        window = self.__dict__.get("_all_parts_window")
        if window is not None and window.winfo_exists() and window.running:
            self.status.set(
                "All parts & PDFs is busy. Finish or cancel that operation first."
            )
            return
        # Timers can start a job while a modal dialog is open; never run two workers on one queue.
        if self.running:
            self.status.set("Busy. Wait for the current operation or cancel it first.")
            return
        self._job_kind = kind
        self._outline_partial_key = None
        self.running = True
        self.cancel = threading.Event()
        if kind == "auto":
            self.project.pop("automatic_comparison", None)
            for item in self.project["items"]:
                item.pop("measurement_comparison", None)
                item.pop("candidate_comparisons", None)
            self._populate()
        self._buttons()
        self.status.set(
            "Searching online for missing part references…"
            if kind == "online"
            else "Refreshing saved part PDF evidence…"
            if kind == "inspect"
            else "Reading actual BOM and searching PDFs…"
            if kind == "search"
            else "Automatically extracting and comparing available PDF measurements…"
            if kind == "auto"
            else "Reading the outline and organizing equipment and parts…"
            if kind == "organize"
            else "Tracing the selected nameplate through drawing identifiers to its BOM part..."
            if kind == "diagram"
            else "Loading the project tag/detail map…"
            if kind == "tag_map"
            else "Preparing reviewed part PDFs for DXF comparison…"
        )
        threading.Thread(
            target=self._worker,
            args=(kind, arguments, self.events, self.cancel),
            daemon=True,
        ).start()
        self._poll_after = self.after(100, self._poll)

    @staticmethod
    def _worker(kind, arguments, events, cancel):
        progress = lambda message: events.put(("progress", message))
        try:
            if kind.startswith("catalogue_"):
                from comparison.drawing_catalogue import import_drawing_list, export_drawing_list, evaluate_drawing_search
                from input.pdf_dimensions import file_digest

                project = arguments["project"]
                if (
                    file_digest(project["bom"]["path"])
                    != project["bom"]["sha256"]
                ):
                    raise ValueError(
                        "BOM changed. Find part PDFs again before using its drawing catalogue."
                    )
                if kind == "catalogue_import":
                    result = import_drawing_list(
                        arguments["path"],
                        arguments["store"],
                        project["bom"]["sha256"],
                        cancel=cancel,
                    )
                elif kind == "catalogue_export":
                    result = export_drawing_list(
                        arguments["path"], project, arguments["store"]
                    )
                else:
                    result = evaluate_drawing_search(
                        project, arguments["path"], cancel=cancel
                    )
            elif kind == "online":
                from comparison.online_pdf import attach_online_reference

                result = attach_online_reference(
                    **arguments, progress=progress, cancel=cancel
                )
            elif kind == "tag_map":
                from comparison.project_layout import apply_tag_detail_map

                result = apply_tag_detail_map(
                    **arguments, progress=progress, cancel=cancel
                )
            elif kind == "diagram":
                from comparison.drawing_part_links import trace_drawing_parts

                result = dict(
                    tag=arguments["tag"],
                    search=trace_drawing_parts(
                        **arguments, progress=progress, cancel=cancel
                    ),
                )
            elif kind == "search":
                result = build_bom_inventory(
                    **arguments,
                    progress=progress,
                    cancel=cancel,
                    on_result=lambda update: events.put(
                        ("lookup_partial", update)
                    ),
                )
            elif kind == "auto":
                arguments = dict(arguments)
                arguments.setdefault(
                    "cache_dir",
                    Path(tempfile.gettempdir())
                    / "PanelPartVerification"
                    / "bom-checks",
                )
                result = compare_available_bom_pdfs(
                    **arguments,
                    progress=progress,
                    cancel=cancel,
                    on_result=lambda update: events.put(("partial", update)),
                    incremental_results=True,
                )
            elif kind == "organize":
                result = organize_from_outline(
                    **arguments,
                    progress=progress,
                    cancel=cancel,
                    on_result=lambda update: events.put(
                        (
                            "outline_partial",
                            BomPdfTab._organization_key(arguments),
                            update,
                        )
                    ),
                )
            elif kind == "inspect":
                result = arguments["project"]
                result["drawing_errors"] = inspect_part_drawings(
                    result["items"],
                    arguments["cache_path"],
                    progress=progress,
                    cancel=cancel,
                )
                from comparison.pdf_match_memory import restore_pdf_reviews

                result["drawing_errors"].extend(
                    restore_pdf_reviews(
                        result["items"], result["bom"]["sha256"], cancel=cancel
                    )
                )
            else:
                result = prepare_bom_comparison(
                    **arguments, progress=progress, cancel=cancel
                )
            events.put(("done", kind, result))
        except PdfExtractionCancelled:
            events.put(("cancel",))
        except Exception as error:
            events.put(("error", str(error), arguments.get("project")))

    def _cancel_operation(self):
        self.cancel.set()
        self.cancel_button.configure(state="disabled")
        self.status.set(
            "Cancel requested. Finishing the current file or OCR call; completed readings are kept."
        )

    def _poll(self):
        self._poll_after = None
        if not self.winfo_exists():
            return
        partial_updates = set()
        outline_updated = False
        current_outline_key = None
        current_key = None
        check_maps = {}
        try:
            # Leave time for clicks and scrolling even when the worker is ahead.
            for _ in range(64):
                event = self.events.get_nowait()
                if event[0] == "progress":
                    if not self.cancel.is_set():
                        self.status.set(event[1])
                elif event[0] == "outline_partial":
                    if current_outline_key is None:
                        try:
                            current_outline_key = self._organization_key(
                                self._organization_arguments()
                            )
                        except (ValueError, TypeError, KeyError):
                            current_outline_key = None
                    if (
                        self.project
                        and self.running
                        and not self.cancel.is_set()
                        and event[1] == self._outline_job_key
                        and current_outline_key
                        in {
                            self._outline_job_key,
                            getattr(self, "_outline_partial_key", None),
                        }
                        and Path(self.bom_path.get().strip())
                        == Path(self.project["bom"]["path"])
                    ):
                        update = event[2]
                        if "project" in update:
                            self.project["outline_organization"] = update[
                                "project"
                            ]["outline_organization"]
                            self._outline_partial_key = self._organization_key(
                                self._organization_arguments()
                            )
                            outline_updated = True
                        else:
                            from comparison.drawing_part_links import current_drawing_search

                            tree = self.project.get(
                                "outline_organization", {}
                            ).get("tree", {})
                            node = next(
                                (
                                    node
                                    for node in tree.get("nodes", [])
                                    if node["tag"] == update["tag"]
                                ),
                                None,
                            )
                            if node and current_drawing_search(
                                tree,
                                dict(node, drawing_search=update["search"]),
                            ):
                                node["drawing_search"] = update["search"]
                                outline_updated = True
                elif event[0] == "lookup_partial":
                    update = event[1]
                    if (
                        self.running
                        and not self.cancel.is_set()
                        and self._search_inputs_match(update)
                        and self._search_material_request
                        == self._material_search_key()
                    ):
                        if (
                            not self.project
                            or self.project["bom"]["sha256"]
                            != update["bom"]["sha256"]
                        ):
                            self.project = update
                        else:
                            for item, found in zip(
                                self.project["items"], update["items"]
                            ):
                                if (
                                    item["id"] != found["id"]
                                    or item["bom"] != found["bom"]
                                ):
                                    continue
                                known = {
                                    candidate["path"]: candidate
                                    for candidate in item["candidates"]
                                }
                                selected = {
                                    item[key]["path"]
                                    for key in ("confirmed_pdf", "auto_pdf")
                                    if item.get(key)
                                }
                                for candidate in found["candidates"]:
                                    old = known.get(candidate["path"])
                                    if old is None:
                                        item["candidates"].append(candidate)
                                    elif not (
                                        old.get("manual")
                                        or old.get("pdf_review")
                                        or old.get("rejected")
                                        or old["path"] in selected
                                    ):
                                        old.update(candidate)
                            self.project["lookup_in_progress"] = True
                        self._populate()
                        self.status.set(
                            "Matching PDFs and pages are available now. Native lookup / unresolved-part OCR is still running."
                        )
                elif event[0] == "partial":
                    update = event[1]
                    if current_key is None and self.project:
                        current_key = comparison_request_key(
                            self.project, self.panel_path.get()
                        )
                    if (
                        self.project
                        and self.running
                        and not self.cancel.is_set()
                        and (self.auto_compare.get() or self._job_manual)
                        and update["request_key"] == self._job_key
                        and update["request_key"] == current_key
                        and Path(self.bom_path.get().strip())
                        == Path(self.project["bom"]["path"])
                    ):
                        item = next(
                            (
                                i
                                for i in self.project["items"]
                                if i["id"] == update["item_id"]
                            ),
                            None,
                        )
                        if item:
                            if "pdf_shortlist" in update:
                                item["pdf_shortlist"] = update["pdf_shortlist"]
                            if "candidate_comparison" in update:
                                check = update["candidate_comparison"]
                                checks = item.setdefault(
                                    "candidate_comparisons", []
                                )
                                paths = check_maps.get(item["id"])
                                if paths is None:
                                    paths = check_maps[item["id"]] = {
                                        source_key(
                                            (c.get("source_pdf") or {}).get(
                                                "path"
                                            )
                                            or c.get("path")
                                        ): n
                                        for n, c in enumerate(checks)
                                    }
                                path = source_key(
                                    (check.get("source_pdf") or {}).get("path")
                                    or check.get("path")
                                )
                                if path in paths:
                                    checks[paths[path]] = check
                                else:
                                    paths[path] = len(checks)
                                    checks.append(check)
                            else:
                                item["candidate_comparisons"] = update[
                                    "candidate_comparisons"
                                ]
                                check_maps.pop(item["id"], None)
                            item["measurement_comparison"] = update[
                                "measurement_comparison"
                            ]
                            self.project["comparison_in_progress"] = update[
                                "request_key"
                            ]
                            partial_updates.add(
                                self.project["items"].index(item)
                            )
                else:
                    current_key = None
                    self.running = False
                    if self.cancel.is_set() or event[0] == "cancel":
                        self._manual_auto = False
                        if self.project:
                            self.project.pop("comparison_in_progress", None)
                            self._auto_attempt_key = comparison_request_key(
                                self.project, self.panel_path.get()
                            )
                            if self._restart_auto:
                                self._auto_attempt_key = None
                                self._manual_auto = self._job_manual
                            try:
                                self._outline_attempt_key = (
                                    self._organization_key(
                                        self._organization_arguments()
                                    )
                                )
                            except ValueError:
                                pass
                        self._populate()
                        self.status.set(
                            "Canceled. Completed PDF checks and reviewed selections are retained."
                        )
                        self._restart_auto = False
                    elif event[0] == "error":
                        self._diagram_pending = False
                        if self._job_key and self.project:
                            self.project.pop("comparison_in_progress", None)
                            for item in self.project["items"]:
                                item.pop("candidate_comparisons", None)
                                item.pop("measurement_comparison", None)
                        # Keep the current project: the worker's copy is from
                        # the start of the job and may be half updated.
                        if getattr(self, "_job_kind", None) == "organize":
                            self.outline_error = event[1]
                        self._populate()
                        self.status.set(event[1])
                        if (
                            not self._job_key
                            and getattr(self, "_job_kind", None) != "organize"
                        ):
                            messagebox.showerror(
                                "BOM PDF processing failed",
                                event[1],
                                parent=self,
                            )
                    elif event[1].startswith("catalogue_"):
                        if event[1] == "catalogue_import":
                            self.status.set(
                                f"Imported {event[2]} drawing links. Updating the search; imported links require PDF review."
                            )
                            self.after_idle(self._find)
                        elif event[1] == "catalogue_export":
                            self.status.set(
                                f"Exported {event[2]} drawing-list rows. Ask engineering to fill in missing PDF paths or drawing numbers; import their CSV to use the links."
                            )
                        else:
                            result = event[2]
                            rate = (
                                f"{result['top_two_rate']:.0%}"
                                if result["top_two_rate"] is not None
                                else "not measured"
                            )
                            message = (
                                f"Correct drawing in first two suggestions: {result['top_two_hits']}/{result['accessible_parts']} ({rate}). "
                                f"{result['unavailable_parts']} reference parts have no accessible PDF; {result['unmatched_reference_parts']} are outside this BOM. "
                                "This measures only the supplied answers. Ranking points are not accuracy percentages."
                            )
                            self.show_details.set(True)
                            self._toggle_details()
                            self._details(message)
                            # Keep pending view refreshes from hiding this result.
                            self.after_idle(self.status.set, message)
                    elif event[1] == "online":
                        result = event[2]
                        if self.project and self._search_inputs_match(result):
                            saved = {
                                item["id"]: item for item in result["items"]
                            }
                            for item in self.project["items"]:
                                other = saved.get(item["id"])
                                if (
                                    other
                                    and other["bom"] == item["bom"]
                                    and other.get("online_reference")
                                ):
                                    item["online_reference"] = other[
                                        "online_reference"
                                    ]
                            self._populate()
                            self.status.set(
                                "Online reference attached as a review placeholder. Add the downloaded local PDF before measurement comparison."
                            )
                    elif event[1] == "diagram":
                        from comparison.drawing_part_links import current_drawing_search

                        tree = (
                            (self.project or {})
                            .get("outline_organization", {})
                            .get("tree")
                        )
                        node = next(
                            (
                                n
                                for n in (tree or {}).get("nodes", [])
                                if n["tag"] == event[2]["tag"]
                            ),
                            None,
                        )
                        search = event[2]["search"]
                        if node and current_drawing_search(
                            tree, dict(node, drawing_search=search)
                        ):
                            node["drawing_search"] = search
                            self._populate()
                            self.status.set(
                                event[2]["tag"] + ": " + search["message"]
                            )
                        else:
                            self.status.set(
                                "Project inputs changed. Select the nameplate again to trace the current drawing."
                            )
                    elif event[1] == "inspect":
                        result = event[2]
                        if self.project and self._search_inputs_match(result):
                            refreshed_items = {
                                i["id"]: i for i in result["items"]
                            }
                            for item in self.project["items"]:
                                refreshed_item = refreshed_items[item["id"]]
                                refreshed = {
                                    c["path"]: c
                                    for c in refreshed_item["candidates"]
                                }
                                for key in (
                                    "confirmed_pdf",
                                    "auto_pdf",
                                    "pdf_reviews",
                                    "measurement_comparison",
                                    "candidate_comparisons",
                                    "pdf_shortlist",
                                ):
                                    if key in refreshed_item:
                                        item[key] = refreshed_item[key]
                                    else:
                                        item.pop(key, None)
                                for candidate in item["candidates"]:
                                    source = refreshed.get(candidate["path"])
                                    if source:
                                        for key in (
                                            "dimensional_pdf",
                                            "dimension_pages",
                                            "drawing_rejection",
                                            "dimension_sha256",
                                            "part_document",
                                            "content_sha256",
                                            "content_path",
                                            "pdf_review",
                                            "rejected",
                                        ):
                                            if key in source:
                                                candidate[key] = source[key]
                                            else:
                                                candidate.pop(key, None)
                            self.project["drawing_errors"] = result[
                                "drawing_errors"
                            ]
                            self._populate()
                            if result["drawing_errors"]:
                                self.status.set(
                                    f"PDF evidence refreshed; {len(result['drawing_errors'])} file/review issues. Check Search issues in Details / settings."
                                )
                            self._queue_organize()
                        else:
                            self.status.set(
                                "Inputs changed. Find part PDFs again for the current project."
                            )
                    elif event[1] == "tag_map":
                        current = (
                            (
                                self.project["bom"]["sha256"],
                                self.project.get("outline_organization", {})
                                .get("tree", {})
                                .get("outline"),
                            )
                            if self.project
                            else None
                        )
                        if (
                            current == self._tag_map_request
                            and self._search_inputs_match(event[2])
                        ):
                            self.project = event[2]
                            self._populate()
                            data = self.project["tag_detail_map"]
                            self.status.set(
                                f"{data['project']}: loaded {len(data['entries'])} tag/detail entries. {len(data['issues'])} review notes; see Details / settings."
                            )
                            self._details(
                                "\n".join(data["issues"])
                                or "All supplied detail names were found in the enclosure PDF. Verify dimensions separately."
                            )
                        else:
                            self.status.set(
                                "Project inputs changed. Load the tag/detail map again for the current project."
                            )
                    elif event[1] == "search":
                        if (
                            self._search_inputs_match(event[2])
                            and getattr(
                                self,
                                "_search_material_request",
                                self._material_search_key(),
                            )
                            == self._material_search_key()
                        ):
                            self.project = event[2]
                            if self.material_tab and self.project.get(
                                "material_report"
                            ):
                                self.material_tab.report = deepcopy(
                                    self.project["material_report"]
                                )
                            self._populate()
                            self._queue_organize()
                        else:
                            self.status.set(
                                "Search inputs changed. Click Find part PDFs again for the current BOM and folders."
                            )
                    elif event[1] == "organize":
                        try:
                            current_key = self._organization_key(
                                self._organization_arguments()
                            )
                        except ValueError:
                            current_key = None
                        if (
                            current_key
                            in {
                                self._outline_job_key,
                                getattr(self, "_outline_partial_key", None),
                            }
                            and current_key is not None
                            and Path(self.bom_path.get().strip())
                            == Path(event[2]["bom"]["path"])
                        ):
                            self.project = event[2]
                            self.outline_error = ""
                            self._outline_attempt_key = self._organization_key(
                                self._organization_arguments()
                            )
                            self._populate()
                            searches = [
                                node["drawing_search"]
                                for node in self.project[
                                    "outline_organization"
                                ]["tree"]["nodes"]
                                if node.get("drawing_search", {}).get("status")
                                not in {None, "LABEL ONLY"}
                            ]
                            matched = sum(
                                bool(search["matches"]) for search in searches
                            )
                            self.status.set(
                                f"Outline cross-reference: {matched}/{len(searches)} part labels have BOM matches; {len(searches) - matched} have no match. Review the source evidence and alternatives."
                            )
                        else:
                            self._queue_organize()
                    elif event[1] == "auto":
                        result = event[2]
                        key = comparison_request_key(
                            self.project, self.panel_path.get()
                        )
                        if (
                            (self.auto_compare.get() or self._job_manual)
                            and key
                            == result["automatic_comparison"]["request_key"]
                            and Path(self.bom_path.get().strip())
                            == Path(result["bom"]["path"])
                        ):
                            organization = self.project.get(
                                "outline_organization"
                            )
                            self.project = result
                            self.project.pop("outline_organization", None)
                            if organization:
                                self.project["outline_organization"] = (
                                    organization
                                )
                            self._populate()
                        else:
                            self._queue_auto_compare()
                    else:
                        inputs, manifest = event[2]
                        self.project = manifest
                        self._populate()
                        if Path(self.bom_path.get().strip()) != Path(
                            manifest["bom"]["path"]
                        ) or Path(self.panel_path.get().strip()) != Path(
                            manifest["panel"]["path"]
                        ):
                            self.status.set(
                                "Inputs changed while preparing PDFs. Review the selected BOM and DXF, then retry."
                            )
                        else:
                            self.on_compare(
                                manifest["panel"]["path"], inputs, manifest
                            )
                    self._buttons()
                    self._job_key = None
                    self._job_manual = False
        except queue.Empty:
            pass
        if outline_updated and self.running:
            status = self.status.get()
            self._populate()
            self.status.set(status)
        if partial_updates and self.running:
            self._refresh_live_checks(partial_updates)
            if self.on_partial:
                self.on_partial(partial_updates)
        if not self.running and self._diagram_pending:
            self._diagram_pending = False
            if not self.cancel.is_set():
                self._trace_selected_drawing()
        if self.running and self._poll_after is None:
            self._poll_after = self.after(100, self._poll)

    def _buttons(self):
        for button in (
            self.search_button,
            self.refresh_folders_button,
            self.online_button,
            self.attach_online_button,
            self.load_button,
            self.catalogue_button,
            self.organize_button,
            self.bom_match_button,
            self.tag_map_button,
            *self.review_buttons[1:],
        ):
            button.configure(state="disabled" if self.running else "normal")
        self.group_button.configure(
            state="normal"
            if not self.running
            and self.project
            and self.project.get("outline_organization")
            else "disabled"
        )
        self.cancel_button.configure(
            state="normal" if self.running else "disabled"
        )
        ready = self.project and inventory_summary(self.project)
        self.compare_button.configure(
            state="normal"
            if not self.running
            and ready
            and ready["ready"]
            and Path(self.bom_path.get().strip())
            == Path(self.project["bom"]["path"])
            else "disabled"
        )

    def _populate(self):
        self._pdf_choice_cache.clear()
        if self.project:
            self.project["pdf_discovery_only"] = self.pdf_discovery_only
        if self.project:
            apply_part_exclusions(self.project)
        selected = self.tree.selection()
        expanded = set()

        def remember(parent=""):
            for row in self.tree.get_children(parent):
                if self.tree.item(row, "open"):
                    expanded.add(row)
                remember(row)

        if not getattr(self, "_loading_inventory", False):
            remember()
        if self.project and self.project.get("automatic_comparison"):
            if (
                comparison_request_key(self.project, self.panel_path.get())
                != self.project["automatic_comparison"]["request_key"]
            ):
                self.project.pop("automatic_comparison", None)
                for item in self.project["items"]:
                    item.pop("measurement_comparison", None)
                    item.pop("candidate_comparisons", None)
        for row in self.tree.get_children():
            self.tree.delete(row)
        self.locations.clear()
        self.deferred_pdfs.clear()
        self.group_locations.clear()
        self.row_nodes.clear()
        self.part_references.clear()
        self._groups = (
            outline_groups(self.project)
            if self.project and self.project.get("outline_organization")
            else []
        )
        linked = {
            p["index"]
            for g in self._groups
            if g["tag"]
            for d in g["devices"]
            for p in d["parts"]
            if p["index"] is not None
        }
        self._item_issue_flags = (
            {
                item["id"]: item_issues(item, linked=i in linked)
                for i, item in enumerate(self.project["items"])
            }
            if self.project
            else {}
        )
        for group in self._groups:
            for device in group["devices"]:
                for part in device["parts"]:
                    if part["index"] is not None and discovery_review(
                        reference_item(self.project, part)
                    ):
                        self._item_issue_flags[
                            self.project["items"][part["index"]]["id"]
                        ].add("Needs review")
        timestamps = [
            r.get("indexed_at")
            for r in (self.project or {}).get("search_coverage", [])
        ]
        timestamps = [
            value
            for value in timestamps
            if type(value) in (int, float)
            and math.isfinite(value)
            and value > 0
        ]
        try:
            self.index_status.set(
                "Last refresh: "
                + datetime.fromtimestamp(min(timestamps)).strftime(
                    "%Y-%m-%d %H:%M"
                )
                if timestamps
                else "Last refresh: unknown"
            )
        except (OSError, ValueError, OverflowError):
            self.index_status.set("Last refresh: unknown")
        self.online_rows = {}
        self.evidence.clear()
        self._details("")
        switches = outline_switches(self.project) if self.project else []
        self.switch_menu.configure(
            values=[f"{s['np_tag']}: {s['label']}" for s in switches]
        )
        if self._switch_filter and (
            not self.project
            or self._switch_filter["bom_sha256"]
            != self.project["bom"]["sha256"]
            or self._switch_filter["outline_sha256"]
            != self.project.get("outline_organization", {})
            .get("tree", {})
            .get("outline", {})
            .get("sha256")
        ):
            self._switch_filter = None
            self.switch_choice.set("")
            self.switch_tag.set("")
            self.switch_summary.set(
                "Sources changed. Choose the outline switch again."
            )
        self.confirm_switch_button.configure(
            state="normal" if switches and not self.running else "disabled"
        )
        if self.project:
            if self._switch_filter:
                self._insert_switch_chain()
            elif self.project.get("outline_organization"):
                self._insert_outline_groups()
            else:
                self.outline_group_menu.configure(values=[])
                for index, item in enumerate(self.project["items"]):
                    if self._matches_item(item):
                        self._insert_part("", index, f"part:{item['id']}")
            count = inventory_summary(self.project)
            self.status.set(
                f"{count['ready']}/{count['required']} included parts have reviewed PDFs · {count['missing']} missing PDFs · {count['review']} to check."
            )
            self.status.set(
                self.status.get()
                + f" Searched {len(self.project.get('search_coverage', self.project.get('search_folders', [])))} folders · {self.project['indexed_pdfs']:,} PDFs."
            )
            if self.pdf_discovery_only:
                found = sum(
                    bool(
                        visible_pdf_choices(
                            item["candidates"],
                            part_drawings_only=True,
                            bom=item["bom"],
                            all_matches=True,
                            batch_cache=self._pdf_choice_cache,
                        )
                    )
                    for item in self.project["items"]
                )
                self.status.set(
                    f"{found}/{len(self.project['items'])} BOM parts have drawing or part reference candidates. Verify measurements in the Verification tab."
                )
                catalogue = self.project.get("drawing_catalogue", {})
                self.status.set(
                    self.status.get()
                    + f" {catalogue.get('linked_parts', 0)} parts linked by engineering; {catalogue.get('unavailable_links', 0)} catalogue links unavailable. Drawing catalogue can export a request list."
                )
            auto = (
                None
                if self.pdf_discovery_only
                else self.project.get("automatic_comparison")
            )
            if auto:
                self.status.set(
                    self.status.get()
                    + f" {auto['compared']} parts compared to DXF."
                    + (
                        f" {auto['reused_pdfs']} saved PDF checks reused."
                        if auto.get("reused_pdfs")
                        else ""
                    )
                )
            if self.project.get("outline_organization"):
                groups = self._groups
                unassigned = {
                    p["index"]
                    for d in groups[-1]["devices"]
                    for p in d["parts"]
                    if p["index"] is not None
                    and self.project["items"][p["index"]]["required"]
                    and not self._excluded(
                        self.project["items"][p["index"]]["bom"]
                    )
                }
                self.status.set(
                    self.status.get()
                    + f" {len(unassigned)} parts need an outline link."
                )
            elif self.outline_path.get().strip():
                self.status.set(
                    self.status.get()
                    + " Outline groups are being prepared or need review."
                )
            else:
                self.status.set(
                    self.status.get() + " Choose an outline PDF to group parts."
                )
            if self.outline_error:
                self.status.set(
                    self.status.get() + " Outline: " + self.outline_error
                )
            if self.project["search_errors"]:
                self.status.set(
                    self.status.get()
                    + f" {len(self.project['search_errors'])} search issues — see Details / settings."
                )
            if self.project.get("source_issues"):
                self.status.set(
                    self.status.get()
                    + f" {len(self.project['source_issues'])} source issues — check Search issues before choosing a PDF."
                )
            if any(
                report.get("status") == "cached"
                for report in self.project.get("search_coverage", [])
            ):
                self.status.set(
                    self.status.get()
                    + " Using saved folder index; Refresh folders for new or moved PDFs."
                )
            lookup = self.project.get("part_pdf_index", {})
            if lookup.get("hits"):
                self.status.set(
                    self.status.get()
                    + f" Saved part lookup reused {lookup['hits']}/{lookup['lookups']} lookups."
                )
            if self.project.get("lookup_in_progress"):
                self.status.set(
                    self.status.get()
                    + " PDF lookup is incomplete; visible native matches remain available."
                )
            elif self.project.get("lookup_coverage", {}).get(
                "other_scans_require_deep_scan"
            ):
                self.status.set(
                    self.status.get()
                    + " Model checks use candidate PDF title fields on the first two pages. Unresolved parts remain available for review."
                )
        for row in expanded:
            if self.tree.exists(row):
                self.tree.item(row, open=True)
                self.deferred_pdfs.load(row)
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
            self._selected(None)
        self._buttons()
        self.summary_button.configure(
            state="normal" if self.project else "disabled"
        )
        self._refresh_comparison_summary()
        self._queue_auto_compare()

        if self.on_change:
            self.on_change()

    def _matches_item(self, item, context=""):
        if self._excluded(item["bom"]):
            return False
        if (
            self.issue_filter.get() != "All"
            and self.issue_filter.get()
            not in self._item_issue_flags.get(item["id"], set())
        ):
            return False
        if (
            self.part_type.get() != "All"
            and item["classification"]["category"] != self.part_type.get()
        ):
            return False
        text = context + " " + " ".join(str(v) for v in item["bom"].values())
        text += " " + " ".join(c["path"] for c in item["candidates"])
        return self.search.get().strip().casefold() in text.casefold()

    def _current_switch(self):
        np_tag = self.switch_choice.get().split(":", 1)[0].strip()
        return next(
            (
                s
                for s in outline_switches(self.project or {})
                if s["np_tag"] == np_tag
            ),
            None,
        )

    def _check_switch_sources(self):
        if not self.project or not self.project.get("outline_organization"):
            raise ValueError("Choose the outline PDF and Organize parts first")
        outline = self.project["outline_organization"]["tree"]["outline"]
        if (
            Path(self.outline_path.get().strip()) != Path(outline["path"])
            or str(outline["page"]) != self.outline_page.get().strip()
            or Path(self.bom_path.get().strip())
            != Path(self.project["bom"]["path"])
        ):
            raise ValueError(
                "Inputs changed. Find PDFs / Organize parts again before linking switches."
            )
        validate_switch_sources(self.project)

    def _choose_switch(self, np_tag=None):
        try:
            self._check_switch_sources()
        except (ValueError, OSError) as error:
            self.switch_summary.set(str(error))
            return
        if np_tag:
            self.switch_choice.set(
                next(
                    (
                        v
                        for v in self.switch_menu["values"]
                        if v.startswith(np_tag + ":")
                    ),
                    "",
                )
            )
        switch = self._current_switch()
        if not switch:
            return
        all_tags = {
            tag
            for i in self.project["items"]
            if is_control_switch(i["bom"])
            for tag in location_tags(i["bom"].get("location", ""))
        }
        self.switch_tag_menu.configure(
            values=switch["possible_tags"]
            + sorted(all_tags - set(switch["possible_tags"]))
        )
        self.switch_tag.set(switch["device_tag"] or "")
        self._switch_filter = {
            "np_tag": switch["np_tag"],
            "device_tag": switch["device_tag"],
            "bom_sha256": self.project["bom"]["sha256"],
            "outline_sha256": self.project["outline_organization"]["tree"][
                "outline"
            ]["sha256"],
        }
        self.search.set("")
        self.part_type.set("All")
        self._populate()
        self._show_switch_label(switch)
        if switch["device_tag"]:
            self._lookup_switch()

    def _lookup_switch(self):
        try:
            self._check_switch_sources()
            switch = self._current_switch()
            if not switch:
                raise ValueError("Choose an outline switch first")
            link = resolve_switch_link(
                self.project, switch["np_tag"], self.switch_tag.get()
            )
            self.switch_tag.set(link["device_tag"])
            self._switch_filter = {
                "np_tag": switch["np_tag"],
                "device_tag": link["device_tag"],
                "bom_sha256": self.project["bom"]["sha256"],
                "outline_sha256": self.project["outline_organization"]["tree"][
                    "outline"
                ]["sha256"],
            }
            self.search.set("")
            self.part_type.set("All")
            self._populate()
            self._show_switch_label(switch)
        except (ValueError, OSError) as error:
            self.switch_summary.set(str(error))

    def _insert_switch_chain(self):
        choice = self._switch_filter
        if choice["device_tag"]:
            link = resolve_switch_link(
                self.project, choice["np_tag"], choice["device_tag"]
            )
        else:
            switch = self._current_switch()
            possibilities = [
                resolve_switch_link(self.project, choice["np_tag"], tag)
                for tag in switch["possible_tags"]
            ]
            rows = {
                r["index"]: r
                for result in possibilities
                for r in result["rows"]
            }
            link = {
                "outline": switch,
                "device_tag": " / ".join(switch["possible_tags"])
                or "Choose tag",
                "outline_status": "CHOOSE TAG / REVIEW",
                "location_status": "Possible BOM Locations",
                "rows": list(rows.values()),
                "switch_indexes": sorted(
                    {
                        i
                        for result in possibilities
                        for i in result["switch_indexes"]
                    }
                ),
                "model_conflict": any(
                    result["model_conflict"] for result in possibilities
                ),
            }
        if (
            self.issue_filter.get() != "All"
            and link["rows"]
            and not any(
                self._matches_item(
                    self.project["items"][row["index"]],
                    link["outline"]["label"],
                )
                for row in link["rows"]
            )
        ):
            return
        switch = link["outline"]
        root = self.tree.insert(
            "",
            "end",
            iid="switch:outline",
            text=f"{switch['np_tag']}: {switch['label']}",
            open=False,
        )
        self.row_nodes[root] = switch["np_tag"]
        device = self.tree.insert(
            "" if is_cs_tag(link["device_tag"]) else root,
            "end",
            iid="switch:device",
            text=link["device_tag"],
            values=(link["outline_status"], link["location_status"]),
            open=False,
        )
        self.row_nodes[device] = switch["np_tag"]
        for row in link["rows"]:
            index = row["index"]
            if self._matches_item(
                self.project["items"][index], switch["label"]
            ):
                self._insert_part(
                    device,
                    index,
                    f"switch:part:{self.project['items'][index]['id']}",
                    node_tag=switch["np_tag"],
                )
        if not link["rows"]:
            self.tree.insert(
                device, "end", text="No matching BOM Location — check the tag"
            )
        self.tree.set(
            root,
            "comparison",
            checked_count(
                comparison_summary(self.project, self._summary_indexes(root))
            ),
        )
        numbers = ", ".join(
            dict.fromkeys(r["bom"]["part_number"] for r in link["rows"])
        )
        pdf_count = sum(len(r["pdfs"]) for r in link["rows"])
        self.switch_summary.set(
            f"{switch['np_tag']} → {link['device_tag']} → BOM Location → {numbers or 'no part'} → {pdf_count} PDF choices. "
            + link["outline_status"]
            + ". "
            + (
                "Multiple switch parts: review. "
                if len(link["switch_indexes"]) > 1
                else ""
            )
            + (
                "Material-list / BOM model difference: review."
                if link["model_conflict"]
                else ""
            )
        )

    def _show_switch_label(self, switch):
        tree = self.project["outline_organization"]["tree"]
        node = next(n for n in tree["nodes"] if n["tag"] == switch["np_tag"])
        evidence = resolve_drawing_evidence(tree, node)
        device = next(
            (
                n
                for n in tree["nodes"]
                if n.get("display_tag") == self.switch_tag.get()
            ),
            None,
        )
        if device:
            evidence["Material list"] = resolve_drawing_evidence(
                tree, device, assembly=True
            )["Material list"]
        self.evidence.show_evidence(evidence)

    def _show_switches(self):
        try:
            self._check_switch_sources()
            tree = self.project["outline_organization"]["tree"]
            self.evidence.show_switches(
                tree["outline"],
                outline_switches(self.project),
                self._choose_switch,
            )
        except (ValueError, OSError) as error:
            self.switch_summary.set(str(error))

    def _confirm_switch(self):
        if self.running:
            # A running job replaces the project when it finishes, which
            # would silently discard this link change.
            self.switch_summary.set("Wait for the current task to finish.")
            return
        try:
            self._check_switch_sources()
            switch = self._current_switch()
            if not switch:
                raise ValueError("Choose an outline switch and its device tag")
            # Validate the proposed chain before opening the review-note dialog.
            resolve_switch_link(
                self.project, switch["np_tag"], self.switch_tag.get()
            )
            note = simpledialog.askstring(
                "Confirm switch link",
                "What drawing evidence identifies this switch's device tag?",
                parent=self,
            )
            if note is None:
                return
            confirm_switch_link(
                self.project, switch["np_tag"], self.switch_tag.get(), note
            )
            self._lookup_switch()
        except (ValueError, OSError) as error:
            self.switch_summary.set(str(error))

    def _clear_switch(self):
        self._switch_filter = None
        self.switch_choice.set("")
        self.switch_tag.set("")
        self.switch_summary.set(
            "Choose an outline switch to find its BOM part and PDF."
        )
        self._populate()

    def _clear_switch_link(self):
        if self.running:
            # A running job replaces the project when it finishes, which
            # would silently discard this link change.
            self.switch_summary.set("Wait for the current task to finish.")
            return
        switch = self._current_switch()
        if switch:
            clear_switch_link(self.project, switch["np_tag"])
            self._choose_switch(switch["np_tag"])

    def _insert_part(
        self, parent_id, index, row_id, *, node_tag=None, review_status=None
    ):
        item = self.project["items"][index]
        bom = item["bom"]
        confirmed = item.get("confirmed_pdf") or {}
        source, source_status = available_source(item)
        action, reason = next_action(item)
        if self.pdf_discovery_only:
            action = discovery_status(item)
            reason = discovery_reason(item)
        from comparison.online_pdf import missing_local_pdf

        reference = item.get("online_reference")
        if reference and not missing_local_pdf(item):
            reference = None
        if reference:
            if not self.pdf_discovery_only:
                action = {
                    "pdf": "Online PDF placeholder",
                    "product_page": "Online product page placeholder",
                    "search": "Web search placeholder — PDF missing",
                }[reference["kind"]]
            reason = "Web reference only; review exact model and revision. Add a local PDF before measurement comparison."
        parent = self.tree.insert(
            parent_id,
            "end",
            iid=row_id,
            text=f"Item {bom['item']} (qty {bom['quantity']}): {bom['description']}"
            + (
                f" [{Path(bom['bom_source']['path']).name}]"
                if bom.get("bom_source")
                else ""
            ),
            values=(
                action,
                (
                    discovery_review(item)
                    if review_status is None
                    else review_status
                )
                if self.pdf_discovery_only
                else simple_status(
                    item.get("measurement_comparison", {}).get(
                        "status", "WAITING" if source else source_status
                    )
                ),
                bom["part_number"],
                item["classification"]["category"],
                bom["location"],
                bom["manufacturer_info"],
                (source or {}).get("path", ""),
                reason,
            ),
            open=False,
        )
        self.locations[parent] = (index, None)
        self.row_nodes[parent] = node_tag
        if reference:
            row = self.tree.insert(
                parent,
                "end",
                iid=f"{parent}:online",
                text={
                    "pdf": "Open web PDF — review required",
                    "product_page": "Open product page — review required",
                    "search": "Search web for this part — PDF missing",
                }[reference["kind"]],
                values=(
                    action,
                    discovery_review(item) if self.pdf_discovery_only else "",
                    bom["part_number"],
                    "",
                    bom["location"],
                    bom["manufacturer_info"],
                    reference["url"],
                    reason,
                ),
            )
            self.online_rows[row] = reference
            self.locations[row] = (index, None)
            self.row_nodes[row] = node_tag
        choices = visible_pdf_choices(
            item["candidates"],
            show_more=self.show_more_pdfs.get(),
            pinned=[
                confirmed.get("path"),
                (item.get("auto_pdf") or {}).get("path"),
                *[
                    c["source_pdf"]["path"]
                    for c in item.get("candidate_comparisons", [])
                    if c.get("status") == "PASS"
                    and c.get("source_pdf")
                    and item.get("pdf_shortlist") is None
                ],
            ],
            query=self.search.get(),
            shortlist=item.get("pdf_shortlist"),
            part_drawings_only=self.pdf_discovery_only,
            bom=item["bom"],
            all_matches=self.pdf_discovery_only,
            batch_cache=self._pdf_choice_cache
            if self.pdf_discovery_only
            else None,
        )
        checks = {
            source_key(
                (c.get("source_pdf") or {}).get("path") or c.get("path")
            ): c
            for c in item.get("candidate_comparisons", [])
        }
        choice_parent = parent
        name_counts = Counter(
            ntpath.basename(c["path"]).casefold() for c in item["candidates"]
        )
        from comparison.pdf_shortlist import shortlist_input_key

        shortlist_key = (
            shortlist_input_key(item["candidates"])
            if item.get("pdf_shortlist")
            else None
        )
        if (
            not (item.get("confirmed_pdf") or item.get("auto_pdf"))
            and action == "Choose drawing"
            and choices
        ):
            choice_parent = self.tree.insert(
                parent,
                "end",
                iid=f"{parent}:choices",
                text=f"Choose drawing ({len(choices)} PDF choices)",
                values=("Choose drawing",),
                open=False,
            )
            self.row_nodes[choice_parent] = node_tag
        alternatives = []
        if (
            self.pdf_discovery_only
            and not self.show_more_pdfs.get()
            and not self.search.get().strip()
        ):
            limit = preferred_pdf_count(item["bom"])
            alternatives, choices = choices[limit:], choices[:limit]
        for candidate_index, pdf in choices:
            self._insert_pdf(
                choice_parent,
                index,
                candidate_index,
                checks.get(source_key(pdf["path"])),
                node_tag=node_tag,
                part_parent=parent,
                name_counts=name_counts,
                shortlist_key=shortlist_key,
            )
        if alternatives:

            def more(group):
                for candidate_index, _ in alternatives:
                    self._insert_pdf(
                        group,
                        index,
                        candidate_index,
                        checks.get(
                            source_key(
                                item["candidates"][candidate_index]["path"]
                            )
                        ),
                        node_tag=node_tag,
                        part_parent=parent,
                        name_counts=name_counts,
                        shortlist_key=shortlist_key,
                    )

            group = self.deferred_pdfs.add(
                choice_parent,
                f"{len(alternatives)} more matching PDFs — expand to view",
                more,
                iid=f"{parent}:more-pdfs",
            )
            self.row_nodes[group] = node_tag
        hidden = len(item["candidates"]) - len(choices) - len(alternatives)
        if hidden:
            self.tree.insert(
                parent,
                "end",
                text=f"{hidden} other PDFs filtered out"
                if self.pdf_discovery_only
                else f"{hidden} other PDFs — Show more PDFs to view",
            )

    def _insert_pdf(
        self,
        parent,
        index,
        candidate_index,
        checked=None,
        *,
        node_tag=None,
        part_parent=None,
        name_counts=None,
        shortlist_key=None,
    ):
        item = self.project["items"][index]
        pdf = item["candidates"][candidate_index]
        if self.pdf_discovery_only:
            checked = None
        from comparison.pdf_shortlist import shortlist_reason

        reason = shortlist_reason(item, pdf["path"], input_key=shortlist_key)
        if self.pdf_discovery_only:
            reason = pdf_choice_label(pdf) + ". " + reason
        confirmed = item.get("confirmed_pdf") or {}
        child = self.tree.insert(
            parent,
            "end",
            iid=f"{part_parent or parent}:pdf:{candidate_index}",
            text=pdf_display_name(
                pdf, item["candidates"], name_counts=name_counts
            ),
            values=(
                discovery_status(item, candidate=pdf)
                if self.pdf_discovery_only
                else simple_status(checked["status"])
                if checked
                else "Reviewed"
                if confirmed.get("path") == pdf["path"]
                else pdf_choice_label(pdf),
                discovery_review(item, candidate=pdf)
                if self.pdf_discovery_only
                else ", ".join(checked.get("matched_details", []))
                if checked
                else "",
                "",
                "",
                "",
                pdf["reason"],
                pdf["path"],
                (next_action(item, checked)[1] + " " if checked else "")
                + reason,
            ),
        )
        self.locations[child] = (index, candidate_index)
        self.row_nodes[child] = node_tag

    def _refresh_live_checks(self, indexes):
        if self.issue_filter.get() != "All":
            self._populate()
            return
        linked = {
            p["index"]
            for g in self._groups
            if g["tag"]
            for d in g["devices"]
            for p in d["parts"]
        }
        from comparison.pdf_shortlist import shortlist_input_key

        name_counts = {
            i: Counter(
                ntpath.basename(c["path"]).casefold()
                for c in self.project["items"][i]["candidates"]
            )
            for i in indexes
        }
        shortlist_keys = {
            i: shortlist_input_key(self.project["items"][i]["candidates"])
            if self.project["items"][i].get("pdf_shortlist")
            else None
            for i in indexes
        }
        for index in indexes:
            item = self.project["items"][index]
            self._item_issue_flags[item["id"]] = item_issues(
                item, linked=index in linked
            )
        for group in self._groups:
            for device in group["devices"]:
                for part in device["parts"]:
                    if part["index"] in indexes and discovery_review(
                        reference_item(self.project, part)
                    ):
                        self._item_issue_flags[
                            self.project["items"][part["index"]]["id"]
                        ].add("Needs review")
        checks = {
            i: {
                source_key(
                    (c.get("source_pdf") or {}).get("path") or c.get("path")
                ): c
                for c in self.project["items"][i].get(
                    "candidate_comparisons", []
                )
            }
            for i in indexes
        }
        for row, (index, pdf_index) in list(self.locations.items()):
            if index not in indexes:
                continue
            item = self.project["items"][index]
            if pdf_index is None:
                from comparison.pdf_shortlist import current_shortlist

                profile = current_shortlist(
                    item["candidates"], item.get("pdf_shortlist")
                )
                if profile is not None:
                    visible = visible_pdf_choices(
                        item["candidates"],
                        show_more=self.show_more_pdfs.get(),
                        pinned=[
                            (item.get("confirmed_pdf") or {}).get("path"),
                            (item.get("auto_pdf") or {}).get("path"),
                        ],
                        query=self.search.get(),
                        shortlist=profile,
                        part_drawings_only=self.pdf_discovery_only,
                        bom=item["bom"],
                    )
                    allowed = {pi for pi, _ in visible}
                    if self.tree.exists(f"{row}:choices"):
                        self.tree.item(
                            f"{row}:choices",
                            text=f"Choose drawing ({len(visible)} PDF choices)",
                        )
                    for child, location in list(self.locations.items()):
                        if (
                            location[0] == index
                            and location[1] is not None
                            and self.tree.parent(child)
                            in {row, f"{row}:choices"}
                            and location[1] not in allowed
                        ):
                            self.tree.delete(child)
                            self.locations.pop(child)
                            self.row_nodes.pop(child, None)
                    for pi, pdf in visible:
                        if not self.tree.exists(f"{row}:pdf:{pi}"):
                            self._insert_pdf(
                                f"{row}:choices"
                                if self.tree.exists(f"{row}:choices")
                                else row,
                                index,
                                pi,
                                checks[index].get(source_key(pdf["path"])),
                                part_parent=row,
                                node_tag=self.row_nodes.get(row),
                                name_counts=name_counts[index],
                                shortlist_key=shortlist_keys[index],
                            )
                action, reason = (
                    (discovery_status(item), discovery_reason(item))
                    if self.pdf_discovery_only
                    else next_action(item)
                )
                self.tree.set(row, "status", action)
                self.tree.set(row, "reason", reason)
                self.tree.set(
                    row,
                    "comparison",
                    (
                        "Needs review"
                        if any(
                            discovery_review(
                                reference_item(self.project, reference)
                            )
                            for reference in self.part_references.get(
                                row, [{"index": index}]
                            )
                        )
                        else ""
                    )
                    if self.pdf_discovery_only
                    else simple_status(
                        item["measurement_comparison"]["status"]
                    ),
                )
                for pi, pdf in enumerate(item["candidates"]):
                    check = checks[index].get(source_key(pdf["path"]))
                    if (
                        check
                        and check["status"] == "PASS"
                        and (profile is None or pi in allowed)
                        and not self.tree.exists(f"{row}:pdf:{pi}")
                    ):
                        self._insert_pdf(
                            f"{row}:choices"
                            if self.tree.exists(f"{row}:choices")
                            else row,
                            index,
                            pi,
                            check,
                            node_tag=self.row_nodes.get(row),
                            part_parent=row,
                            name_counts=name_counts[index],
                            shortlist_key=shortlist_keys[index],
                        )
                children = self.tree.get_children(row)
                if self.tree.exists(f"{row}:choices"):
                    children += self.tree.get_children(f"{row}:choices")
                hidden = len(item["candidates"]) - sum(
                    c in self.locations for c in children
                )
                for child in children:
                    if (
                        child not in self.locations
                        and child != f"{row}:choices"
                    ):
                        if hidden:
                            self.tree.item(
                                child,
                                text=f"{hidden} other PDFs — Show more PDFs to view",
                            )
                        else:
                            self.tree.delete(child)
            else:
                check = checks[index].get(
                    source_key(item["candidates"][pdf_index]["path"])
                )
                if self.pdf_discovery_only:
                    pdf = item["candidates"][pdf_index]
                    self.tree.set(
                        row, "status", discovery_status(item, candidate=pdf)
                    )
                    self.tree.set(
                        row, "comparison", discovery_review(item, candidate=pdf)
                    )
                elif check:
                    self.tree.set(row, "status", simple_status(check["status"]))
                    from comparison.pdf_shortlist import shortlist_reason

                    self.tree.set(
                        row,
                        "reason",
                        next_action(item, check)[1]
                        + " "
                        + shortlist_reason(
                            item,
                            item["candidates"][pdf_index]["path"],
                            input_key=shortlist_keys[index],
                        ),
                    )
                    self.tree.set(
                        row,
                        "comparison",
                        ", ".join(check.get("matched_details", [])),
                    )
        for row, group in self.group_locations.items():
            if set(group.get("indexes", ())) & indexes:
                if self.pdf_discovery_only:
                    references = (
                        group["device"]["parts"]
                        if group["kind"] == "device"
                        else [
                            part
                            for device in group["group"]["devices"]
                            for part in device["parts"]
                        ]
                    )
                    review_items = [
                        reference_item(self.project, part)
                        for part in references
                    ]
                    self.tree.set(
                        row,
                        "status",
                        "PDF available"
                        if any(
                            discovery_status(item) == "PDF available"
                            for item in review_items
                        )
                        else "No PDF found",
                    )
                    self.tree.set(
                        row,
                        "comparison",
                        "Needs review"
                        if any(discovery_review(item) for item in review_items)
                        else "",
                    )
                    continue
                included = [
                    self.project["items"][i]
                    for i in group["indexes"]
                    if self.project["items"][i]["required"]
                    and not self._excluded(self.project["items"][i]["bom"])
                ]
                checked = sum(
                    any(
                        (c.get("source_pdf") or {}).get("path") or c.get("path")
                        for c in i.get("candidate_comparisons", [])
                    )
                    for i in included
                )
                self.tree.set(
                    row,
                    "comparison",
                    f"{checked}/{len(included)} parts checked",
                )
        selection = self.tree.selection()
        location = self.locations.get(selection[0]) if selection else None
        if location and location[0] in indexes:
            item = self.project["items"][location[0]]
            check = (
                item.get("measurement_comparison")
                if location[1] is None
                else checks[location[0]].get(
                    source_key(item["candidates"][location[1]]["path"])
                )
            )
            if check:
                self._details(comparison_evidence_text(check))
                self.evidence.show_measurements(check)
        self._refresh_comparison_summary()

    def _insert_outline_groups(self):
        groups = self._groups
        tree_data = self.project["outline_organization"]["tree"]

        def reference_status(part):
            return discovery_status(reference_item(self.project, part))

        def reference_review(part):
            return discovery_review(reference_item(self.project, part))

        self.outline_group_menu.configure(
            values=[
                f"{n['tag']}: {n['nameplate']['text']}"
                for n in tree_data["nodes"]
                if n["kind"] == "nameplate" and component_pdf_required(n)
            ]
        )
        query = self.search.get().strip().casefold()
        for group in groups:
            if self._excluded({"description": group["label"]}):
                continue
            context = f"{group['tag'] or ''} {group['label']}"
            shown = []
            for device in group["devices"]:
                if (
                    DEVICE_CALLOUT_PATTERN.fullmatch(query.upper())
                    and query.upper() != str(group["tag"]).upper()
                    and query.upper() not in device_tags(device["label"])
                ):
                    continue
                parts = []
                for part in device["parts"]:
                    index = part["index"]
                    if index is not None:
                        if self._matches_item(
                            self.project["items"][index],
                            context + " " + device["label"],
                        ):
                            parts.append(part)
                    else:
                        material = part["material"]
                        if self._excluded(material):
                            continue
                        node = next(
                            n
                            for n in tree_data["nodes"]
                            if n["tag"] == part["node_tag"]
                        )
                        if (
                            (
                                self.part_type.get() == "All"
                                or node["classification"]["category"]
                                == self.part_type.get()
                            )
                            and self.issue_filter.get()
                            in {"All", "Unlinked items", "Needs review"}
                            and query
                            in (
                                context
                                + " "
                                + device["label"]
                                + " "
                                + str(material)
                            ).casefold()
                        ):
                            parts.append(part)
                if parts:
                    shown.append((device, unique_part_rows(parts)))
            if (
                group.get("tag_detail_source")
                or group.get("legend_order") is not None
            ):
                direct = [
                    (device, parts)
                    for device, parts in shown
                    if device["label"] == group["tag"]
                ]
                if direct:
                    shown = [
                        (device, parts)
                        for device, parts in shown
                        if device["label"] != group["tag"]
                    ]
                    shown.append(
                        (
                            direct[0][0],
                            unique_part_rows(
                                [
                                    reference
                                    for _, parts in direct
                                    for part in parts
                                    for reference in part["evidence_references"]
                                ]
                            ),
                        )
                    )
            has_bom = any(
                p["index"] is not None
                for d in group["devices"]
                for p in d["parts"]
            )
            if not shown and not (
                group["tag"]
                and self.part_type.get() == "All"
                and (not query or query in context.casefold())
                and (
                    self.issue_filter.get() == "All"
                    or (
                        group.get("component_pdf_required", True)
                        and not has_bom
                        and self.issue_filter.get()
                        in {"Unlinked items", "Needs review"}
                    )
                )
            ):
                continue
            indexes = {
                p["index"]
                for _, parts in shown
                for p in parts
                if p["index"] is not None
            }
            found = sum(
                bool(
                    visible_pdf_choices(
                        self.project["items"][i]["candidates"],
                        pinned=[
                            (
                                self.project["items"][i].get("confirmed_pdf")
                                or {}
                            ).get("path"),
                            (
                                self.project["items"][i].get("auto_pdf") or {}
                            ).get("path"),
                        ],
                        shortlist=self.project["items"][i].get("pdf_shortlist"),
                        part_drawings_only=self.pdf_discovery_only,
                        bom=self.project["items"][i]["bom"],
                        all_matches=self.pdf_discovery_only,
                        batch_cache=self._pdf_choice_cache
                        if self.pdf_discovery_only
                        else None,
                    )
                )
                for i in indexes
            )
            summary = comparison_summary(self.project, indexes)
            statuses = (
                [reference_status(part) for _, parts in shown for part in parts]
                if self.pdf_discovery_only
                else []
            )
            review = (
                "Needs review"
                if self.pdf_discovery_only
                and any(
                    reference_review(part)
                    for _, parts in shown
                    for part in parts
                )
                else ""
            )
            group_id = "outline:" + str(group["tag"] or "unassigned")
            root = self.tree.insert(
                "",
                "end",
                iid=group_id,
                text=f"{group['tag']}: {group['label']}"
                + (f" — {group['detail']}" if group.get("detail") else "")
                if group["tag"]
                else group["label"],
                values=(
                    LABEL_ONLY_STATUS
                    if not group.get("component_pdf_required", True)
                    else (
                        "PDF available"
                        if any(status == "PDF available" for status in statuses)
                        else "No PDF found"
                    )
                    if self.pdf_discovery_only
                    else f"{found}/{len(indexes)} PDFs found"
                    if indexes
                    else unlinked_status(self.project, group["label"])[0],
                    review
                    if self.pdf_discovery_only
                    else checked_count(summary),
                    "",
                    "",
                    group["tag"] or "UNASSIGNED",
                    "",
                    "",
                ),
                open=False,
            )
            self.group_locations[root] = {
                "kind": "equipment",
                "group": group,
                "indexes": indexes,
            }
            self.row_nodes[root] = group["node_tag"]
            if not indexes:
                self.tree.set(
                    root,
                    "reason",
                    LABEL_ONLY_NOTE
                    if not group.get("component_pdf_required", True)
                    else unlinked_status(self.project, group["label"])[1],
                )
            elif self.pdf_discovery_only:
                available = sum(
                    discovery_status(self.project["items"][i])
                    == "PDF available"
                    for i in indexes
                )
                self.tree.set(
                    root,
                    "reason",
                    f"{available}/{len(indexes)} parts have a PDF. Measurements and placement need separate verification.",
                )
            for ordinal, (device, parts) in enumerate(shown):
                device_indexes = {
                    p["index"] for p in parts if p["index"] is not None
                }
                device_id = f"{group_id}:device:{device['node_tag'] or self.project['items'][parts[0]['index']]['id']}"
                names = []
                for part in parts:
                    row = (
                        self.project["items"][part["index"]]["bom"]
                        if part["index"] is not None
                        else part["material"]
                    )
                    name = row.get("description", "").split(",", 1)[0].strip()
                    if name and name not in names:
                        names.append(name)
                device_label = device["label"] + (
                    " — " + " / ".join(names) if names else ""
                )
                flatten = bool(
                    (
                        group.get("tag_detail_source")
                        or group.get("legend_order") is not None
                    )
                    and device["label"] == group["tag"]
                )
                child = (
                    root
                    if flatten
                    else self.tree.insert(
                        "" if is_cs_tag(device["label"]) else root,
                        "end",
                        iid=device_id,
                        text=f"{device_label} ({len(parts)} part references)"
                        + (
                            " — choose device tag"
                            if device["association"].get("suggested")
                            else ""
                        ),
                        values=(
                            (
                                "PDF available"
                                if any(
                                    reference_status(part) == "PDF available"
                                    for part in parts
                                )
                                else "No PDF found"
                            )
                            if self.pdf_discovery_only
                            else simple_status(
                                device["association"].get("status", "REVIEW")
                            ),
                            (
                                "Needs review"
                                if any(reference_review(part) for part in parts)
                                else ""
                            )
                            if self.pdf_discovery_only
                            else checked_count(
                                comparison_summary(self.project, device_indexes)
                            ),
                            "",
                            "",
                            device["label"],
                            "",
                            "",
                        ),
                        open=False,
                    )
                )
                if not flatten:
                    self.group_locations[child] = {
                        "kind": "device",
                        "group": group,
                        "device": device,
                        "indexes": device_indexes,
                    }
                    self.row_nodes[child] = (
                        group["node_tag"]
                        if device.get("bom_match")
                        else device["node_tag"]
                    )
                for part in parts:
                    if part["index"] is not None:
                        item = self.project["items"][part["index"]]
                        self._insert_part(
                            child,
                            part["index"],
                            f"{device_id}:part:{item['id']}:{part.get('result_index', 'bom')}",
                            node_tag=part["node_tag"],
                            review_status=(
                                reference_review(part)
                                if self.pdf_discovery_only
                                else None
                            ),
                        )
                        part_id = f"{device_id}:part:{item['id']}:{part.get('result_index', 'bom')}"
                        self.part_references[part_id] = part[
                            "evidence_references"
                        ]
                    else:
                        material = part["material"]
                        leaf = self.tree.insert(
                            child,
                            "end",
                            iid=f"{device_id}:material:{part['result_index']}",
                            text=material["description"],
                            values=(
                                reference_status(part)
                                if self.pdf_discovery_only
                                else unlinked_status(
                                    self.project, material["description"]
                                )[0],
                                reference_review(part)
                                if self.pdf_discovery_only
                                else "Needs BOM match",
                                "",
                                "",
                                material["device"],
                                material["manufacturer_info"],
                                "",
                            ),
                        )
                        self.row_nodes[leaf] = part["node_tag"]
                        self.group_locations[leaf] = {
                            "kind": "material",
                            "group": group,
                            "material": material,
                        }
                        self.tree.set(
                            leaf,
                            "reason",
                            unlinked_status(
                                self.project, material["description"]
                            )[1],
                        )
                        node = next(
                            n
                            for n in tree_data["nodes"]
                            if n["tag"] == part["node_tag"]
                        )
                        candidate = next(
                            c
                            for c in node["candidates"]
                            if c["result_index"] == part["result_index"]
                        )
                        reference = dict(material, part_number="")
                        name_counts = Counter(
                            ntpath.basename(c["path"]).casefold()
                            for c in candidate["pdf_candidates"]
                        )
                        for pdf_index, pdf in visible_pdf_choices(
                            candidate["pdf_candidates"],
                            show_more=self.show_more_pdfs.get(),
                            part_drawings_only=self.pdf_discovery_only,
                            bom=reference,
                        ):
                            pdf_row = self.tree.insert(
                                leaf,
                                "end",
                                iid=f"{leaf}:pdf:{pdf_index}",
                                text=pdf_display_name(
                                    pdf,
                                    candidate["pdf_candidates"],
                                    name_counts=name_counts,
                                ),
                                values=(
                                    discovery_status(
                                        {"bom": reference, "candidates": [pdf]}
                                    )
                                    if self.pdf_discovery_only
                                    else pdf_choice_label(pdf),
                                    reference_review(part)
                                    if self.pdf_discovery_only
                                    else "Needs BOM match",
                                    "",
                                    "",
                                    material["device"],
                                    material["manufacturer_info"],
                                    pdf["path"],
                                    pdf["reason"],
                                ),
                            )
                            self.row_nodes[pdf_row] = part["node_tag"]
                            self.group_locations[pdf_row] = dict(
                                self.group_locations[leaf],
                                kind="material_pdf",
                                pdf=pdf,
                            )
            if group["tag"] is None and not self.tree.get_children(root):
                self.tree.delete(root)
                self.group_locations.pop(root)
                self.row_nodes.pop(root)

        # Promoted CS rows can be inserted after the unlinked-parts heading.
        roots = sorted(
            self.tree.get_children(),
            key=lambda row: (
                self.group_locations[row]["group"]["tag"] is None,
                row == "outline:unassigned",
                self.group_locations[row]["group"].get("legend_order") is None,
                self.group_locations[row]["group"].get("legend_order") or 0,
            ),
        )
        for position, row in enumerate(roots):
            self.tree.move(row, "", position)

    def _show_outline_evidence(self, row):
        if row.endswith(":choices"):
            row = self.tree.parent(row)
        if self._switch_filter and self.locations.get(row) is None:
            switch = self._current_switch()
            if switch:
                self._show_switch_label(switch)
                return
        organization = (
            self.project.get("outline_organization") if self.project else None
        )
        node_tag = self.row_nodes.get(row)
        if not organization or not node_tag:
            self._show_part_tag_evidence(row)
            return
        tree = organization["tree"]
        node = next((n for n in tree["nodes"] if n["tag"] == node_tag), None)
        if node:
            group = self.group_locations.get(row) or {}
            location = self.locations.get(row)
            candidates = [
                candidate
                for candidate in node.get("candidates", [])
                if location is not None
                and candidate.get("bom")
                == self.project["items"][location[0]]["bom"]
            ]
            evidence = resolve_drawing_evidence(
                tree,
                node,
                candidates[0] if len(candidates) == 1 else None,
                assembly=group.get("kind") == "device",
                report=self.project.get("material_report"),
            )
            mapping = node.get("tag_detail_source")
            ancestor = row
            while not mapping and ancestor:
                mapping = (
                    self.group_locations.get(ancestor, {})
                    .get("group", {})
                    .get("tag_detail_source")
                )
                ancestor = self.tree.parent(ancestor)
            for entry in (mapping or {}).get("detail_entries", []):
                if entry not in evidence["Outline"]["entries"]:
                    evidence["Outline"]["entries"].append(entry)
            source_row = row
            while source_row and source_row not in self.part_references:
                source_row = self.tree.parent(source_row)
            for reference in self.part_references.get(source_row, []):
                source_node = next(
                    (
                        n
                        for n in tree["nodes"]
                        if n["tag"] == reference["node_tag"]
                    ),
                    None,
                )
                if source_node is None:
                    continue
                source_candidate = next(
                    (
                        c
                        for c in source_node.get("candidates", [])
                        if c["result_index"] == reference.get("result_index")
                    ),
                    None,
                )
                if source_candidate is None:
                    continue
                extra = resolve_drawing_evidence(
                    tree,
                    source_node,
                    source_candidate,
                    report=self.project.get("material_report"),
                )
                for pane, data in extra.items():
                    for entry in data["entries"]:
                        if entry not in evidence[pane]["entries"]:
                            evidence[pane]["entries"].append(entry)
            if location is not None and (
                not evidence["Outline"]["entries"]
                or all(
                    "legend only" in entry["label"]
                    for entry in evidence["Outline"]["entries"]
                )
            ):
                self._show_part_tag_evidence(row, evidence)
            else:
                self.evidence.show_evidence(evidence)
        else:
            self._show_part_tag_evidence(row)

    def _show_part_tag_evidence(self, row, evidence=None):
        from comparison.outline_locations import part_tags
        from comparison.drawing_evidence import _entry

        evidence = evidence or {
            "Outline": {
                "entries": [],
                "message": "Choose an outline PDF to locate this part.",
            },
            "Material list": {
                "entries": [],
                "message": "No material-row evidence available.",
            },
        }
        location = self.locations.get(row)
        if location is None or not self.project:
            self.evidence.show_evidence(evidence)
            return
        item = self.project["items"][location[0]]
        report = self.project.get("material_report") or {}
        tags = part_tags(item["bom"].get("location", ""))
        for result in report.get("results", []):
            if result.get("bom") != item["bom"]:
                continue
            material = result["material"]
            tags = part_tags(material.get("device", "")) or tags
            entry = _entry(
                report.get("material_list", {}),
                material.get("source", {}),
                f"{material['device']}: {material['description']}",
            )
            if entry and not evidence["Material list"]["entries"]:
                evidence["Material list"]["entries"].append(entry)
        path = self.outline_path.get().strip()
        if path and tags:
            try:
                page = int(self.outline_page.get() or 1)
                evidence["Outline"]["entries"] = [
                    {
                        "path": path,
                        "sha256": None,
                        "page": page,
                        "search_tags": tags,
                        "exclude_pages": report.get("material_list", {}).get(
                            "pages", []
                        )
                        if source_key(path)
                        == source_key(
                            report.get("material_list", {}).get("path")
                        )
                        else [],
                        "label": "Locating selected part: " + ", ".join(tags),
                    }
                ]
            except (OSError, ValueError) as error:
                evidence["Outline"] = {"entries": [], "message": str(error)}
        self.evidence.show_evidence(evidence)

    def _selection_location(self):
        selected = self.tree.selection()
        location = self.locations.get(selected[0]) if selected else None
        if not location and selected and selected[0].endswith(":choices"):
            location = self.locations.get(self.tree.parent(selected[0]))
        return location

    def _selection(self):
        location = self._selection_location()
        if not location or not self.project:
            return None
        index, candidate_index = location
        item = self.project["items"][index]
        if candidate_index is not None:
            candidate = item["candidates"][candidate_index]
        elif self.pdf_discovery_only:
            visible = [
                item["candidates"][pi]
                for i, pi in self.locations.values()
                if i == index and pi is not None
            ]
            path = model_pdf_path(
                visible,
                item.get("confirmed_pdf") or item.get("auto_pdf"),
                part_drawings_only=True,
                bom=item["bom"],
            )
            candidate = next(
                (c for c in item["candidates"] if c["path"] == path), None
            )
        else:
            candidate = available_source(item)[0]
        return item, candidate

    def _selected(self, _event):
        rows = self.tree.selection()
        if not rows:
            return
        row = rows[0]
        ancestor = row
        while ancestor:
            context = self.group_locations.get(ancestor)
            if context:
                tag = context["group"]["tag"]
                self.outline_group_choice.set(
                    next(
                        (
                            v
                            for v in self.outline_group_menu["values"]
                            if tag and v.startswith(tag + ":")
                        ),
                        "",
                    )
                )
                break
            ancestor = self.tree.parent(ancestor)
        self._show_outline_evidence(row)
        selection = self._selection()
        if not selection:
            group = self.group_locations.get(row)
            if group:
                label = (
                    group.get("device", {}).get("label")
                    or group["group"]["label"]
                )
                lines = [
                    label,
                    "Outline grouping does not confirm a physical DXF cutout assignment.",
                ]
                if group["group"].get("tag_detail_source"):
                    source = group["group"]["tag_detail_source"]
                    lines.extend(
                        [
                            "Mapped detail: "
                            + (group["group"].get("detail") or "Not supplied"),
                            "Enclosure PDF: " + source["enclosure_pdf"]["path"],
                            "Detail label pages: "
                            + ", ".join(map(str, source["detail_pages"])),
                            "Tag/detail map supplies associations; dimensions still need verification.",
                        ]
                    )
                association = group.get("device", {}).get("association")
                if association:
                    lines.append(
                        f"Equipment link: {association.get('status', 'REVIEW')} | {association.get('reason', '')}"
                    )
                for index in sorted(group.get("indexes", [])):
                    item = self.project["items"][index]
                    lines.append(
                        f"BOM {item['bom']['item']}: {item['bom']['part_number']} | {item['bom']['description']} | {item.get('measurement_comparison', {}).get('status', 'WAITING')}"
                    )
                from comparison.drawing_part_links import drawing_match_indexes

                tree = self.project.get("outline_organization", {}).get(
                    "tree", {}
                )
                source_node = next(
                    (
                        n
                        for n in tree.get("nodes", [])
                        if n["tag"] == group["group"]["tag"]
                    ),
                    None,
                )
                if source_node:
                    for index, match in drawing_match_indexes(
                        self.project, source_node
                    ):
                        bom = self.project["items"][index]["bom"]
                        pages = ", ".join(
                            str(page)
                            for page in sorted(
                                {
                                    entry["page"]
                                    for entry in match.get("evidence", [])
                                }
                            )
                        )
                        lines.append(
                            f"Drawing reference (review): {source_node['nameplate']['text']} -> {bom['location']} -> BOM {bom['item']} / {bom['part_number']} | {bom['manufacturer_info']} | drawing page(s) {pages}"
                        )
                if group.get("material"):
                    lines.append("Material-only row: " + str(group["material"]))
                if group.get("pdf"):
                    lines.append(
                        "PDF reference: "
                        + group["pdf"]["path"]
                        + "; BOM identity and placement still need review."
                    )
                if not group["group"].get("component_pdf_required", True):
                    lines.extend([LABEL_ONLY_STATUS, LABEL_ONLY_NOTE])
                elif not group.get("indexes"):
                    description = (
                        group.get("material", {}).get("description")
                        or group["group"]["label"]
                    )
                    status, action = unlinked_status(self.project, description)
                    lines.extend([status, "Next action: " + action])
                self._details("\n".join(lines))
            return
        item, candidate = selection
        checked = next(
            (
                check
                for check in item.get("candidate_comparisons", [])
                if candidate
                and (check.get("source_pdf") or {}).get("path")
                == candidate["path"]
            ),
            None,
        )
        self.evidence.show_measurements(
            checked
            or (item.get("measurement_comparison") if not candidate else None)
        )
        confirmed = item.get("confirmed_pdf") or {}
        from input.bom_lookup import _manufacturer_parts

        review = (
            confirmed
            if candidate and candidate["path"] == confirmed.get("path")
            else (candidate or {}).get("pdf_review", {})
        )
        self.review_model.set(
            review.get(
                "model",
                _manufacturer_parts(item["bom"]["manufacturer_info"])[1],
            )
        )
        self.review_revision.set(
            review.get(
                "revision",
                (candidate or {}).get("catalogue_link", {}).get("revision", ""),
            )
        )
        if candidate and candidate.get("path") == confirmed.get("path"):
            self.pages.set(",".join(map(str, confirmed["pages"])))
            self.note.set(confirmed["review_note"])
        else:
            self.pages.set(
                ",".join(
                    map(
                        str,
                        (candidate or {}).get(
                            "pages", (candidate or {}).get("pages_hint")
                        )
                        or [],
                    )
                )
                or "all"
            )
            self.note.set("")
        bom = item["bom"]
        text = f"BOM item {bom['item']} | {row_source(bom)} | qty {bom['quantity']} | {bom['part_number']}\n{bom['description']}\nManufacturer/model: {bom['manufacturer_info']} | Device/location: {bom['location']}\nScope: {'Included' if item['required'] else 'Excluded'} {item['scope_note']}"
        if item.get("source_conflicts"):
            text += "\nSource models need review:\n" + "\n".join(
                item["source_conflicts"]
            )
        action, reason = next_action(item)
        if self.pdf_discovery_only:
            action = discovery_status(item)
            reason = discovery_reason(item)
        text += f"\nNext action: {action}\n{reason}"
        if candidate:
            text += f"\nPDF: {candidate['path']} | {candidate.get('reason', 'Reviewed source')}"
            matching_pages = candidate.get("pages_hint") or candidate.get(
                "identity_pages"
            )
            if matching_pages:
                text += "\nMatching PDF pages: " + ", ".join(
                    map(str, matching_pages)
                )
            if candidate.get("lookup_warning"):
                text += "\n" + candidate["lookup_warning"]
            if self.pdf_discovery_only:
                text += "\nPDF details: " + pdf_choice_label(candidate)
            if candidate.get("material_source"):
                source = candidate["material_source"]
                text += f"\nDrawing parts list: {Path(source['path']).name}, page {source['page']} | {source['device']} | {source['manufacturer_info']}"
        source_row = row
        while source_row and source_row not in self.part_references:
            source_row = self.tree.parent(source_row)
        references = self.part_references.get(source_row, [])
        tree = (self.project.get("outline_organization") or {}).get("tree", {})
        if references:
            text += f"\n\nSupporting evidence ({len(references)} references; one BOM item):"
            for reference in references:
                node = next(
                    (
                        n
                        for n in tree.get("nodes", [])
                        if n["tag"] == reference["node_tag"]
                    ),
                    None,
                )
                source = next(
                    (
                        c["material"]
                        for c in (node or {}).get("candidates", [])
                        if c["result_index"] == reference.get("result_index")
                    ),
                    None,
                )
                if source:
                    text += f"\nMaterial page {source.get('source', {}).get('page', '?')}: {source['device']} | {source['description']} | {source.get('manufacturer_info', '')}"
                if reference.get("review_note"):
                    text += "\nReviewed BOM match: " + reference["review_note"]
        if item.get("validation_error"):
            text += "\n" + item["validation_error"]
        if not self.pdf_discovery_only and item.get("measurement_comparison"):
            checked = next(
                (
                    c
                    for c in item.get("candidate_comparisons", [])
                    if candidate
                    and c.get("source_pdf", {}).get("path", c.get("path"))
                    == candidate["path"]
                ),
                None,
            )
            text += "\n\n" + comparison_evidence_text(
                checked or item["measurement_comparison"]
            )
        self._details(text)

    def _search_issues(self):
        self.show_details.set(True)
        self._toggle_details()
        if self.project:
            errors = self.project.get("search_errors", []) + self.project.get(
                "drawing_errors", []
            )
            coverage = "\n".join(
                f"{r['path']}: {r['pdfs_seen']:,} PDFs ({r['status']})"
                + (
                    f" - {r.get('cache_age_seconds', 0) // 60} min old; Refresh folders for new PDFs"
                    if r["status"] == "cached"
                    else ""
                )
                for r in self.project.get("search_coverage", [])
            )
            self._details(
                "Source checks:\n"
                + "\n".join(
                    issue["message"] + " " + issue["action"]
                    for issue in self.project.get("source_issues", [])
                )
                + f"\n\nSaved PDF reviews: {self.review_store}\n"
                + f"Selective OCR: {self.project.get('text_search_coverage', {}).get('ocr_regions_read', 0)} fields read; {self.project.get('text_search_coverage', {}).get('ocr_cache_hits', 0)} cached fields reused.\n\n"
                + "Folder search:\n"
                + coverage
                + (
                    f"\n\nPart PDF lookup:\n{self.project['part_pdf_index']['path']}\n"
                    f"{self.project['part_pdf_index']['hits']}/{self.project['part_pdf_index']['lookups']} saved lookups reused. "
                    "Refresh folders after adding, moving or changing library PDFs.\n"
                    if self.project.get("part_pdf_index", {}).get("path")
                    else ""
                )
                + "\n\nPDF contents:\n"
                + (
                    f"Mode: {self.project.get('text_search_coverage', {}).get('mode', 'off')}\n"
                    f"Read {self.project.get('text_search_coverage', {}).get('pdfs_read', 0):,} PDFs. "
                    f"{self.project.get('text_search_coverage', {}).get('without_native_text', 0):,} have no readable native text.\n"
                    "NP components on the outline are searched first. OCR checks candidate title/model fields on the first two pages. "
                    "Recheck all PDF contents also revisits reviewed parts. OCR identities and dimensions still need manual review."
                )
                + "\n\nSearch issues:\n"
                + (
                    "\n".join(errors)
                    if errors
                    else "No folder or native PDF text errors recorded."
                )
            )

    def _details(self, text):
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", text)
        self.details.configure(state="disabled")

    def _open(self):
        rows = self.tree.selection()
        context = self.group_locations.get(rows[0], {}) if rows else {}
        if context.get("kind") == "material_pdf":
            open_pdf(context["pdf"]["path"], self)
            return True
        reference = (
            getattr(self, "online_rows", {}).get(rows[0]) if rows else None
        )
        if reference:
            import webbrowser
            from comparison.online_pdf import valid_web_url, browser_search_reference

            if reference.get("kind") == "search":
                location = self.locations.get(rows[0])
                if location is None or not self.project:
                    return False
                try:
                    reference.update(
                        browser_search_reference(
                            self.project["items"][location[0]]["bom"]
                        )
                    )
                except ValueError as error:
                    self.status.set(str(error))
                    return False
            if valid_web_url(reference["url"]):
                webbrowser.open(reference["url"])
                return True
            return False
        selection = self._selection()
        if not selection:
            return False
        if selection[1]:
            open_pdf(selection[1]["path"], self)
        else:
            self.tree.item(self.tree.selection()[0], open=True)
            self.status.set(
                "Choose a PDF below this part. Use Show more PDFs or Add PDF if needed."
            )
        return True

    def _double_click(self, event):
        if self._comparison_click(event) == "break":
            return "break"
        return open_clicked_model(self.tree, event, self._open)

    def _comparison_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return None
        row = self.tree.identify_row(event.y)
        if not row or row in self.locations:
            return None
        column = self.tree.identify_column(event.x)
        if self.tree.column(column, "id") != "comparison":
            return None
        self.tree.selection_set(row)
        self.tree.focus(row)
        self._show_comparison_summary(row)
        return "break"

    def _summary_indexes(self, row):
        if row == "switch:outline" and self.tree.exists("switch:device"):
            row = "switch:device"
        if row in self.locations:
            return {self.locations[row][0]}
        group = self.group_locations.get(row)
        if group:
            return set(group.get("indexes", []))
        indexes = set()

        def collect(parent):
            for child in self.tree.get_children(parent):
                if child in self.locations:
                    indexes.add(self.locations[child][0])
                collect(child)

        collect(row or "")
        return indexes

    def _show_comparison_summary(self, row=None):
        if not self.project:
            return
        if row is None:
            selected = self.tree.selection()
            row = selected[0] if selected else ""
        indexes = self._summary_indexes(row)
        label = self.tree.item(row, "text") if row else "Visible BOM parts"
        self._summary_scope = (
            (
                source_key(self.project["bom"]["path"]),
                self.project["bom"]["sha256"],
            ),
            tuple(
                self.project.get("outline_organization", {})
                .get("tree", {})
                .get("outline", {})
                .get(k)
                for k in ("sha256", "page")
            ),
            label,
            {self.project["items"][i]["id"] for i in indexes},
        )
        if not self._summary_window or not self._summary_window.winfo_exists():
            self._summary_window = ComparisonSummaryWindow(self)
        self._refresh_comparison_summary()
        self._summary_window.lift()

    def _refresh_comparison_summary(self):
        window = self._summary_window
        if not window or not window.winfo_exists() or not self._summary_scope:
            return
        bom_reference, outline_reference, label, ids = self._summary_scope
        if (
            not self.project
            or (
                source_key(self.project["bom"]["path"]),
                self.project["bom"]["sha256"],
            )
            != bom_reference
        ):
            window.update_summary(
                "BOM changed — select a group again", comparison_summary(None)
            )
            return
        if (
            tuple(
                self.project.get("outline_organization", {})
                .get("tree", {})
                .get("outline", {})
                .get(k)
                for k in ("sha256", "page")
            )
            != outline_reference
        ):
            window.update_summary(
                "Outline changed — select a group again",
                comparison_summary(None),
            )
            return
        indexes = [
            i
            for i, item in enumerate(self.project["items"])
            if item["id"] in ids
        ]
        window.update_summary(
            label,
            comparison_summary(self.project, indexes),
            running=self.running,
        )

    def _add(self):
        selection = self._selection()
        if not selection:
            return
        path = filedialog.askopenfilename(
            parent=self, filetypes=(("PDF", "*.pdf"),)
        )
        if path:
            try:
                add_pdf_candidate(
                    selection[0], path, include_excluded=self.pdf_discovery_only
                )
                self._populate()
            except ValueError as error:
                messagebox.showerror("Cannot add PDF", str(error), parent=self)

    def _confirm(self):
        selection = self._selection()
        if not selection or not selection[1]:
            messagebox.showinfo(
                "Select PDF",
                "Select a candidate PDF under its BOM item.",
                parent=self,
            )
            return
        try:
            confirm_bom_pdf(
                selection[0],
                selection[1]["path"],
                self.pages.get(),
                self.note.get(),
                model=self.review_model.get().strip(),
                revision=self.review_revision.get(),
                project_key=self.project["bom"]["sha256"],
                store=self.review_store,
                include_excluded=self.pdf_discovery_only,
            )
            from comparison.pdf_match_memory import propagate_review

            propagate_review(self.project, selection[0]["pdf_reviews"][-1])
            self._populate()
        except (
            OSError,
            ValueError,
            RuntimeError,
            sqlite3.DatabaseError,
        ) as error:
            messagebox.showerror("Cannot confirm PDF", str(error), parent=self)

    def _reject_pdf(self):
        selection = self._selection()
        if not selection or not selection[1]:
            self.status.set("Select a PDF under its BOM item to reject it.")
            return
        note = self.note.get().strip() or simpledialog.askstring(
            "Reject PDF",
            "Why is this PDF incorrect for this part?",
            parent=self,
        )
        if not note:
            return
        from comparison.pdf_match_memory import reject_bom_pdf

        try:
            review = reject_bom_pdf(
                selection[0],
                selection[1]["path"],
                note,
                model=self.review_model.get().strip(),
                revision=self.review_revision.get(),
                project_key=self.project["bom"]["sha256"],
                store=self.review_store,
            )
            from comparison.pdf_match_memory import propagate_review

            propagate_review(self.project, review)
            self._populate()
            self.status.set(
                "PDF rejection saved. Confirm PDF to approve it again after review; other revisions remain available."
            )
        except (
            OSError,
            ValueError,
            RuntimeError,
            sqlite3.DatabaseError,
        ) as error:
            messagebox.showerror("Cannot reject PDF", str(error), parent=self)

    def _use_pdf(self):
        selection = self._selection()
        if not selection or not selection[1]:
            messagebox.showinfo(
                "Select PDF",
                "Select a candidate PDF under its BOM item.",
                parent=self,
            )
            return
        try:
            select_auto_pdf(
                selection[0], selection[1]["path"], self.pages.get()
            )
            self._populate()
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror("Cannot select PDF", str(error), parent=self)

    def _scope(self):
        selection = self._selection()
        if not selection:
            return
        item = selection[0]
        note = ""
        if item["required"]:
            note = simpledialog.askstring(
                "Exclude from panel comparison",
                "Why does this BOM item have no mounting or cutout requirement on this panel?",
                parent=self,
            )
            if note is None:
                return
        try:
            set_item_scope(item, not item["required"], note)
            self._populate()
        except ValueError as error:
            messagebox.showerror("Cannot change scope", str(error), parent=self)

    def _compare(self):
        if self.running or not self.project:
            return
        if self.is_comparing():
            messagebox.showinfo(
                "Comparison running",
                "Wait for the current DXF comparison to finish.",
                parent=self,
            )
            return
        directory = (
            Path(tempfile.gettempdir())
            / "PanelPartVerification"
            / "bom-part-pdfs"
            / self.project["bom"]["sha256"]
        )
        self._start(
            "prepare",
            {
                "project": deepcopy(self.project),
                "panel_path": self.panel_path.get().strip(),
                "output_dir": directory,
                "available_only": True,
            },
        )

    def _save(self):
        if not self.project or self.running:
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".json",
            filetypes=(("JSON", "*.json"),),
        )
        if path:
            target = Path(path)
            if target.suffix.lower() != ".json":
                messagebox.showerror(
                    "Cannot save inventory",
                    "Save the inventory as a .json file.",
                    parent=self,
                )
                return
            saved = deepcopy(self.project)
            try:
                saved["outline_input"] = {
                    "path": self.outline_path.get().strip(),
                    "page": int(self.outline_page.get()),
                }
                validate_inventory(saved)
            except ValueError as error:
                messagebox.showerror(
                    "Cannot save inventory", str(error), parent=self
                )
                return
            saved["search_folders"] = parse_search_folders(self.roots.get())
            saved.setdefault("panel", {})[
                "path"
            ] = self.panel_path.get().strip()
            temporary = None
            try:
                # Replace the old project only after the complete JSON is written.
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=target.parent,
                    suffix=".tmp",
                    delete=False,
                ) as stream:
                    temporary = Path(stream.name)
                    json.dump(saved, stream, indent=2)
                temporary.replace(target)
            except (OSError, TypeError, ValueError) as error:
                messagebox.showerror(
                    "Cannot save inventory", str(error), parent=self
                )
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass

    def _load(self):
        if self.running:
            return
        path = filedialog.askopenfilename(
            parent=self, filetypes=(("JSON", "*.json"),)
        )
        if not path:
            return
        try:
            project = json.loads(Path(path).read_text(encoding="utf-8"))
            validate_inventory(project)
            project["pdf_discovery_only"] = self.pdf_discovery_only
            apply_part_exclusions(project)
            if self.pdf_discovery_only:
                for item in project["items"]:
                    for candidate in item["candidates"]:
                        candidate.update(
                            dimensional_pdf=False,
                            dimension_pages=[],
                            part_document=False,
                            drawing_rejection="Refreshing saved PDF evidence",
                        )
            organization = deepcopy(project.get("outline_organization"))
            self._loading_inventory = True
            self.project = project
            self.search.set("")
            self.part_type.set("All")
            self._saved_outline_tree = None
            self._switch_filter = None
            self.switch_choice.set("")
            self.switch_tag.set("")
            self.switch_summary.set(
                "Choose an outline switch to find its BOM part and PDF."
            )
            self.bom_path.set(project["bom"]["path"])
            self.panel_path.set(project.get("panel", {}).get("path", ""))
            self.roots.set(
                format_search_folders(project.get("search_folders", []))
            )
            self.search_text.set(bool(project.get("native_text_search")))
            self.read_scans.set(bool(project.get("automatic_ocr", False)))
            outline_input = project.get("outline_input")
            if outline_input:
                self.outline_path.set(outline_input["path"])
                self.outline_page.set(str(outline_input["page"]))
                if organization:
                    self.project["outline_organization"] = organization
            elif organization:
                tree = organization["tree"]
                self.outline_path.set(tree["outline"]["path"])
                self.outline_page.set(str(tree["outline"].get("page", 1)))
                self.project["outline_organization"] = organization
            else:
                self.outline_path.set("")
                self.outline_page.set("1")
                self._saved_outline_tree = None
            if self.on_load:
                self.on_load(project)
            self._populate()
            if self.pdf_discovery_only:
                self._start(
                    "inspect",
                    {
                        "project": deepcopy(project),
                        "cache_path": Path(tempfile.gettempdir())
                        / "PanelPartVerification"
                        / "bom-pdf-text.sqlite",
                    },
                )
            else:
                self._queue_organize()
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror(
                "Cannot load inventory", str(error), parent=self
            )
        finally:
            self._loading_inventory = False
