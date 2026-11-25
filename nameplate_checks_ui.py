"""Reusable nameplate reference checks, independent of part PDFs."""

import json
from copy import deepcopy
import queue
import threading
from pathlib import Path
from tkinter import Canvas, filedialog, messagebox, ttk

from comparison.nameplate_checks import NAMEPLATE_REFERENCE, find_nameplates
from input.dxf import extract_dxf
from input.pdf_dimensions import file_digest


class NameplateChecksFrame(ttk.Frame):

    def __init__(self, master, *, panel_path):
        super().__init__(master, padding=12)
        self.panel_path = panel_path
        self.drawing = None
        self.candidates = []
        self._candidate_cache = {}
        self._load_version = 0
        self._load_jobs = queue.Queue(maxsize=1)
        self._load_results = queue.Queue()
        self._closed = threading.Event()
        threading.Thread(target=self._load_worker, args=(self._load_jobs, self._load_results, self._closed), daemon=True).start()
        self._poll_id = self.after(60, self._poll_load)
        self.bind('<Destroy>', self._destroyed, add='+')
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        ttk.Label(
            self,
            text='Universal reference: hole diameter = 0.22 inch; hole rim to nearest side edge = 1/8 inch; hole center above bottom = plate height / 2.',
        ).grid(row=0, column=0, sticky='w')
        controls = ttk.Frame(self)
        controls.grid(row=1, column=0, sticky='ew', pady=8)
        ttk.Button(controls, text='Recalculate rule', command=self.load).pack(
            side='left'
        )
        ttk.Label(controls, text='Units (confirm if DXF is unitless):').pack(
            side='left', padx=8
        )
        self.units = ttk.Combobox(
            controls,
            state='readonly',
            values=('From DXF', 'inch', 'mm', 'cm', 'foot', 'm'),
            width=12,
        )
        self.units.current(0)
        self.units.pack(side='left')
        self.units.bind('<<ComboboxSelected>>', lambda event: self.calculate())
        ttk.Button(
            controls, text='Check selected outlines', command=self.select
        ).pack(side='left', padx=8)
        ttk.Button(
            controls, text='Save nameplate report', command=self.save
        ).pack(side='left')
        ttk.Button(controls, text='Geometry rules...', command=self.geometry_rules).pack(side='left', padx=8)
        ttk.Button(controls, text='Cancel loading', command=self.cancel_loading).pack(side='left')
        self.note = ttk.Label(
            self,
            text='Explicit nameplate labels/layers are checked on load. Select other rectangular outlines to identify them as nameplates. Ctrl-click selects multiple.',
        )
        self.note.grid(row=2, column=0, sticky='w')
        self.table = ttk.Treeview(
            self,
            columns=('plate', 'status', 'values'),
            show='headings',
            selectmode='extended',
        )
        for key, title, width in [
            ('plate', 'Layout / plate bounds', 280),
            ('status', 'Rule result', 110),
            ('values', 'Hole results (drawing units)', 650),
        ]:
            self.table.heading(key, text=title)
            self.table.column(key, width=width)
        self.table.grid(row=3, column=0, sticky='nsew', pady=8)
        scroll = ttk.Scrollbar(self, command=self.table.yview)
        scroll.grid(row=3, column=1, sticky='ns')
        self.table.configure(yscrollcommand=scroll.set)
        self.preview = Canvas(self, height=150, background='white')
        self.preview.grid(row=5, column=0, columnspan=2, sticky='ew')
        self.table.bind('<<TreeviewSelect>>', self.show_geometry)
        self.preview.bind('<Configure>', self.show_geometry)
        ttk.Label(
            self,
            text='Supports axis-aligned rectangular LINE/closed-polyline outlines and native CIRCLE holes. Blocks, rotated/curved outlines and PDFs require review. No manufacturing tolerance is applied (rounding allowance: 0.000001 inch).',
        ).grid(row=4, column=0, sticky='w')

    def load(self):
        self.load_path_async(self.panel_path())

    def geometry_rules(self):
        from geometry_rules_ui import GeometryRulesWindow
        GeometryRulesWindow(self)

    def cancel_loading(self):
        # shortcut: active native DXF parsing finishes in the worker; canceled results are discarded.
        self._load_version += 1
        self.note.configure(text='Loading canceled. Recalculate the rule to reload the current drawing.')

    def load_path_async(self, path):
        if not path:
            return
        self._load_version += 1
        self._load_previous = (getattr(self, 'path', None), getattr(self, 'digest', None), self.units.get(), self.candidates)
        self.drawing, self.candidates, self._candidate_cache = None, [], {}
        self.table.delete(*self.table.get_children())
        self.preview.delete('all')
        self.note.configure(text='Reading native geometry in the background...')
        try:
            self._load_jobs.get_nowait()
        except queue.Empty:
            pass
        self._load_jobs.put_nowait((self._load_version, str(path)))

    @staticmethod
    def _load_worker(jobs, results, closed):
        while not closed.is_set():
            try:
                version, path = jobs.get(timeout=.2)
            except queue.Empty:
                continue
            try:
                digest = file_digest(path)
                drawing = extract_dxf(path)
                candidates = find_nameplates(drawing)
                if file_digest(path) != digest:
                    raise ValueError('Drawing changed while reading; reload it.')
                results.put((version, path, digest, drawing, candidates, None))
            except Exception as error:
                results.put((version, path, None, None, [], str(error)))

    def _poll_load(self):
        try:
            while True:
                version, path, digest, drawing, candidates, error = self._load_results.get_nowait()
                if version != self._load_version or str(self.panel_path()) != path:
                    continue
                if error:
                    self.note.configure(text=f'Nameplate rule needs review: {error}')
                    continue
                self.path, self.digest, self.drawing = path, digest, drawing
                self.units.set('From DXF')
                old_path, old_digest, old_unit, old_candidates = self._load_previous
                if (path, digest) == (old_path, old_digest):
                    self.units.set(old_unit)
                    self.candidates = old_candidates
                self._candidate_cache = {'From DXF': candidates}
                self.calculate()
        except queue.Empty:
            pass
        if not self._closed.is_set():
            self._poll_id = self.after(60, self._poll_load)

    def _destroyed(self, event):
        if event.widget is self:
            self._closed.set()
            self.after_cancel(self._poll_id)

    def load_path(self, path):
        self._load_version += 1
        if not path:
            return
        try:
            digest = file_digest(path)
            if self.drawing is not None and (str(path), digest) == (
                getattr(self, 'path', None),
                getattr(self, 'digest', None),
            ):
                self.calculate()
                return
            drawing = extract_dxf(path)
            if file_digest(path) != digest:
                raise ValueError('Drawing changed while reading; reload it.')
            self.units.set('From DXF')
            self.candidates = []
            self._candidate_cache = {}
            self.path, self.digest, self.drawing = str(path), digest, drawing
            self.calculate()
        except Exception as error:
            self.drawing = None
            self.candidates = []
            self.table.delete(*self.table.get_children())
            self.note.configure(text=f'Nameplate rule needs review: {error}')
            messagebox.showerror('Nameplate check', str(error))

    def calculate(self):
        if self.drawing is None:
            return
        self.preview.delete('all')
        unit = self.units.get()
        selected = {
            (c['layout'], tuple(c['check']['bounds']))
            for c in self.candidates
            if c.get('selected_as_nameplate')
        }
        if unit not in self._candidate_cache:
            self._candidate_cache[unit] = find_nameplates(self.drawing, None if unit == 'From DXF' else unit)
        self.candidates = deepcopy(self._candidate_cache[unit])
        self.table.delete(*self.table.get_children())
        for index, candidate in enumerate(self.candidates):
            candidate['selected_as_nameplate'] = (
                candidate['identified']
                or (candidate['layout'], tuple(candidate['check']['bounds']))
                in selected
            )
            self.table.insert('', 'end', iid=str(index))
            self.show(index)
        self.note.configure(
            text=f'{self.path}: {sum(c["identified"] for c in self.candidates)} recognized nameplates; {len(self.candidates)} rectangular candidates. Select unlabeled nameplates to check. Coverage requires review for unsupported or missing outlines.'
        )

    def show(self, index):
        candidate = self.candidates[index]
        check = candidate['check']
        selected = candidate['selected_as_nameplate']
        values = '; '.join(
            f'{h["status"]}: diameter={h["diameter"]:.6g} (expected {h["expected_diameter"]:.6g}), rim={h["horizontal_rim_clearance"]:.6g} (expected {h["expected_horizontal_rim_clearance"]:.6g}), y={h["vertical_center"]:.6g}, expected y={h["expected_vertical_center"]:.6g}'
            for h in check['holes']
        )
        self.table.item(
            str(index),
            values=(
                f'{candidate["layout"]}: {candidate["label"] or check["bounds"]}',
                check['status'] if selected else 'NOT SELECTED',
                (values + ' | ' + check['reason'] + ' | Next: ' + check['next_action'])
                if selected
                else 'Select this outline if it is a nameplate.',
            ),
        )

    def show_geometry(self, _event=None):
        self.preview.delete('all')
        selected = self.table.selection()
        if not selected:
            return
        candidate = self.candidates[int(selected[0])]
        check = candidate['check']
        x0, y0, x1, y1 = check['bounds']
        scale = min(max(self.preview.winfo_width() - 40, 1) / (x1 - x0), 95 / (y1 - y0))
        def point(x, y):
            return 20 + (x - x0) * scale, 120 - (y - y0) * scale
        a, b = point(x0, y1), point(x1, y0)
        self.preview.create_rectangle(*a, *b, outline='#1261a0', width=3)
        for number, hole in enumerate(check['holes'], 1):
            x, y = point(hole['x'], hole['y'])
            r = hole['radius'] * scale
            self.preview.create_oval(x-r, y-r, x+r, y+r, outline='#9b6500' if check['status'] == 'REVIEW' else '#b00020' if hole['status'] == 'FAIL' else '#176b35', width=3)
            self.preview.create_text(x, y-12-r, text=str(number))
        self.preview.create_text(20, 138, anchor='w', text=f'Native DXF geometry | {candidate["layout"]} | {candidate["label"] or check["bounds"]} | {check["unit"]}')

    def select(self):
        for key in self.table.selection():
            self.candidates[int(key)]['selected_as_nameplate'] = True
            self.show(int(key))

    def save(self):
        if self.drawing is None:
            return
        path = filedialog.asksaveasfilename(
            defaultextension='.json', filetypes=[('JSON report', '*.json')]
        )
        if not path:
            return
        report = self.report()
        try:
            Path(path).write_text(
                json.dumps(report, indent=2), encoding='utf-8'
            )
        except OSError as error:
            messagebox.showerror('Save nameplate report', str(error))

    def report(self):
        if self.drawing is None:
            return None
        try:
            current = (
                Path(self.path) == Path(self.panel_path())
                and file_digest(self.path) == self.digest
            )
        except (OSError, TypeError):
            current = False
        checks = [
            c['check']['status']
            for c in self.candidates
            if c.get('selected_as_nameplate')
        ]
        return {
            'reference': NAMEPLATE_REFERENCE,
            'source': self.path,
            'sha256': self.digest,
            'unit_selection': self.units.get(),
            'coverage_status': 'REVIEW',
            'status': (
                'REVIEW'
                if not current or not checks
                else 'FAIL'
                if 'FAIL' in checks
                else 'REVIEW'
                if 'REVIEW' in checks
                else 'PASS'
            ),
            'source_current': current,
            'candidates': self.candidates if current else [],
        }
