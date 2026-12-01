"""Edit, save and apply one portable geometry rule to selected native outlines."""

import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from comparison.geometry_rules import DEFAULT_RULE, check_geometry, validate_rule
from output.serialization import save_progress


class GeometryRulesWindow(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.owner = parent
        self.title('Reusable cutout and mounting rules')
        self.geometry('900x550')
        self.columnconfigure(1, weight=1)
        self.rowconfigure(8, weight=1)
        self.fields = {}
        for row, (key, label) in enumerate([
            ('name', 'Rule name'), ('diameter_inch', 'Hole / circular cutout diameter (inch)'),
            ('minimum_clearance_inch', 'Minimum hole rim to any edge (inch)'),
            ('spacing_inch', 'Two-hole center distance (inch; blank skips)'),
            ('hole_count', 'Required hole count'), ('tolerance_inch', 'Allowed dimensional tolerance (inch)'),
        ]):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky='w', padx=8, pady=3)
            value = tk.StringVar(value='' if DEFAULT_RULE[key] is None else str(DEFAULT_RULE[key]))
            ttk.Entry(self, textvariable=value).grid(row=row, column=1, sticky='ew', padx=8)
            self.fields[key] = value
        controls = ttk.Frame(self)
        controls.grid(row=6, column=0, columnspan=2, sticky='w', padx=8, pady=8)
        for label, callback in [('Apply to selected outlines', self.apply), ('Load rule', self.load), ('Save rule', self.save)]:
            ttk.Button(controls, text=label, command=callback).pack(side='left', padx=4)
        ttk.Label(self, text='Select outlines in the Nameplate Rule table first. The universal nameplate rule stays unchanged.').grid(row=7, column=0, columnspan=2, sticky='w', padx=8)
        self.table = ttk.Treeview(self, columns=('plate', 'feature', 'actual', 'expected', 'status'), show='headings')
        for key in self.table['columns']:
            self.table.heading(key, text=key.title())
            self.table.column(key, width=140)
        self.table.grid(row=8, column=0, columnspan=2, sticky='nsew', padx=8)
        self.note = ttk.Label(self, text='Results require a current DXF source and reviewed outline ownership.', wraplength=850)
        self.note.grid(row=9, column=0, columnspan=2, sticky='ew', padx=8, pady=8)
        self.bind('<Return>', lambda _: self.apply())

    def rule(self):
        rule = {key: value.get().strip() for key, value in self.fields.items()}
        rule['hole_count'] = int(rule['hole_count'])
        for key in ('diameter_inch', 'minimum_clearance_inch', 'spacing_inch', 'tolerance_inch'):
            rule[key] = None if key == 'spacing_inch' and not rule[key] else float(rule[key])
        return validate_rule(rule)

    def apply(self):
        try:
            rule = self.rule()
            selected = self.owner.table.selection()
            report = self.owner.report()
            if not report or not report['source_current']:
                raise ValueError('Reload the current panel DXF before applying a rule.')
            if not selected:
                raise ValueError('Select the applicable outlines in the Nameplate Rule table first.')
            results = []
            for key in selected:
                candidate = self.owner.candidates[int(key)]
                result = check_geometry(candidate, rule)
                candidate['geometry_rule'] = result
                results.append((candidate, result))
            self.table.delete(*self.table.get_children())
            for candidate, result in results:
                plate = candidate['label'] or str(candidate['check']['bounds'])
                for row in result['checks'] or [{'feature': 'Geometry unresolved', 'actual': '', 'expected': '', 'status': 'REVIEW'}]:
                    self.table.insert('', 'end', values=(plate, row['feature'], row['actual'], row['expected'], row['status']))
            self.note.configure(text=' | '.join(dict.fromkeys(result['next_action'] for _, result in results)))
        except (ValueError, OSError) as error:
            messagebox.showerror('Geometry rule', str(error), parent=self)

    def load(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[('Geometry rule JSON', '*.json')])
        if not path:
            return
        try:
            rule = validate_rule(json.loads(Path(path).read_text(encoding='utf-8')))
            for key, value in rule.items():
                self.fields[key].set('' if value is None else str(value))
            self.table.delete(*self.table.get_children())
            self.note.configure(text='Rule loaded. Select outlines and apply it to calculate current results.')
        except (ValueError, OSError) as error:
            messagebox.showerror('Load geometry rule', str(error), parent=self)

    def save(self):
        try:
            rule = self.rule()
            path = filedialog.asksaveasfilename(parent=self, defaultextension='.json', filetypes=[('Geometry rule JSON', '*.json')])
            if path:
                save_progress(rule, path)
        except (ValueError, OSError) as error:
            messagebox.showerror('Save geometry rule', str(error), parent=self)
