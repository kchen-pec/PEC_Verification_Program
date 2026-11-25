"""Review sources, installed occurrences and physical requirements in Verification."""

from copy import deepcopy
import json
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from comparison.panel_verification import (
    GATES,
    METRICS,
    add_device,
    add_requirement,
    attach_reference,
    evaluate_assessment,
    geometry_value,
    load_assessment,
    load_review_file,
    refresh_sources,
    review_coverage,
    review_device,
    review_scope,
    review_source,
    save_assessment,
    source_limits,
)
from drawing_preview import ZoomablePreview
from input.pdf_dimensions import PdfExtractionCancelled, extract_pdf_dimensions, file_digest
from input.pdf_folder_index import app_cache_root
from rendering.drawing import render_drawing_png
from utils.worker_queue import WorkerQueue


class PanelVerificationFrame(ttk.Frame):

    def __init__(self, master, owner):
        super().__init__(master, padding=10)
        self.owner = owner
        self.assessment = None
        self.previous = None
        self.outline_path = None
        self.reference_paths = []
        self.cache = {}
        self.busy = False
        self._preview_job = False
        self._preview_cache = {}
        self._closed = False
        self._cancel = threading.Event()
        self._events = WorkerQueue()
        self._rows = {}
        self._pending = {}
        self._tree_generation = 0
        self._selection_version = 0
        self._preview_pending = False
        self._pending_commit = None
        self.reviewer = os.environ.get('USERNAME', '')
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        self.summary = ttk.Label(
            self,
            text='Choose panel DXFs and import All Parts above, then choose the outline PDF here.',
            wraplength=1150,
        )
        self.summary.grid(row=0, column=0, sticky='ew')
        controls = ttk.Frame(self)
        controls.grid(row=1, column=0, sticky='ew', pady=6)
        for label, callback in (
            ('Choose outline PDF', self.choose_outline),
            ('Locate reference PDFs', self.locate_references),
            ('Build / recheck inventory', self.load),
            ('Load saved reviews', self.load_reviews),
            ('Save assessment', self.save),
            ('Cancel', self.cancel),
        ):
            ttk.Button(controls, text=label, command=callback).pack(
                side='left', padx=(0, 5)
            )
        self.note = ttk.Label(
            self,
            text='Every unclassified feature stays Needs review. Printed-value matches do not approve physical fit.',
            wraplength=1150,
        )
        self.note.grid(row=2, column=0, sticky='ew')
        body = ttk.Panedwindow(self, orient='horizontal')
        body.grid(row=3, column=0, sticky='nsew', pady=6)
        inventory = ttk.Frame(body)
        inventory.columnconfigure(0, weight=1)
        inventory.rowconfigure(0, weight=1)
        body.add(inventory, weight=2)
        self.table = ttk.Treeview(
            inventory,
            columns=('value', 'status', 'reason'),
            selectmode='extended',
        )
        for key, label, width in (
            ('#0', 'Source / device / native feature', 285),
            ('value', 'Actual / source value', 150),
            ('status', 'Result', 85),
            ('reason', 'Reason', 300),
        ):
            self.table.heading(key, text=label)
            self.table.column(key, width=width)
        self.table.grid(row=0, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(inventory, command=self.table.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.table.configure(yscrollcommand=scroll.set)
        horizontal = ttk.Scrollbar(
            inventory, orient='horizontal', command=self.table.xview
        )
        horizontal.grid(row=1, column=0, sticky='ew')
        self.table.configure(xscrollcommand=horizontal.set)
        self.table.bind('<<TreeviewOpen>>', self._expand)
        self.table.bind('<<TreeviewSelect>>', self.preview)
        previews = ttk.Frame(body)
        previews.columnconfigure(0, weight=1)
        previews.rowconfigure((1, 3), weight=1)
        body.add(previews, weight=1)
        ttk.Label(previews, text='Selected panel feature').grid(row=0, column=0)
        self.cad_preview = ZoomablePreview(previews)
        self.cad_preview.grid(row=1, column=0, sticky='nsew')
        ttk.Label(previews, text='Source PDF evidence').grid(row=2, column=0)
        self.pdf_preview = ZoomablePreview(previews)
        self.pdf_preview.grid(row=3, column=0, sticky='nsew')
        actions = ttk.Frame(self)
        actions.grid(row=4, column=0, sticky='ew')
        for index, (label, callback) in enumerate(
            (
                ('Review source / device', self.review_selected),
                ('Classify selected features', self.classify),
                ('Check selected features', self.requirement),
                ('Edit selected check', self.edit_requirement),
                ('Remove selected check', self.remove_requirement),
                ('Attach drawing to device', self.attach),
                ('Add missing installed device', self.add_missing_device),
                ('Review complete coverage', self.coverage),
            )
        ):
            ttk.Button(actions, text=label, command=callback).grid(
                row=index // 4,
                column=index % 4,
                sticky='w',
                padx=(0, 6),
                pady=2,
            )
        self._poll_id = self.after(80, self._poll)
        self.bind('<Destroy>', self._destroyed, add='+')

    def _guard(self, allow_preview=False):
        if (
            self.busy and not (allow_preview and self._preview_job)
        ) or self.owner.__dict__.get('comparison_running'):
            raise ValueError('Wait for the current check or cancel it first.')

    def _work(self, task, callback, *, preview=False):
        self._guard()
        self.busy = True
        self._preview_job = preview
        self._cancel = threading.Event()

        def run():
            try:
                result = task(
                    self._cancel,
                    lambda text: self._events.put(('progress', text)),
                )
                if self._cancel.is_set():
                    raise PdfExtractionCancelled()
                self._events.put(('done', result, callback))
            except PdfExtractionCancelled:
                self._events.put(('cancelled',))
            except Exception as error:
                self._events.put(('error', str(error)))

        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        try:
            for _ in range(64):
                try:
                    event = self._events.get_nowait()
                except queue.Empty:
                    break
                if event[0] == 'progress':
                    self.note.configure(text=event[1])
                    continue
                self.busy = False
                self._preview_job = False
                try:
                    self._finish_event(event)
                except Exception as error:
                    # A failing callback must not leave the window stuck busy.
                    self.busy = False
                    self._pending_commit = None
                    self._preview_pending = False
                    self.note.configure(text='Needs review: ' + str(error))
                    messagebox.showerror(
                        'Whole panel verification', str(error), parent=self
                    )
        finally:
            if not self._closed:
                self._poll_id = self.after(80, self._poll)

    def _finish_event(self, event):
        if event[0] == 'done':
            event[2](event[1])
        elif event[0] == 'error':
            if self.assessment is not None:
                current = evaluate_assessment(self.assessment)
                self.summary.configure(
                    text='Whole panel: '
                    + current['status']
                    + ' | Recheck source/review details below.'
                )
            self.note.configure(text='Needs review: ' + event[1])
            messagebox.showerror(
                'Whole panel verification', event[1], parent=self
            )
        else:
            self.note.configure(
                text='Canceled; no incomplete result was published. Completed extraction cache remains available.'
            )
        if self._pending_commit is not None:
            pending, self._pending_commit = self._pending_commit, None
            pending()
        elif self._preview_pending:
            self._preview_pending = False
            self.preview()

    def _destroyed(self, event):
        if event.widget is self:
            self._closed = True
            self._cancel.set()
            self._tree_generation += 1
            self.after_cancel(self._poll_id)

    def cancel(self):
        self._pending_commit = None
        if self.busy:
            self._cancel.set()
            self._selection_version += 1
            self._preview_pending = False
            self.note.configure(
                text='Cancel requested. The current native parser call may finish before the worker stops.'
            )

    def choose_outline(self):
        try:
            self._guard()
            path = filedialog.askopenfilename(
                parent=self,
                title='Choose the project material list / outline',
                filetypes=[('PDF', '*.pdf')],
            )
            if path:
                self.outline_path = path
                self.note.configure(
                    text='Outline selected: '
                    + path
                    + '. Build / recheck inventory to validate it.'
                )
        except ValueError as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def locate_references(self):
        try:
            self._guard()
            paths = filedialog.askopenfilenames(
                parent=self,
                title='Locate local copies of linked PDFs (matched by contents)',
                filetypes=[('PDF', '*.pdf')],
            )
            self.reference_paths = list(
                dict.fromkeys([*self.reference_paths, *paths])
            )
            if paths:
                self.load()
        except ValueError as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def _context(self):
        return (
            tuple(str(p) for p in self.owner._selected_panel_paths()),
            str(self.outline_path or ''),
            str(self.owner.__dict__.get('verification_report_path') or ''),
        )

    def load(self):
        try:
            context = self._context()
            panels, outline, report = context
            if not panels or not outline or not report:
                raise ValueError(
                    'Choose panel DXFs and import All Parts above; choose the outline PDF here.'
                )
            previous = deepcopy(self.assessment or self.previous)
            paths = list(self.reference_paths)
            paths += [
                r['path']
                for r in self.owner.__dict__.get('results', [])
                if not r.get('error')
                and Path(r['path']).suffix.lower() == '.pdf'
            ]
            self.cache.update(
                self.owner.__dict__.get('_verification_native_panels', {})
            )

            def finished(data):
                if context != self._context():
                    self.note.configure(
                        text='Selected inputs changed. Rebuild the inventory for the current inputs.'
                    )
                    return
                self.assessment = data
                self.previous = None
                self._loaded_context = context
                self.refresh()

            self._work(
                lambda cancel, progress: load_assessment(
                    panels,
                    outline,
                    report,
                    reference_paths=paths,
                    previous=previous,
                    cache=self.cache,
                    cancel_event=cancel,
                    progress=progress,
                ),
                finished,
            )
            self.note.configure(
                text='Validating sources and building the complete native feature inventory...'
            )
        except ValueError as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def _ready(self):
        self._guard(allow_preview=True)
        if self.assessment is None or self._loaded_context != self._context():
            raise ValueError(
                'Build the inventory for the current selected inputs first.'
            )

    def _selection(self, kind):
        return [
            self._rows[i][1]
            for i in self.table.selection()
            if i in self._rows and self._rows[i][0] == kind
        ]

    def refresh(self):
        opened = set()

        def remember(parent=''):
            for row in self.table.get_children(parent):
                if self.table.item(row, 'open'):
                    opened.add(self.table.item(row, 'text'))
                remember(row)

        remember()
        self._restore_selection = {
            self._rows[i] for i in self.table.selection() if i in self._rows
        }
        self._tree_generation += 1
        self._rows.clear()
        self._pending.clear()
        self.table.delete(*self.table.get_children())
        data = evaluate_assessment(self.assessment)
        self.summary.configure(
            text='Whole panel: '
            + data['status']
            + ' | '
            + ' | '.join(
                name.title() + ': ' + data['gates'][name]['status']
                for name in GATES
            )
        )
        self.note.configure(
            text=f'{len(data["features"])} native features/dimensions; {len(data["devices"])} source/assembly rows; {len(data["requirements"])} reviewed checks. Expand groups to review unresolved items.'
        )
        sources = self.table.insert(
            '',
            'end',
            text='1. Sources, project, revision and sheets',
            open=True,
        )
        for key, item in data['sources'].items():
            status = (
                'PASS' if item['current'] and item.get('review') else 'REVIEW'
            )
            row = self.table.insert(
                sources,
                'end',
                text=item['kind']
                + ': '
                + Path(item.get('original_path') or item['path']).name,
                values=(
                    key[:12],
                    status,
                    item['error']
                    or item.get('review', {}).get(
                        'revision', 'Revision/applicability not reviewed'
                    ),
                ),
            )
            self._rows[row] = ('source', key)
            if ('source', key) in self._restore_selection:
                self.table.selection_add(row)
        devices = self.table.insert(
            '',
            'end',
            text='2. Installed devices, exact variants and occurrences',
            open=True,
        )
        for key, item in data['devices'].items():
            b = item['bom']
            row = self.table.insert(
                devices,
                'end',
                text=', '.join(item['outline_tags'])
                + ' '
                + b.get('part_number', '')
                + ' '
                + b.get('description', key)
                + ' [Qty '
                + str(b.get('quantity') or '?')
                + ']',
                values=(
                    item.get('model') or b.get('manufacturer_info', ''),
                    'PASS' if item.get('review') else 'REVIEW',
                    item['scope'],
                ),
            )
            self._rows[row] = ('device', key)
            if ('device', key) in self._restore_selection:
                self.table.selection_add(row)
        feature_title = '3. Whole-panel native inventory and ownership'
        features = self.table.insert(
            '', 'end', text=feature_title, open=feature_title in opened
        )
        groups = {}
        for key, item in data['features'].items():
            label = (
                Path(data['sources'][item['source_id']]['path']).name
                + ' ['
                + item['source_id'][:8]
                + '] / '
                + item['layout']
                + ' / '
                + item['kind']
            )
            if label not in groups:
                group = self.table.insert(
                    features, 'end', text=label, open=label in opened
                )
                groups[label] = group
                self._pending[group] = []
                self.table.insert(
                    group, 'end', text='Expand to inspect native features'
                )
            self._pending[groups[label]].append(key)
        checks = self.table.insert(
            '',
            'end',
            text='4. Source requirements and physical results',
            open=True,
        )
        for key, item in data['requirements'].items():
            result = data['checks'][key]
            expected = (
                item.get('expected')
                if item['metric'] in {'count', 'thread'}
                else item.get('points')
                if item['metric'] == 'pattern'
                else [item.get('lower'), item.get('upper')]
            )
            row = self.table.insert(
                checks,
                'end',
                text=item['occurrence']
                + ': '
                + item['gate']
                + ' / '
                + item['metric'],
                values=(
                    f'{result["actual"]} vs {expected} {item["unit"]}',
                    result['status'],
                    result['reason'] + ' | Fit: ' + result['fit_status'],
                ),
            )
            self._rows[row] = ('requirement', key)
            if ('requirement', key) in self._restore_selection:
                self.table.selection_add(row)
        for label, group in groups.items():
            if label in opened:
                self._expand(group=group)

    def _expand(self, _event=None, group=None):
        group = group or self.table.focus()
        keys = self._pending.pop(group, None)
        if keys is None:
            return
        self.table.delete(*self.table.get_children(group))
        generation = self._tree_generation

        def chunk(start=0):
            if self._closed or generation != self._tree_generation:
                return
            for key in keys[start : start + 150]:
                item = self.assessment['features'][key]
                e = item['entity']
                diameter = geometry_value(item, 'diameter')
                text = (
                    'Diameter ' + format(diameter, '.10g')
                    if diameter is not None
                    else e.get('display_value')
                    or e.get('raw_text')
                    or e.get('thread')
                    or item['kind']
                )
                row = self.table.insert(
                    group,
                    'end',
                    text=item['handle'] + ' ' + text,
                    values=(
                        str(e.get('measurement', '')) + ' ' + item['unit']
                        if item['kind'] == 'DIMENSION'
                        else text + ' ' + item['unit'],
                        'REVIEW' if item['scope'] == 'unresolved' else 'SCOPED',
                        item['scope'],
                    ),
                )
                self._rows[row] = ('feature', key)
                if ('feature', key) in self._restore_selection:
                    self.table.selection_add(row)
            if start + 150 < len(keys):
                self.after(1, lambda: chunk(start + 150))

        chunk()

    def _form(self, title, fields, apply):
        self._ready()
        window = tk.Toplevel(self)
        window.title(title)
        window.transient(self.winfo_toplevel())
        window.columnconfigure(1, weight=1)
        values = {}
        for row, (key, label, value, options) in enumerate(fields):
            ttk.Label(window, text=label).grid(
                row=row, column=0, sticky='w', padx=8, pady=3
            )
            variable = tk.StringVar(window, value=str(value))
            values[key] = variable
            widget = (
                ttk.Combobox(
                    window,
                    textvariable=variable,
                    values=options,
                    state='readonly',
                    width=55,
                )
                if options
                else ttk.Entry(window, textvariable=variable, width=60)
            )
            widget.grid(row=row, column=1, sticky='ew', padx=8, pady=3)

        def commit():
            try:
                self._ready()
                data = {
                    key: value.get().strip() for key, value in values.items()
                }
                working = deepcopy(self.assessment)
                context = self._context()

                def task(cancel, progress):
                    apply(working, data)
                    refresh_sources(working, cancel_event=cancel)
                    return evaluate_assessment(working)

                def finished(result):
                    if window.winfo_exists() and context == self._context():
                        self.assessment = result
                        self.reviewer = data.get('reviewer', self.reviewer)
                        self.refresh()
                        window.destroy()
                    elif context != self._context():
                        self.note.configure(
                            text='Selected inputs changed; rebuild the current inventory before applying reviews.'
                        )

                def start():
                    if window.winfo_exists():
                        self._work(task, finished)

                if self.busy and self._preview_job:
                    self._pending_commit = start
                    self._cancel.set()
                else:
                    start()
            except (ValueError, KeyError, OSError, RuntimeError) as error:
                messagebox.showerror(title, str(error), parent=window)

        buttons = ttk.Frame(window)
        buttons.grid(
            row=len(fields), column=0, columnspan=2, sticky='ew', padx=8, pady=8
        )
        ttk.Button(buttons, text='Save reviewed decision', command=commit).pack(
            side='right'
        )
        ttk.Button(buttons, text='Cancel', command=window.destroy).pack(
            side='right', padx=8
        )
        return window, values, buttons

    def _review_fields(self):
        return [
            ('reviewer', 'Reviewer', self.reviewer, None),
            ('note', 'Evidence / review reason', '', None),
        ]

    def review_selected(self):
        try:
            self._ready()
            selected = self._selection('source')
            if selected:
                key = selected[0]
                source = self.assessment['sources'][key]
                old = source['review']
                fields = [
                    (
                        'project',
                        'Project / panel identity',
                        old.get('project', ''),
                        None,
                    ),
                    (
                        'revision',
                        'Drawing number and revision',
                        old.get('revision', ''),
                        None,
                    ),
                    (
                        'sheets',
                        'Reviewed sheets/pages and coverage',
                        old.get('sheets', ''),
                        None,
                    ),
                    (
                        'unit',
                        'CAD units (only if unspecified)',
                        old.get('unit') or 'From DXF',
                        ['From DXF', 'inch', 'mm', 'cm', 'foot', 'm'],
                    ),
                ]
                self._form(
                    'Review source identity and coverage',
                    fields + self._review_fields(),
                    lambda state, v: review_source(
                        state,
                        key,
                        **dict(
                            v,
                            unit=None if v['unit'] == 'From DXF' else v['unit'],
                        ),
                    ),
                )
                return
            selected = self._selection('device')
            if not selected:
                raise ValueError('Select a source or installed device row.')
            key = selected[0]
            device = self.assessment['devices'][key]
            references = self._source_choices(device['references'])
            tags = device.get('outline_tags', [])
            quantity = str(device['bom'].get('quantity', ''))
            names = (
                tags
                if quantity.isdigit() and len(tags) == int(quantity)
                else []
            )
            if device.get('kind') == 'panel_assembly':
                names = ['Panel']
            fields = [
                (
                    'scope',
                    'Panel scope',
                    device['scope']
                    if device['scope'] != 'unresolved'
                    else 'required',
                    ['required', 'excluded'],
                ),
                (
                    'model',
                    'Exact manufacturer / variant',
                    device.get('model')
                    or device['bom'].get('manufacturer_info', ''),
                    None,
                ),
                (
                    'outline_tag',
                    'Outline/device tag',
                    device.get('outline_tag')
                    or ', '.join(device['outline_tags']),
                    None,
                ),
                (
                    'occurrences',
                    'Installed names, separated by semicolons',
                    '; '.join(device.get('occurrences') or names),
                    None,
                ),
                (
                    'reference_id',
                    'Exact model reference PDF',
                    next(
                        (
                            label
                            for label, k in references.items()
                            if k == device.get('reference_id')
                        ),
                        next(iter(references), ''),
                    ),
                    list(references),
                ),
                (
                    'identity_page',
                    'PDF identity page (one based)',
                    device.get('identity_page') or 1,
                    None,
                ),
            ]
            fields.append(
                (
                    'outline_page',
                    'Outline tag/model evidence page',
                    device.get('outline_page') or 1,
                    None,
                )
            )
            if device.get('source_conflicts'):
                fields.append(
                    (
                        'conflicts_resolved',
                        'Recorded model conflicts resolved',
                        'yes' if device.get('conflicts_resolved') else 'no',
                        ['no', 'yes'],
                    )
                )

            def apply(state, v):
                review_device(
                    state,
                    key,
                    **dict(
                        v,
                        occurrences=[
                            i.strip()
                            for i in v['occurrences'].split(';')
                            if i.strip()
                        ],
                        reference_id=references.get(v['reference_id'], ''),
                        identity_page=int(v['identity_page']),
                        identity_bbox=None,
                        outline_page=int(v['outline_page']),
                        conflicts_resolved=v.get('conflicts_resolved') == 'yes',
                    ),
                )

            window, _, _ = self._form(
                'Confirm exact device and installed occurrences',
                fields + self._review_fields(),
                apply,
            )
            if device.get('source_conflicts'):
                ttk.Label(
                    window,
                    text='Recorded conflicts: '
                    + '\n'.join(map(str, device['source_conflicts'])),
                    wraplength=780,
                ).grid(
                    row=len(fields) + 3, column=0, columnspan=2, padx=8, pady=8
                )
        except (ValueError, KeyError) as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def _source_choices(self, ids=None):
        return {
            Path(s.get('original_path') or s['path']).name
            + ' ['
            + key[:12]
            + ']': key
            for key, s in self.assessment['sources'].items()
            if s['kind'] in {'reference', 'outline'}
            and (ids is None or key in ids)
        }

    def classify(self):
        try:
            self._ready()
            ids = self._selection('feature')
            if not ids:
                raise ValueError(
                    'Select native features; Ctrl/Shift selects several.'
                )
            self._form(
                'Classify selected native features',
                [
                    (
                        'scope',
                        'Scope',
                        'physical',
                        ['physical', 'reference', 'excluded'],
                    )
                ]
                + self._review_fields(),
                lambda state, v: review_scope(state, ids, **v),
            )
        except ValueError as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def requirement(self, existing=None):
        try:
            self._ready()
            r = deepcopy(existing or {})
            ids = r.get('feature_ids') or self._selection('feature')
            if not ids:
                raise ValueError(
                    'Select the actual physical features for this installed pattern.'
                )
            devices = {
                d['bom'].get('description', key) + ' [' + key[:18] + ']': key
                for key, d in self.assessment['devices'].items()
                if d['scope'] == 'required' and d['review']
            }
            if not devices:
                raise ValueError(
                    'Review the exact device and its occurrence names first.'
                )
            references = self._source_choices()
            fields = [
                (
                    'device',
                    'Installed device',
                    next(
                        (
                            k
                            for k, v in devices.items()
                            if v == r.get('device_id')
                        ),
                        next(iter(devices)),
                    ),
                    list(devices),
                ),
                (
                    'occurrence',
                    'Installed occurrence name',
                    r.get('occurrence', ''),
                    None,
                ),
                (
                    'gate',
                    'Check category',
                    r.get('gate', 'geometry'),
                    list(GATES[2:6]),
                ),
                (
                    'metric',
                    'Measurement (x/y are feature centers)',
                    r.get('metric', 'diameter'),
                    list(METRICS),
                ),
                (
                    'source',
                    'Applicable source PDF',
                    next(
                        (
                            k
                            for k, v in references.items()
                            if v == r.get('source_id')
                        ),
                        next(iter(references), ''),
                    ),
                    list(references),
                ),
                ('page', 'Source PDF page (one based)', r.get('page', 1), None),
                (
                    'bbox',
                    'Source area (optional x0,y0,x1,y1)',
                    ','.join(map(str, r.get('bbox') or [])),
                    None,
                ),
                (
                    'unit',
                    'Requirement units',
                    r.get('unit') or 'Confirm units',
                    [
                        'Confirm units',
                        'inch',
                        'mm',
                        'cm',
                        'foot',
                        'm',
                        'count',
                        'thread',
                    ],
                ),
                (
                    'lower',
                    'Source lower limit (blank if no lower bound)',
                    r.get('lower', ''),
                    None,
                ),
                (
                    'upper',
                    'Source upper limit (blank if no upper bound)',
                    r.get('upper', ''),
                    None,
                ),
                (
                    'limits_confirmed',
                    'Source acceptance limits explicitly confirmed',
                    'yes' if r.get('limits_confirmed') else 'no',
                    ['no', 'yes'],
                ),
                (
                    'expected',
                    'Count or exact thread',
                    r.get('expected', ''),
                    None,
                ),
                (
                    'required_quantity',
                    'Source thread-hole quantity',
                    r.get('required_quantity', ''),
                    None,
                ),
                (
                    'points',
                    'All source hole centers: x,y; x,y; ...',
                    '; '.join(
                        ','.join(map(str, p)) for p in r.get('points', [])
                    ),
                    None,
                ),
                (
                    'position_tolerance',
                    'Source radial center tolerance',
                    r.get('position_tolerance', 0),
                    None,
                ),
                (
                    'origin',
                    'CAD datum x,y (native drawing units)',
                    ','.join(map(str, r.get('origin', [0, 0]))),
                    None,
                ),
                (
                    'rotation',
                    'Documented CAD orientation (degrees)',
                    r.get('rotation', 0),
                    None,
                ),
                (
                    'mirror',
                    'Documented front/back mirror',
                    'yes' if r.get('mirror') else 'no',
                    ['no', 'yes'],
                ),
                (
                    'fabrication_minus',
                    'Documented fabrication minus tolerance',
                    r.get('fabrication_minus', '')
                    if r.get('fabrication_minus') is not None
                    else '',
                    None,
                ),
                (
                    'fabrication_plus',
                    'Documented fabrication plus tolerance',
                    r.get('fabrication_plus', '')
                    if r.get('fabrication_plus') is not None
                    else '',
                    None,
                ),
                (
                    'actual',
                    'Inspected thickness / clearance (source units)',
                    r.get('actual', ''),
                    None,
                ),
            ]
            draft_reading = deepcopy(r.get('source_reading'))

            def apply(state, v):
                metric = v['metric']
                new = dict(
                    r,
                    feature_ids=ids,
                    device_id=devices[v['device']],
                    occurrence=v['occurrence'],
                    gate=v['gate'],
                    metric=metric,
                    source_id=references[v['source']],
                    page=int(v['page']),
                    bbox=[float(a) for a in v['bbox'].split(',')]
                    if v['bbox']
                    else None,
                    unit=v['unit'],
                    origin=[float(a) for a in v['origin'].split(',')],
                    rotation=float(v['rotation']),
                    mirror=v['mirror'] == 'yes',
                    limits_confirmed=v['limits_confirmed'] == 'yes',
                )
                if (
                    draft_reading
                    and draft_reading['source_id'] == new['source_id']
                ):
                    new['source_reading'] = deepcopy(draft_reading)
                else:
                    new.pop('source_reading', None)
                for key in (
                    'lower',
                    'upper',
                    'fabrication_minus',
                    'fabrication_plus',
                    'actual',
                    'position_tolerance',
                ):
                    new[key] = float(v[key]) if v[key] else None
                new['points'] = [
                    [float(a) for a in pair.split(',')]
                    for pair in v['points'].split(';')
                    if pair.strip()
                ]
                new['expected'] = (
                    int(v['expected']) if metric == 'count' else v['expected']
                )
                new['required_quantity'] = (
                    int(v['required_quantity'])
                    if v['required_quantity']
                    else None
                )
                add_requirement(
                    state, new, reviewer=v['reviewer'], note=v['note']
                )

            window, values, buttons = self._form(
                'Review source requirement and feature ownership',
                fields + self._review_fields(),
                apply,
            )
            ttk.Label(
                window,
                text='Use native main-panel entities. A dimension label is evidence, not a physical contour. Datum, orientation and source limits require review.',
                wraplength=750,
            ).grid(row=len(fields) + 3, column=0, columnspan=2, padx=8)

            def area_dialog():
                try:
                    self._ready()
                    source = self.assessment['sources'][
                        references[values['source'].get()]
                    ]
                    from mounting_area_ui import MountingAreaDialog

                    page = int(values['page'].get())
                    area = (
                        dict(
                            page=page,
                            bbox=[
                                float(a)
                                for a in values['bbox'].get().split(',')
                            ],
                            unit=values['unit'].get()
                            if values['unit'].get() in {'inch', 'mm'}
                            else None,
                        )
                        if values['bbox'].get()
                        else None
                    )

                    def selected(area):
                        if area:
                            values['page'].set(str(area['page']))
                            values['bbox'].set(','.join(map(str, area['bbox'])))
                            if area.get('unit'):
                                values['unit'].set(area['unit'])

                    MountingAreaDialog(
                        window,
                        dict(
                            path=source['path'],
                            part=dict(
                                part_number='Selected reference',
                                selected_pages=[page],
                                page_count=source['page_count'],
                            ),
                        ),
                        area,
                        selected,
                    )
                except (ValueError, KeyError) as error:
                    messagebox.showerror(
                        'Mounting area', str(error), parent=window
                    )

            def read_area():
                try:
                    source = self.assessment['sources'][
                        references[values['source'].get()]
                    ]
                    page = int(values['page'].get())
                    area = (
                        dict(
                            page=page,
                            bbox=[
                                float(a)
                                for a in values['bbox'].get().split(',')
                            ],
                            unit=values['unit'].get()
                            if values['unit'].get() in {'inch', 'mm'}
                            else None,
                        )
                        if values['bbox'].get()
                        else None
                    )
                    setting = self.owner.__dict__.get('read_scanned_pdfs')
                    mode = (
                        'auto'
                        if setting is not None and setting.get()
                        else 'cached'
                    )

                    def filled(part):
                        if not window.winfo_exists():
                            return
                        candidates = [
                            c
                            for c in part.get('unresolved_dimensions', [])
                            + part.get('measurements', [])
                            + part.get('thread_callouts', [])
                            if c.get('source', {}).get('page') == page
                        ]
                        picker = tk.Toplevel(window)
                        picker.title(
                            'Choose source reading (still requires review)'
                        )
                        choices = {
                            str(i + 1)
                            + ': '
                            + c.get('display_value', str(c.get('value')))
                            + ' / '
                            + str(c.get('unit')): c
                            for i, c in enumerate(candidates)
                        }
                        choice = tk.StringVar(
                            picker,
                            value=next(
                                iter(choices),
                                'No readable values; review the source manually',
                            ),
                        )
                        ttk.Combobox(
                            picker,
                            textvariable=choice,
                            values=list(choices),
                            state='readonly',
                            width=75,
                        ).pack(padx=8, pady=8)

                        def use():
                            nonlocal draft_reading
                            candidate = choices.get(choice.get())
                            if candidate:
                                draft_reading = dict(
                                    source_id=source['id'],
                                    extraction_id=part.get('extraction_id'),
                                    candidate=deepcopy(candidate),
                                )
                                limits = source_limits(candidate)
                                values['limits_confirmed'].set('no')
                                if candidate.get('unit'):
                                    values['unit'].set(candidate['unit'])
                                values['lower'].set(
                                    str(limits[0]) if limits else ''
                                )
                                values['upper'].set(
                                    str(limits[1]) if limits else ''
                                )
                                if candidate.get('category') == 'diameter':
                                    values['metric'].set('diameter')
                                if candidate.get('thread'):
                                    values['metric'].set('thread')
                                    values['unit'].set('thread')
                                    values['expected'].set(candidate['thread'])
                                    if (
                                        candidate.get('explicit_quantity')
                                        or candidate.get('quantity', 1) > 1
                                    ):
                                        values['required_quantity'].set(
                                            str(candidate['quantity'])
                                        )
                                values['page'].set(
                                    str(
                                        candidate.get('source', {}).get(
                                            'page', page
                                        )
                                    )
                                )
                            picker.destroy()

                        ttk.Button(
                            picker, text='Use as draft requirement', command=use
                        ).pack(pady=8)

                    reviewed = next(
                        (
                            r['part']
                            for r in self.owner.__dict__.get('results', [])
                            if not r.get('error')
                            and r.get('part', {})
                            .get('source', {})
                            .get('sha256')
                            == source['id']
                            and r['part'].get('review_decisions')
                            and page in r['part'].get('selected_pages', [])
                            and r['part'].get('mounting_area') == area
                        ),
                        None,
                    )
                    if reviewed is not None:
                        filled(deepcopy(reviewed))
                    else:
                        self._work(
                            lambda cancel, progress: extract_pdf_dimensions(
                                source['path'],
                                'Panel reference',
                                pages=[page],
                                ocr_mode=mode,
                                mounting_area=area,
                                cancel_event=cancel,
                                cache_dir=app_cache_root()
                                / 'PanelPartVerification'
                                / 'pdf-cache',
                                ocr_progress=progress,
                            ),
                            filled,
                        )
                except (ValueError, KeyError) as error:
                    messagebox.showerror(
                        'Read mounting dimensions', str(error), parent=window
                    )

            ttk.Button(
                buttons, text='Choose PDF area', command=area_dialog
            ).pack(side='left')
            ttk.Button(
                buttons, text='Read source values', command=read_area
            ).pack(side='left', padx=5)
        except (ValueError, KeyError) as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def edit_requirement(self):
        ids = self._selection('requirement')
        if ids and self.assessment is not None:
            self.requirement(self.assessment['requirements'][ids[0]])

    def remove_requirement(self):
        try:
            self._ready()
            working = deepcopy(self.assessment)
            for key in self._selection('requirement'):
                working['history'].append(
                    {
                        'kind': 'requirement',
                        'id': key,
                        'previous': working['requirements'].pop(key),
                    }
                )

            def task(cancel, progress):
                refresh_sources(working, cancel_event=cancel)
                return evaluate_assessment(working)

            self._work(task, self._replace)
        except ValueError as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def attach(self):
        try:
            self._ready()
            ids = self._selection('device')
            if not ids:
                raise ValueError(
                    'Select the device row that this drawing supports.'
                )
            path = filedialog.askopenfilename(
                parent=self,
                title='Attach applicable engineering/manufacturer PDF',
                filetypes=[('PDF', '*.pdf')],
            )
            if path:
                copy = deepcopy(self.assessment)

                def task(cancel, progress):
                    attach_reference(copy, ids[0], path)
                    refresh_sources(copy, cancel_event=cancel)
                    return copy

                self._work(task, self._replace)
        except ValueError as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def _replace(self, data):
        if self._loaded_context != self._context():
            self.note.configure(
                text='Selected inputs changed; rebuild the current panel before applying its reviews.'
            )
            return
        self.assessment = data
        self.refresh()

    def add_missing_device(self):
        try:
            self._form(
                'Add a device printed in the outline',
                [
                    ('description', 'Printed description', '', None),
                    ('outline_tag', 'Outline / device tag', '', None),
                    ('quantity', 'Printed source quantity', '', None),
                ]
                + self._review_fields(),
                lambda state, v: add_device(
                    state, **dict(v, quantity=int(v['quantity']))
                ),
            )
        except ValueError as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def coverage(self):
        try:
            self._form(
                'Confirm complete sheet/page/instance coverage',
                self._review_fields(),
                lambda state, v: review_coverage(state, **v),
            )
        except ValueError as error:
            messagebox.showerror(
                'Whole panel verification', str(error), parent=self
            )

    def preview(self, _event=None):
        self._selection_version += 1
        version = self._selection_version
        if not self.assessment:
            return
        if self.busy:
            self._preview_pending = True
            return
        selected = self.table.selection()
        if not selected or selected[0] not in self._rows:
            return
        kind, key = self._rows[selected[0]]
        data = self.assessment
        cad = pdf = None
        if kind == 'feature':
            feature = data['features'][key]
            cad = (
                data['sources'][feature['source_id']]['path'],
                [feature['handle']],
            )
        elif kind == 'requirement':
            r = data['requirements'][key]
            features = [
                data['features'][k]
                for k in r['feature_ids']
                if k in data['features']
            ]
            if features:
                cad = (
                    data['sources'][features[0]['source_id']]['path'],
                    [f['handle'] for f in features],
                )
            if r['source_id'] in data['sources']:
                pdf = (
                    data['sources'][r['source_id']]['path'],
                    r['page'],
                    r.get('bbox'),
                )
        elif kind == 'source':
            if data['sources'][key]['kind'] == 'panel':
                cad = (data['sources'][key]['path'], [])
            else:
                pdf = (data['sources'][key]['path'], 1, None)
        elif kind == 'device':
            device = data['devices'][key]
            ref = device.get('reference_id')
            if ref in data['sources']:
                pdf = (
                    data['sources'][ref]['path'],
                    device.get('identity_page', 1),
                    device.get('identity_bbox'),
                )
        if cad is None and pdf is None:
            self.cad_preview.set_message('Current native feature unavailable')
            self.pdf_preview.set_message('Current source evidence unavailable')
            return

        def render(cancel, progress):
            for path in [a[0] for a in (cad, pdf) if a is not None]:
                source = next(
                    s for s in data['sources'].values() if s['path'] == path
                )
                try:
                    current = file_digest(path)
                except (OSError, ValueError, RuntimeError) as error:
                    source.update(current=False, error=str(error))
                    raise ValueError(
                        'Source unavailable; locate it before using its evidence.'
                    ) from error
                if current != source['id']:
                    source.update(
                        current=False,
                        error='Source changed; rebuild and review it.',
                    )
                    raise ValueError(
                        'Source changed; rebuild the inventory before using its evidence.'
                    )
            key = (
                repr(cad),
                repr(pdf),
                tuple(s['id'] for s in data['sources'].values()),
            )
            if key not in self._preview_cache:
                images = (
                    render_drawing_png(cad[0], highlight_handles=cad[1])
                    if cad
                    else None,
                    render_drawing_png(
                        pdf[0], page_number=pdf[1], highlight_bbox=pdf[2]
                    )
                    if pdf
                    else None,
                )
                if len(self._preview_cache) >= 16:
                    self._preview_cache.pop(next(iter(self._preview_cache)))
                self._preview_cache[key] = images
            return self._preview_cache[key]

        def displayed(images):
            if version != self._selection_version:
                return
            self.cad_preview.show_png(images[0]) if images[
                0
            ] else self.cad_preview.set_message(
                'Select a native feature or check'
            )
            self.pdf_preview.show_png(images[1]) if images[
                1
            ] else self.pdf_preview.set_message('Select a cited source/check')

        try:
            self._work(render, displayed, preview=True)
        except ValueError:
            self._preview_pending = True

    def save(self):
        try:
            self._ready()
            path = filedialog.asksaveasfilename(
                parent=self,
                title='Save whole-panel assessment',
                defaultextension='.json',
                filetypes=[('JSON', '*.json')],
            )
            if path:
                data = deepcopy(self.assessment)

                def saved(_):
                    self.assessment = data
                    self.refresh()
                    self.note.configure(
                        text='Assessment saved: '
                        + path
                        + ' | '
                        + data['status']
                    )

                self._work(
                    lambda cancel, progress: save_assessment(
                        data, path, cancel_event=cancel
                    ),
                    saved,
                )
        except ValueError as error:
            messagebox.showerror(
                'Save panel assessment', str(error), parent=self
            )

    def load_reviews(self):
        try:
            self._guard()
            path = filedialog.askopenfilename(
                parent=self,
                title='Load whole-panel review history',
                filetypes=[('JSON', '*.json')],
            )
            if path:
                self.previous = load_review_file(path)
                self.assessment = None
                # The old tree's rows point into the discarded assessment.
                self._tree_generation += 1
                self._rows.clear()
                self._pending.clear()
                self.table.delete(*self.table.get_children())
                panels = [
                    s['path']
                    for s in self.previous['sources'].values()
                    if s['kind'] == 'panel'
                ]
                self.outline_path = next(
                    s['path']
                    for s in self.previous['sources'].values()
                    if s['kind'] == 'outline'
                )
                report = next(
                    s['path']
                    for s in self.previous['sources'].values()
                    if s['kind'] == 'report'
                )
                self.owner.choose_panel(panels)
                self.owner.verification_report_path = Path(report)
                self.reference_paths = [
                    s['path']
                    for s in self.previous['sources'].values()
                    if s['kind'] == 'reference' and s.get('current')
                ]
                self.load()
        except (ValueError, OSError, StopIteration, KeyError) as error:
            messagebox.showerror('Load panel reviews', str(error), parent=self)

    def report(self):
        if self.assessment is None:
            return None
        self._ready()
        data = deepcopy(self.assessment)
        refresh_sources(data)
        return evaluate_assessment(data)
