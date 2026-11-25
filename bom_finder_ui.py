"""Desktop review window for read-only BOM reference PDF lookup."""

import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from input.bom_lookup import DEFAULT_SEARCH_ROOTS, find_bom_pdfs
from input.search_folders import format_search_folders, parse_search_folders
from input.bom_sources import refresh_bom, row_source
from bom_files_ui import BomFilesEditor


class BomFinder(ttk.Frame):

    def __init__(self, parent):
        window = tk.Toplevel(parent)
        window.title("Find BOM Reference PDFs")
        window.geometry("1120x680")
        window.minsize(800, 500)
        super().__init__(window, padding=12)
        self.pack(fill="both", expand=True)
        self.window = window
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.running = False
        self.matches = {}
        self.bom_path = tk.StringVar()
        self.status = tk.StringVar(
            value="Choose the actual BOM PDF, then search."
        )

        self.columnconfigure(1, weight=1)
        self.rowconfigure(3, weight=1)
        ttk.Label(self, text='BOM PDFs').grid(row=0, column=0, sticky='w')
        self.bom_files = BomFilesEditor(self, self.bom_path)
        self.bom_files.grid(row=0, column=1, columnspan=2, sticky='ew', padx=8)
        ttk.Label(self, text="Search folders (one per line)").grid(
            row=1, column=0, sticky="nw", pady=(10, 0)
        )
        self.roots = tk.Text(self, height=3, width=65)
        self.roots.grid(row=1, column=1, sticky="ew", padx=8, pady=(10, 0))
        self.roots.insert("1.0", "\n".join(DEFAULT_SEARCH_ROOTS))
        ttk.Button(self, text="Add folder", command=self._add_folder).grid(
            row=1, column=2, sticky="n", pady=(10, 0)
        )

        buttons = ttk.Frame(self)
        buttons.grid(row=2, column=0, columnspan=3, sticky="ew", pady=10)
        self.search_button = ttk.Button(
            buttons, text="Search PDFs", command=self._start_search
        )
        self.search_button.pack(side="left")
        self.cancel_button = ttk.Button(
            buttons, text="Cancel", command=lambda: self.cancel.set(), state="disabled"
        )
        self.cancel_button.pack(side="left", padx=6)
        ttk.Button(
            buttons, text="Open selected PDF", command=self._open_selected
        ).pack(side="right")
        ttk.Button(
            buttons, text="Copy selected path", command=self._copy_path
        ).pack(side="right", padx=6)

        table = ttk.Frame(self)
        table.grid(row=3, column=0, columnspan=3, sticky="nsew")
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            table,
            columns=("part", "manufacturer", "match", "path"),
            show="tree headings",
        )
        self.tree.heading("#0", text="BOM item / candidate")
        self.tree.heading("part", text="PEC part")
        self.tree.heading("manufacturer", text="Manufacturer info")
        self.tree.heading("match", text="Match")
        self.tree.heading("path", text="PDF path")
        self.tree.column("#0", width=130)
        self.tree.column("part", width=135)
        self.tree.column("manufacturer", width=245)
        self.tree.column("match", width=205)
        self.tree.column("path", width=330)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<Double-1>", lambda _event: self._open_selected())
        scrollbar = ttk.Scrollbar(
            table, orient="vertical", command=self.tree.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scrollbar.set)
        ttk.Label(self, textvariable=self.status).grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )
        window.protocol("WM_DELETE_WINDOW", self._close)

    def _browse_bom(self):
        self.bom_files.add()

    def _add_folder(self):
        path = filedialog.askdirectory(
            parent=self.window, title="Choose another PDF search folder"
        )
        if path:
            paths = parse_search_folders(self.roots.get("1.0", "end"))
            paths.append(path)
            self.roots.delete("1.0", "end")
            self.roots.insert(
                "1.0",
                format_search_folders(
                    parse_search_folders(format_search_folders(paths))
                ),
            )

    def _start_search(self):
        if self.running:
            return
        try:
            refresh_bom(self.bom_path)
        except (OSError, ValueError, RuntimeError) as error:
            self.status.set(str(error))
            return
        path = Path(self.bom_path.get().strip())
        roots = parse_search_folders(self.roots.get("1.0", "end"))
        if not path.is_file() or not roots:
            messagebox.showerror(
                "Missing input",
                "Choose an actual BOM PDF and at least one search folder.",
                parent=self.window,
            )
            return
        self.cancel = threading.Event()
        self.running = True
        self.search_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.status.set("Reading BOM and indexing PDF filenames...")
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.matches.clear()
        threading.Thread(
            target=self._search_worker,
            args=(path, roots, self.cancel),
            daemon=True,
        ).start()
        self.window.after(100, self._poll)

    def _search_worker(self, path, roots, cancel):
        try:
            rows, errors, count = find_bom_pdfs(
                path,
                roots,
                progress=lambda count, root: self.events.put(
                    ("progress", count, root)
                ),
                cancel=cancel,
            )
            self.events.put(("done", rows, errors, count))
        except Exception as error:
            self.events.put(("error", str(error)))

    def _poll(self):
        if not self.window.winfo_exists():
            return
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "progress":
                    self.status.set(f"Indexed {event[1]} PDFs in {event[2]}...")
                elif event[0] == "done":
                    self._show_results(*event[1:])
                    self._finish()
                elif event[0] == "error":
                    messagebox.showerror(
                        "BOM search failed", event[1], parent=self.window
                    )
                    self.status.set(event[1])
                    self._finish()
        except queue.Empty:
            pass
        if self.running:
            self.window.after(100, self._poll)

    def _show_results(self, rows, errors, count):
        if self.cancel.is_set():
            self.status.set("Search canceled.")
            return
        matched = 0
        for row in rows:
            candidates = row["candidates"]
            if candidates:
                matched += 1
            parent = self.tree.insert(
                "",
                "end",
                text=f"{row['item']} (qty {row['quantity']})",
                open=bool(candidates),
                values=(
                    row["part_number"],
                    row["manufacturer_info"],
                    f"{len(candidates)} candidate(s)"
                    if candidates
                    else "No filename match",
                    f"BOM {row_source(row)}",
                ),
            )
            for candidate in candidates:
                child = self.tree.insert(
                    parent,
                    "end",
                    text="Review PDF",
                    values=(
                        row["part_number"],
                        row["manufacturer_info"],
                        candidate["reason"],
                        candidate["path"],
                    ),
                )
                self.matches[child] = candidate["path"]
        message = f"{matched}/{len(rows)} BOM rows have candidates across {count} PDFs."
        if errors:
            message += f" {len(errors)} folder(s) could not be fully read."
            messagebox.showwarning(
                "Folder access issues",
                "\n".join(errors[:10]),
                parent=self.window,
            )
        self.status.set(message)

    def _finish(self):
        self.running = False
        self.search_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")

    def _selected_path(self):
        selection = self.tree.selection()
        if selection:
            return self.matches.get(selection[0])
        return None

    def _open_selected(self):
        path = self._selected_path()
        if path:
            try:
                os.startfile(path)
            except OSError as error:
                messagebox.showerror(
                    "Cannot open PDF", str(error), parent=self.window
                )

    def _copy_path(self):
        path = self._selected_path()
        if path:
            self.window.clipboard_clear()
            self.window.clipboard_append(path)
            self.status.set(f"Copied: {path}")

    def _close(self):
        self.cancel.set()
        self.window.destroy()
