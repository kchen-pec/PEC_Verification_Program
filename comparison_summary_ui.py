"""One view of an equipment group's individual PDF measurement results."""

import tkinter as tk
from tkinter import ttk

from comparison.bom_comparison_summary import checked_count
from pdf_open_ui import open_pdf, open_clicked_model


class ComparisonSummaryWindow(tk.Toplevel):

    def __init__(self, parent):
        super().__init__(parent)
        self.title("Comparison summary")
        self.geometry("1180x520")
        self.minsize(760, 330)
        self.transient(parent.winfo_toplevel())
        self.rows = {}
        self.summary = {"rows": []}
        self.heading = tk.StringVar()
        self.counts = tk.StringVar()
        self.note = tk.StringVar()
        self.filter = tk.StringVar(value="Checked PDFs")
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(3, weight=1)
        ttk.Label(
            frame, textvariable=self.heading, font=("Segoe UI", 11, "bold")
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(frame, textvariable=self.counts).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 8)
        )
        filters = ttk.Frame(frame)
        filters.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        ttk.Label(filters, text="Show").pack(side="left")
        menu = ttk.Combobox(
            filters,
            textvariable=self.filter,
            values=("Checked PDFs", "Not checked", "All"),
            state="readonly",
            width=18,
        )
        menu.pack(side="left", padx=5)
        menu.bind("<<ComboboxSelected>>", lambda _: self._populate())
        ttk.Label(
            filters,
            text="Scans/errors are attempts. PASS = measurements match; review model and placement.",
            wraplength=750,
        ).pack(side="left", padx=8)
        self.tree = ttk.Treeview(
            frame,
            columns=("part", "number", "location", "pdf", "result", "detail"),
            show="headings",
            selectmode="browse",
        )
        for column, label, width in (
            ("part", "BOM part / description", 210),
            ("number", "Part number", 125),
            ("location", "Device / location", 110),
            ("pdf", "PDF", 340),
            ("result", "Result", 125),
            ("detail", "DXF detail", 100),
        ):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, minwidth=70, anchor="w")
        self.tree.grid(row=3, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(
            frame, orient="vertical", command=self.tree.yview
        )
        vertical.grid(row=3, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(
            frame, orient="horizontal", command=self.tree.xview
        )
        horizontal.grid(row=4, column=0, sticky="ew")
        self.tree.configure(
            yscrollcommand=vertical.set, xscrollcommand=horizontal.set
        )
        self.tree.tag_configure("pass", foreground="#166534")
        self.tree.tag_configure("attention", foreground="#9a3412")
        self.tree.tag_configure("pending", foreground="#555555")
        self.tree.bind("<<TreeviewSelect>>", self._selected)
        self.tree.bind("<Double-1>", self._double_click)
        ttk.Label(frame, textvariable=self.note, wraplength=1100).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=8
        )
        actions = ttk.Frame(frame)
        actions.grid(row=6, column=0, columnspan=2, sticky="ew")
        self.open_button = ttk.Button(
            actions, text="Open PDF", command=self._open, state="disabled"
        )
        self.open_button.pack(side="left")
        ttk.Button(actions, text="Close", command=self.destroy).pack(
            side="right"
        )

    def update_summary(self, label, summary, *, running=False):
        self.summary = summary
        self.heading.set(f"{label} — {checked_count(summary)}")
        self.counts.set(
            f"{summary['checked_pdfs']} PDFs checked · {summary['passed_pdfs']} PASS · {summary['scan_pdfs']} scans to read · {summary['error_pdfs']} errors · {summary['total_parts'] - summary['checked_parts']} parts not checked"
            + (" · Comparing… updates appear here" if running else "")
        )
        self._populate()

    def _populate(self):
        selected = self.tree.selection()
        scroll = self.tree.yview()
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        for row in self.summary["rows"]:
            if self.filter.get() == "Checked PDFs" and not row["checked"]:
                continue
            if self.filter.get() == "Not checked" and row["checked"]:
                continue
            self.rows[row["key"]] = row
            self.tree.insert(
                "",
                "end",
                iid=row["key"],
                values=tuple(
                    row[k]
                    for k in (
                        "part",
                        "part_number",
                        "location",
                        "pdf",
                        "result",
                        "detail",
                    )
                ),
                tags=(
                    "pending"
                    if not row["checked"]
                    else "pass"
                    if row["status"] == "PASS"
                    else "attention",
                ),
            )
        if selected and selected[0] in self.rows:
            self.tree.selection_set(selected[0])
        if scroll:
            self.tree.yview_moveto(scroll[0])
        self._selected(None)

    def _selected(self, _event):
        selected = self.tree.selection()
        row = self.rows.get(selected[0]) if selected else None
        self.open_button.configure(
            state="normal" if row and row["path"] else "disabled"
        )
        self.note.set(
            f"Device / location: {row['location'] or 'Not recorded'}\n{row['path']}\n{row['note']}"
            if row
            else (
                "No PDFs have been checked in this group. Choose All to see the parts waiting for comparison."
                if not self.rows and self.filter.get() == "Checked PDFs"
                else "Select a row to see its location and PDF path. Double-click to open its PDF."
            )
        )

    def _open(self):
        selected = self.tree.selection()
        row = self.rows.get(selected[0]) if selected else None
        if row and row["path"]:
            open_pdf(row["path"], self)
        return True

    def _double_click(self, event):
        return open_clicked_model(self.tree, event, self._open)
