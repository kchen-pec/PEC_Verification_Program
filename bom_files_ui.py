"""Select electrical and mechanical BOM PDFs using the existing shared input."""

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from input.bom_sources import bom_paths, prepare_bom


class BomFilesEditor(ttk.Frame):
    def __init__(self, parent, variable):
        super().__init__(parent)
        self.variable = variable
        self.paths = []
        self.columnconfigure(0, weight=1)
        self.listbox = tk.Listbox(self, height=2, width=1, selectmode='extended', exportselection=False)
        self.listbox.grid(row=0, column=0, rowspan=2, sticky='nsew')
        ttk.Button(self, text='Add BOMs', command=self.add).grid(row=0, column=1, sticky='ew', padx=(5, 0))
        ttk.Button(self, text='Remove selected', command=self.remove).grid(row=1, column=1, sticky='ew', padx=(5, 0))
        self.listbox.bind('<Double-1>', self.open_selected)
        self._trace = variable.trace_add('write', self._update)
        self.bind('<Destroy>', self._destroyed, add='+')
        self._update()

    def _update(self, *_):
        self.listbox.delete(0, 'end')
        try:
            self.paths = bom_paths(self.variable.get())
            for path in self.paths:
                self.listbox.insert('end', f'{Path(path).name}  ({Path(path).parent})')
        except (OSError, ValueError, KeyError, TypeError):
            self.paths = []
            self.listbox.insert('end', 'BOM selection unavailable; add the original PDFs again.')

    def _set(self, paths):
        try:
            self.variable.set(prepare_bom(paths))
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror('Cannot add BOM PDFs', str(error), parent=self)

    def add(self):
        paths = filedialog.askopenfilenames(parent=self, title='Add electrical and mechanical BOM PDFs', filetypes=[('BOM PDFs', '*.pdf')])
        if paths:
            self._set([*self.paths, *paths])

    def remove(self):
        selected = set(self.listbox.curselection())
        if selected:
            self._set([path for index, path in enumerate(self.paths) if index not in selected])

    def open_selected(self, _event=None):
        from pdf_open_ui import open_pdf
        selected = self.listbox.curselection()
        if selected and selected[0] < len(self.paths):
            open_pdf(self.paths[selected[0]], self)

    def _destroyed(self, event):
        if event.widget is self:
            self.variable.trace_remove('write', self._trace)
