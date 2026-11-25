"""Standalone material-list-to-BOM comparison tab for the desktop app."""

import json
from pathlib import Path
import queue
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pdf_open_ui import open_pdf

from comparison.material_bom import compare_documents
from comparison.bom_comparison_summary import source_key
from comparison.part_classification import PART_TYPES, classify_part
from input.pdf_dimensions import file_digest
from input.bom_sources import refresh_bom, row_source
from bom_files_ui import BomFilesEditor


def matching_result_indexes(
    results, query, *, issues_only=False, part_type="All"
):
    """Find material/BOM rows by device, part number, model, or description."""
    terms = query.casefold().split()
    matches = []
    for index, result in enumerate(results):
        if issues_only and result["status"] == "MATCH":
            continue
        material = result["material"]
        bom = result.get("bom") or {}
        classification = result.setdefault(
            "classification", classify_part(material, bom)
        )
        if part_type != "All" and classification["category"] != part_type:
            continue
        fields = (
            result["status"],
            classification["category"],
            material.get("device", ""),
            material.get("manufacturer_info", ""),
            material.get("description", ""),
            bom.get("item", ""),
            bom.get("part_number", ""),
            bom.get("location", ""),
            bom.get("manufacturer_info", ""),
            bom.get("description", ""),
            *(result.get("bom_candidates") or ()),
        )
        searchable = " ".join(str(field) for field in fields).casefold()
        compact = re.sub(r"[^a-z0-9]", "", searchable)
        if all(
            term in searchable or re.sub(r"[^a-z0-9]", "", term) in compact
            for term in terms
        ):
            matches.append(index)
    return matches


