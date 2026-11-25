"""Shared multiple-folder editor for PDF searches."""

import tkinter as tk
from tkinter import filedialog, ttk

from input.search_folders import format_search_folders, parse_search_folders


class SearchFolderEditor(ttk.Frame):
    """Keep multiple editors synchronized through their shared StringVar."""

    def __init__(self, parent, variable):
        super().__init__(parent)
        self.variable = variable
        self._updating = False
        self.columnconfigure(0, weight=1)
        self.text = tk.Text(self, height=3, width=1, wrap="none", undo=True)
        self.text.grid(row=0, column=0, sticky="ew")
        vertical = ttk.Scrollbar(self, command=self.text.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(
            self, orient="horizontal", command=self.text.xview
        )
        horizontal.grid(row=1, column=0, sticky="ew")
        self.text.configure(
            yscrollcommand=vertical.set, xscrollcommand=horizontal.set
        )
        controls = ttk.Frame(self)
        controls.grid(row=0, column=2, sticky="n", padx=(6, 0))
        self.add_button = ttk.Button(
            controls, text="Add folder", command=self._add
        )
        self.add_button.pack(fill="x")
        self.remove_button = ttk.Button(
            controls, text="Remove selected", command=self._remove
        )
        self.remove_button.pack(fill="x", pady=(3, 0))
        ttk.Label(
            self, text="One folder per line. Searches include subfolders."
        ).grid(row=2, column=0, columnspan=3, sticky="w")
        self._trace = variable.trace_add("write", self._from_variable)
        self.text.bind("<<Modified>>", self._from_text)
        self.bind("<Destroy>", self._destroyed, add=True)
        self._from_variable()

    def _from_variable(self, *_args):
        if self._updating:
            return
        self._updating = True
        try:
            state = self.text.cget("state")
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.insert(
                "1.0",
                format_search_folders(
                    parse_search_folders(self.variable.get())
                ),
            )
            self.text.edit_modified(False)
            self.text.configure(state=state)
        finally:
            self._updating = False

    def _from_text(self, _event=None):
        if self._updating or not self.text.edit_modified():
            return
        self._updating = True
        try:
            self.variable.set(self.text.get("1.0", "end-1c"))
            self.text.edit_modified(False)
        finally:
            self._updating = False

    def _add(self):
        path = filedialog.askdirectory(
            parent=self, title="Choose PDF search folder"
        )
        if path:
            self._from_text()
            paths = parse_search_folders(self.variable.get())
            paths.append(path)
            self.variable.set(
                format_search_folders(
                    parse_search_folders(format_search_folders(paths))
                )
            )

    def _remove(self):
        """Remove selected lines, or the cursor's line when nothing is selected."""
        ranges = self.text.tag_ranges("sel")
        first = str(ranges[0]) if ranges else self.text.index("insert")
        last = str(ranges[1]) if ranges else first
        start = int(first.split(".")[0]) - 1
        stop = int(last.split(".")[0])
        if ranges and last.endswith(".0") and stop > start + 1:
            stop -= 1
        lines = self.text.get("1.0", "end-1c").split("\n")
        del lines[start:stop]
        self.variable.set("\n".join(lines))

    def _destroyed(self, event):
        if event.widget is self:
            self.variable.trace_remove("write", self._trace)
