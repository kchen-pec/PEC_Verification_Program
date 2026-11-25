"""Review a specific BOM row with manufacturer, remarks and original source."""

import tkinter as tk
from tkinter import messagebox, ttk

from comparison.parts_view import bom_match_indexes, bom_source_text
from comparison.switch_links import bom_location_indexes
from input.bom_lookup import _manufacturer_parts


class BomMatchPicker(tk.Toplevel):
    def __init__(self, parent, project, description, on_select, *, tag=None):
        super().__init__(parent)
        self.title('Choose BOM match')
        self.geometry('1050x420')
        self.project, self.on_select = project, on_select
        self.description, self.tag = description, tag
        self.search = tk.StringVar(value=description)
        self.note = tk.StringVar()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        ttk.Label(self, text=f'Match for: {description}. Review the source before linking; dimensions and physical placement still need verification.',
                  wraplength=980).grid(row=0, column=0, sticky='w', padx=10, pady=8)
        controls = ttk.Frame(self)
        controls.grid(row=1, column=0, sticky='ew', padx=10)
        ttk.Label(controls, text='Search BOM').pack(side='left')
        ttk.Entry(controls, textvariable=self.search, width=45).pack(side='left', padx=6)
        ttk.Button(controls, text='Show all BOM items', command=lambda: self.search.set('')).pack(side='left')
        frame = ttk.Frame(self)
        frame.grid(row=2, column=0, sticky='nsew', padx=10, pady=8)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, show='headings', selectmode='browse',
                                 columns=('part', 'description', 'manufacturer', 'model', 'remarks', 'source'))
        for column, title, width in (
            ('part', 'Internal part / BOM item', 160), ('description', 'Description', 210),
            ('manufacturer', 'Manufacturer', 135), ('model', 'Manufacturer model', 195),
            ('remarks', 'Remarks / location', 175), ('source', 'BOM source / page', 240),
        ):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, minwidth=80)
        self.tree.grid(row=0, column=0, sticky='nsew')
        vertical = ttk.Scrollbar(frame, command=self.tree.yview)
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=self.tree.xview)
        horizontal.grid(row=1, column=0, sticky='ew')
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.count = tk.StringVar()
        ttk.Label(self, textvariable=self.count).grid(row=3, column=0, sticky='w', padx=10)
        footer = ttk.Frame(self)
        footer.grid(row=4, column=0, sticky='ew', padx=10, pady=10)
        footer.columnconfigure(1, weight=1)
        ttk.Label(footer, text='Evidence / review note').grid(row=0, column=0, padx=(0, 6))
        ttk.Entry(footer, textvariable=self.note).grid(row=0, column=1, sticky='ew')
        ttk.Button(footer, text='Link selected item', command=self._apply).grid(row=0, column=2, padx=6)
        ttk.Button(footer, text='Cancel', command=self.destroy).grid(row=0, column=3)
        self._trace = self.search.trace_add('write', lambda *_: self._populate())
        self.bind('<Destroy>', self._destroyed, add=True)
        self._populate()

    def _populate(self):
        self.tree.delete(*self.tree.get_children())
        query = self.search.get().strip()
        indexes = bom_location_indexes(self.project, self.tag) if self.tag and query == self.description.strip() else []
        if not indexes:
            indexes = bom_match_indexes(self.project, query) if query else list(range(len(self.project['items'])))
        if query and not indexes:
            terms = query.casefold().split()
            indexes = [i for i, item in enumerate(self.project['items'])
                       if all(term in (str(item['bom']) + ' ' + bom_source_text(self.project, item['bom'])).casefold() for term in terms)]
        for index in indexes:
            row = self.project['items'][index]['bom']
            brand, model = _manufacturer_parts(row.get('manufacturer_info', ''))
            self.tree.insert('', 'end', iid=str(index), values=(
                f"{row['part_number']} / {row['item']}", row['description'], brand, model,
                row.get('remarks') or row.get('location', ''), bom_source_text(self.project, row)))
        self.count.set(f'{len(indexes)} matches. Select a row and enter the evidence for the link.' if indexes
                       else 'No matching BOM item. Show all BOM items, change the search, or add the missing BOM.')

    def _apply(self):
        selected = self.tree.selection()
        if not selected or not self.note.get().strip():
            messagebox.showerror('BOM match', 'Select a BOM item and enter the evidence for this match.', parent=self)
            return
        try:
            self.on_select(int(selected[0]), self.note.get().strip())
        except (ValueError, OSError) as error:
            messagebox.showerror('BOM match', str(error), parent=self)
            return
        self.destroy()

    def _destroyed(self, event):
        if event.widget is self:
            self.search.trace_remove('write', self._trace)
