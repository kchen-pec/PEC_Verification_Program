"""Review the complete BOM in one searchable cross-reference table."""

from copy import deepcopy
import csv
import json
import os
from pathlib import Path
import queue
import threading
import tempfile
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from comparison.component_cross_reference import cross_reference_components


class ComponentCrossReferenceWindow(tk.Toplevel):
    def __init__(self, parent, project, panel_path):
        super().__init__(parent)
        self.title('Component cross-reference: DXF / outline / BOM')
        self.geometry('1200x700')
        self.project = deepcopy(project)
        self.panel_path = panel_path
        self.drawings = {}
        self.report = None
        self.running = False
        self.events = queue.Queue()
        self.status = tk.StringVar(value='Add individual component DXFs named with the exact BOM part number, then run.')
        self.search = tk.StringVar()
        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', padx=8, pady=8)
        ttk.Button(toolbar, text='Add component DXFs', command=self._add).pack(side='left')
        self.run_button = ttk.Button(toolbar, text='Cross-reference everything', command=self._run)
        self.run_button.pack(side='left', padx=6)
        ttk.Button(toolbar, text='Export report', command=self._export).pack(side='left')
        ttk.Button(toolbar, text='Outline issues', command=self._outline_issues).pack(side='left', padx=6)
        ttk.Label(toolbar, text='Filter').pack(side='left', padx=8)
        ttk.Entry(toolbar, textvariable=self.search).pack(side='left', fill='x', expand=True)
        ttk.Label(self, textvariable=self.status, wraplength=1150).pack(fill='x', padx=8)
        frame = ttk.Frame(self)
        frame.pack(fill='both', expand=True, padx=8, pady=8)
        self.table = ttk.Treeview(frame, columns=('item', 'part', 'tag', 'outline', 'dxf', 'cutout', 'dimensions'), show='headings')
        for name, label in zip(self.table['columns'], ('BOM item', 'Part number', 'Device tag', 'Outline link', 'Panel DXF tag', 'Cutout placement', 'Part DXF dimensions')):
            self.table.heading(name, text=label)
            self.table.column(name, width=150, minwidth=80)
        scrollbar = ttk.Scrollbar(frame, command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.table.pack(fill='both', expand=True)
        self.details = tk.Text(self, height=9, wrap='word')
        self.details.pack(fill='x', padx=8, pady=8)
        self.table.bind('<<TreeviewSelect>>', self._selected)
        self.search.trace_add('write', lambda *_: self._populate())
        self.after(100, self._poll)

    def _add(self):
        if self.running:
            return
        numbers = {i['bom']['part_number'] for i in self.project['items']}
        paths = filedialog.askopenfilenames(parent=self, filetypes=[('Component DXFs', '*.dxf')])
        rejected = []
        for path in paths:
            number = Path(path).stem
            if number not in numbers:
                rejected.append(number)
            else:
                self.drawings[number] = path
        self.report = None
        self._populate()
        self.status.set(f'{len(self.drawings)} part DXFs selected. Run the cross-reference to refresh results.')
        if rejected:
            messagebox.showwarning('Unmapped drawings', 'Use the exact BOM part number as the DXF filename. Unmapped: ' + ', '.join(rejected), parent=self)

    def _run(self):
        if self.running:
            return
        self.running = True
        self.report = None
        self._populate()
        self.run_button.configure(state='disabled')
        self.status.set('Reading panel DXF and cross-referencing every BOM component…')
        drawings = dict(self.drawings)

        def worker():
            try:
                report = cross_reference_components(self.project, self.panel_path, drawings,
                    progress=lambda text: self.events.put(('progress', text)))
                self.events.put(('result', report))
            except Exception as error:
                self.events.put(('error', str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        if not self.winfo_exists():
            return  # closed: stop polling and release the window
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'progress':
                    self.status.set(value)
                    continue
                self.running = False
                self.run_button.configure(state='normal')
                if kind == 'error':
                    self.status.set(value)
                    messagebox.showerror('Cross-reference failed', value, parent=self)
                else:
                    self.report = value
                    self.status.set(f"{len(value['rows'])} component locations; {len(value['unresolved_outline_components'])} outline components need linking. " + value['note'])
                    self._populate()
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _values(self, row):
        return (row['bom']['item'], row['bom']['part_number'], row['device_tag'],
                ', '.join(s['np_tag'] for s in row['outline_links']) or 'REVIEW',
                row['dxf_tag_status'], row['cutout_status'], row['dimension_status'])

    def _populate(self):
        self.table.delete(*self.table.get_children())
        self.details.delete('1.0', 'end')
        query = self.search.get().casefold()
        for index, row in enumerate((self.report or {}).get('rows', [])):
            values = self._values(row)
            if query in (' '.join(map(str, values)) + ' ' + row['bom'].get('description', '')).casefold():
                self.table.insert('', 'end', iid=str(index), values=values)

    def _selected(self, _event):
        selected = self.table.selection()
        if selected and self.report:
            self.details.delete('1.0', 'end')
            self.details.insert('end', json.dumps(self.report['rows'][int(selected[0])], indent=2, ensure_ascii=False))

    def _outline_issues(self):
        if self.report:
            self.details.delete('1.0', 'end')
            self.details.insert('end', json.dumps(self.report['unresolved_outline_components'], indent=2, ensure_ascii=False))

    def _export(self):
        if not self.report:
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension='.json',
            filetypes=[('Full evidence JSON', '*.json'), ('Summary CSV', '*.csv')])
        if not path:
            return
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8-sig', newline='', dir=Path(path).parent, delete=False) as stream:
                temporary = stream.name
                if Path(path).suffix.lower() == '.csv':
                    writer = csv.writer(stream)
                    writer.writerow(self.table['columns'])
                    writer.writerows(self._values(row) for row in self.report['rows'])
                else:
                    json.dump(self.report, stream, indent=2, ensure_ascii=False)
            os.replace(temporary, path)
        except OSError as error:
            messagebox.showerror('Export failed', str(error), parent=self)
        finally:
            if temporary and Path(temporary).exists():
                Path(temporary).unlink()