class MaterialBomTab(ttk.Frame):

    def __init__(self, parent, *, on_change=None):
        super().__init__(parent, padding=6)
        self.on_change = on_change
        self.columnconfigure(1, weight=1)
        self.rowconfigure(4, weight=1)
        self.material_path = tk.StringVar()
        self.bom_path = tk.StringVar()
        self.pages = tk.StringVar(value="1")
        self.issues_only = tk.BooleanVar(value=True)
        self.search_query = tk.StringVar()
        self.part_type_filter = tk.StringVar(value="All")
        self.summary = tk.StringVar(
            value="Choose the scanned material list and actual BOM PDFs."
        )
        self.report = None
        self.events = queue.Queue()
        self.cancel_event = threading.Event()
        self.running = False
        self.visible_results = {}

        ttk.Label(self, text="Material List PDF").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Entry(self, textvariable=self.material_path).grid(
            row=0, column=1, sticky="ew", padx=6
        )
        ttk.Button(
            self,
            text="Browse",
            command=lambda: self._browse(self.material_path, "material list"),
        ).grid(row=0, column=2)
        ttk.Label(self, text="BOM PDFs (electrical / mechanical)").grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )
        self.bom_files = BomFilesEditor(self, self.bom_path)
        self.bom_files.grid(row=1, column=1, columnspan=2, sticky='ew', padx=6, pady=(4, 0))

        toolbar = ttk.Frame(self)
        toolbar.grid(row=2, column=0, columnspan=3, sticky="ew", pady=5)
        ttk.Label(toolbar, text="Material pages").pack(side="left")
        ttk.Entry(toolbar, textvariable=self.pages, width=8).pack(
            side="left", padx=(4, 10)
        )
        self.compare_button = ttk.Button(
            toolbar, text="Compare", command=self._start
        )
        self.compare_button.pack(side="left")
        self.cancel_button = ttk.Button(
            toolbar,
            text="Cancel",
            command=self.cancel_event.set,
            state="disabled",
        )
        self.cancel_button.pack(side="left", padx=5)
        ttk.Checkbutton(
            toolbar,
            text="Issues only",
            variable=self.issues_only,
            command=self._populate,
        ).pack(side="left", padx=8)
        self.save_button = ttk.Button(
            toolbar,
            text="Save JSON",
            command=self._save,
            state="disabled",
        )
        self.save_button.pack(side="right")
        ttk.Button(
            toolbar,
            text="Find BOM Reference PDFs",
            command=self._open_finder,
        ).pack(side="right", padx=4)
        ttk.Button(
            toolbar,
            text="Open BOM",
            command=lambda: self._open_pdf(self.bom_path.get()),
        ).pack(side="right", padx=4)
        ttk.Button(
            toolbar,
            text="Open material list",
            command=lambda: self._open_pdf(self.material_path.get()),
        ).pack(side="right", padx=4)

        search_bar = ttk.Frame(self)
        search_bar.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(0, 5))
        ttk.Label(search_bar, text="Search parts").pack(side="left")
        self.search_entry = ttk.Entry(
            search_bar, textvariable=self.search_query
        )
        self.search_entry.pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(
            search_bar, text="Clear", command=lambda: self.search_query.set("")
        ).pack(side="left")
        self.search_query.trace_add("write", lambda *_args: self._populate())
        ttk.Label(search_bar, text="Part type").pack(side="left", padx=(12, 4))
        ttk.Combobox(
            search_bar,
            textvariable=self.part_type_filter,
            values=("All", *PART_TYPES),
            state="readonly",
            width=12,
        ).pack(side="left")
        self.part_type_filter.trace_add("write", lambda *_: self._populate())

        table_frame = ttk.Frame(self)
        table_frame.grid(row=4, column=0, columnspan=3, sticky="nsew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.table = ttk.Treeview(
            table_frame,
            columns=(
                "status",
                "type",
                "device",
                "material",
                "item",
                "part",
                "bom",
                "reason",
            ),
            show="headings",
            selectmode="browse",
        )
        for name, title, width in (
            ("status", "Result", 95),
            ("type", "Part type", 105),
            ("device", "Drawing device", 125),
            ("material", "Material-list reference", 220),
            ("item", "BOM item", 75),
            ("part", "PEC part", 130),
            ("bom", "Actual BOM reference", 220),
            ("reason", "Why review", 300),
        ):
            self.table.heading(name, text=title)
            self.table.column(name, width=width, anchor="w")
        self.table.grid(row=0, column=0, sticky="nsew")
        self.table.bind("<<TreeviewSelect>>", self._show_selected)
        vertical = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.table.yview
        )
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(
            table_frame, orient="horizontal", command=self.table.xview
        )
        horizontal.grid(row=1, column=0, sticky="ew")
        self.table.configure(
            yscrollcommand=vertical.set, xscrollcommand=horizontal.set
        )

        ttk.Label(self, textvariable=self.summary, wraplength=850).grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(4, 0)
        )
        self.details = tk.Text(self, height=5, wrap="word")
        self.details.grid(row=6, column=0, columnspan=3, sticky="ew")
        self.details.configure(state="disabled")

    def _browse(self, variable, label):
        path = filedialog.askopenfilename(
            parent=self,
            title=f"Choose {label} PDF",
            filetypes=(("PDF", "*.pdf"),),
        )
        if path:
            variable.set(path)

    def _open_finder(self):
        from bom_finder_ui import BomFinder

        BomFinder(self)

    def _source_inputs(self):
        return (
            source_key(self.material_path.get().strip()),
            source_key(self.bom_path.get().strip()),
            self.pages.get().strip(),
        )

    def _start(self):
        if self.running:
            return
        try:
            refresh_bom(self.bom_path)
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror('BOM PDFs', str(error), parent=self)
            return
        material = Path(self.material_path.get().strip())
        bom = Path(self.bom_path.get().strip())
        if not material.is_file() or not bom.is_file():
            messagebox.showerror(
                "Missing PDFs",
                "Choose the material-list PDF and actual BOM PDF.",
                parent=self,
            )
            return
        if not self.pages.get().strip():
            messagebox.showerror(
                "Missing page",
                "Enter the material-reference page number.",
                parent=self,
            )
            return
        self.report = None
        self._request_sources = self._source_inputs()
        self.cancel_event = threading.Event()
        self.running = True
        self.compare_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.save_button.configure(state="disabled")
        self.summary.set("Reading actual BOM and material-reference tables...")
        for item in self.table.get_children():
            self.table.delete(item)
        self.visible_results.clear()
        if self.on_change:
            self.on_change()
        threading.Thread(
            target=self._worker,
            args=(material, bom, self.pages.get().strip(), self.cancel_event),
            daemon=True,
        ).start()
        self.after(100, self._poll)

    def _worker(self, material, bom, pages, cancel):
        try:
            report = compare_documents(
                material,
                bom,
                material_pages=pages,
                progress=lambda message: self.events.put(("progress", message)),
                cancel_event=cancel,
            )
            self.events.put(("done", report))
        except Exception as error:
            self.events.put(("error", str(error)))

    def _poll(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "progress":
                    self.summary.set(event[1])
                elif event[0] == "done":
                    self.report = event[1]
                    current = self._source_inputs()
                    if current != self._request_sources:
                        self.report = None
                        self.summary.set(
                            "Inputs changed. Compare the current project again."
                        )
                        self._finish()
                        continue
                    if self.report:
                        try:
                            for source in (
                                self.report["material_list"],
                                self.report["actual_bom"],
                            ):
                                if (
                                    file_digest(source["path"])
                                    != source["sha256"]
                                ):
                                    raise ValueError(
                                        "A source PDF changed while reading. Compare again."
                                    )
                        except (OSError, ValueError) as error:
                            self.report = None
                            self.summary.set(str(error))
                            self._finish()
                            continue
                    if self.report is None:
                        self.summary.set("Comparison canceled.")
                    else:
                        self._populate()
                        self.save_button.configure(state="normal")
                    self._finish()
                elif event[0] == "error":
                    self.summary.set(event[1])
                    messagebox.showerror(
                        "Material/BOM comparison failed", event[1], parent=self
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
        self.compare_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        if self.on_change:
            self.on_change()

    def _populate(self):
        for item in self.table.get_children():
            self.table.delete(item)
        self.visible_results.clear()
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.configure(state="disabled")
        if self.report is None:
            return
        shown_indexes = matching_result_indexes(
            self.report["results"],
            self.search_query.get().strip(),
            issues_only=self.issues_only.get(),
            part_type=self.part_type_filter.get(),
        )
        for index in shown_indexes:
            result = self.report["results"][index]
            material = result["material"]
            bom = result["bom"] or {}
            item = self.table.insert(
                "",
                "end",
                values=(
                    result["status"],
                    result["classification"]["category"],
                    material["device"],
                    material["manufacturer_info"],
                    bom.get("item", ""),
                    bom.get("part_number", ""),
                    bom.get("manufacturer_info", ""),
                    result["reason"],
                ),
            )
            self.visible_results[item] = index
        counts = self.report["counts"]
        summary = (
            f"Showing {len(shown_indexes)} of {len(self.report['results'])} rows. "
            f"{counts['MATCH']} matches, {counts['DIFFERENCE']} differences, "
            f"{counts['NOT FOUND']} not found, {counts['REVIEW']} review. "
            "Check scanned-text coverage before approval."
        )
        if (
            not shown_indexes
            and self.issues_only.get()
            and self.search_query.get().strip()
        ):
            summary += " Turn off Issues only to include matched parts."
        self.summary.set(summary)

    def _show_selected(self, _event):
        selection = self.table.selection()
        if (
            not selection
            or self.report is None
            or selection[0] not in self.visible_results
        ):
            return
        result = self.report["results"][self.visible_results[selection[0]]]
        material = result["material"]
        bom = result["bom"]
        lines = [
            f"{result['status']}: {result['reason']}",
            f"Part type: {result['classification']['category']} | {result['classification']['reason']}",
            f"Material list page {material['source']['page']} | "
            f"Device: {material['device'] or '(unread)'} | "
            f"Manufacturer: {material['manufacturer_info']}",
            f"Material description: {material['description']}",
        ]
        if bom:
            lines.extend(
                (
                    f"Actual BOM {row_source(bom)} | Item {bom['item']} | "
                    f"Part {bom['part_number']} | "
                    f"Qty {bom['quantity']} | Location: {bom['location']}",
                    f"BOM manufacturer: {bom['manufacturer_info']}",
                    f"BOM description: {bom['description']}",
                )
            )
        elif result.get("bom_candidates"):
            lines.append(
                "Possible BOM items: " + ", ".join(result["bom_candidates"])
            )
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", "\n".join(lines))
        self.details.configure(state="disabled")

    def _open_pdf(self, value):
        # Paths can come from a shared project file; open_pdf refuses non-PDFs.
        if value.strip():
            open_pdf(value.strip(), self)

    def _save(self):
        if self.report is None:
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Save material-list/BOM comparison",
            defaultextension=".json",
            filetypes=(("JSON", "*.json"),),
        )
        if path:
            try:
                Path(path).write_text(
                    json.dumps(self.report, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
            except OSError as error:
                messagebox.showerror(
                    "Cannot save comparison", str(error), parent=self
                )
