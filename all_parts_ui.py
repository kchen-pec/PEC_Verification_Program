"""Complete project parts search using the same source-first collection workflow."""

from copy import deepcopy
from pathlib import Path
import queue
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from comparison.all_parts import (
    OUTLINE_LABEL,
    availability,
    export_parts_bundle,
    find_all_parts,
    import_parts_pdf,
    inspect_references,
    reference_candidates,
    reference_choices,
    review_status,
)
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from input.pdf_folder_index import default_index_directory
from input.search_folders import parse_search_folders
from comparison.pdf_choices import discovery_review
from comparison.all_parts_online import download_missing_pdfs
from pdf_open_ui import open_pdf
from utils.deferred_tree import DeferredTreeRows
from utils.worker_queue import WorkerQueue


class AllPartsWindow(tk.Toplevel):

    def __init__(
        self,
        owner,
        *,
        bom_path,
        roots,
        material_report=None,
        material_input=None,
    ):
        super().__init__(owner)
        self.owner = owner
        self.title('Outline parts & PDFs')
        self.geometry('1180x700')
        self.bom_path, self.roots = bom_path, list(roots)
        self.material_report = deepcopy(material_report)
        self.material_input = material_input
        self.parts_lists, self.result = [], None
        self.report_path, self.operation_ok = None, False
        self.running, self.closing = False, False
        self.events, self.cancel = WorkerQueue(), threading.Event()
        self.status = tk.StringVar(
            value='Find outline components, with NP parts first. Found PDFs are retained; only missing parts are searched.'
        )
        self.extra_label = tk.StringVar(
            value='No additional enclosure parts-list PDFs selected.'
        )
        bar = ttk.Frame(self, padding=8)
        bar.pack(fill='x')
        reports_bar = ttk.Frame(self, padding=(8, 0, 8, 8))
        reports_bar.pack(fill='x')
        self.add_button = ttk.Button(
            bar, text='Add enclosure parts lists', command=self._add
        )
        self.add_button.pack(side='left')
        self.clear_button = ttk.Button(
            bar, text='Clear added lists', command=self._clear
        )
        self.clear_button.pack(side='left', padx=4)
        self.search_button = ttk.Button(
            bar, text='Find outline parts & PDFs', command=self._search
        )
        self.search_button.pack(side='left', padx=4)
        self.online_button = ttk.Button(
            bar,
            text='Find exact PDFs online',
            command=self._online,
            state='disabled',
        )
        self.online_button.pack(side='left', padx=4)
        self.export_button = ttk.Button(
            reports_bar,
            text='Export list + PDFs ZIP',
            command=self._export,
            state='disabled',
        )
        self.export_button.pack(side='left', padx=4)
        self.pdf_button = ttk.Button(
            reports_bar,
            text='Export All Parts PDF',
            command=lambda: self._export(pdf=True),
            state='disabled',
        )
        self.pdf_button.pack(side='left', padx=4)
        self.open_report_button = ttk.Button(
            reports_bar,
            text='Open report',
            command=lambda: open_pdf(self.report_path, self),
            state='disabled',
        )
        self.open_report_button.pack(side='left', padx=4)
        self.cancel_button = ttk.Button(
            bar, text='Cancel', command=self._cancel_operation, state='disabled'
        )
        self.cancel_button.pack(side='left', padx=4)
        ttk.Label(
            self, textvariable=self.extra_label, wraplength=1100, padding=(8, 0)
        ).pack(fill='x')
        ttk.Label(
            self,
            text='Online lookup sends public supplier/model queries. Shared drawings remain references requiring review; no measurements are approved.',
            wraplength=1100,
            padding=8,
        ).pack(fill='x')
        frame = ttk.Frame(self, padding=8)
        frame.pack(fill='both', expand=True)
        columns = (
            'part',
            'model',
            'quantity',
            'origin',
            'availability',
            'review',
        )
        self.table = ttk.Treeview(frame, columns=columns, show='tree headings')
        self.deferred_pdfs = DeferredTreeRows(self.table)
        self.table.heading('#0', text='Description / reference PDF')
        self.table.column('#0', width=300)
        for name, label in zip(
            columns,
            (
                'Part number',
                'Supplier / model',
                'Qty',
                'Source list / page',
                'PDF status',
                'Review',
            ),
        ):
            self.table.heading(name, text=label)
            self.table.column(name, width=145 if name != 'quantity' else 45)
        scroll = ttk.Scrollbar(
            frame, orient='vertical', command=self.table.yview
        )
        horizontal = ttk.Scrollbar(
            frame, orient='horizontal', command=self.table.xview
        )
        self.table.configure(
            yscrollcommand=scroll.set, xscrollcommand=horizontal.set
        )
        self.table.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.table.bind('<Double-1>', self._open)
        self.table.bind('<Control-c>', self._copy)
        self.paths = {}
        ttk.Label(
            self, textvariable=self.status, wraplength=1100, padding=8
        ).pack(fill='x')
        self.protocol('WM_DELETE_WINDOW', self._close)

    def _add(self):
        paths = filedialog.askopenfilenames(
            parent=self,
            title='Add PDFs containing native PARTS LIST tables',
            filetypes=[('PDF', '*.pdf')],
        )
        if paths:
            self.parts_lists = list(dict.fromkeys([*self.parts_lists, *paths]))
            self.extra_label.set(
                '; '.join(Path(p).name for p in self.parts_lists)
            )

    def _clear(self):
        self.parts_lists = []
        self.extra_label.set(
            'No additional enclosure parts-list PDFs selected.'
        )

    def _search(self, *, report=False):
        if not (self.owner.project or {}).get('outline_organization'):
            self.status.set('Read the outline first, then find its parts and PDFs.')
            return
        self._start(
            'workflow' if report else 'search',
            dict(
                bom_path=self.bom_path,
                roots=self.roots,
                material_report=deepcopy(self.material_report),
                project=deepcopy(self.owner.project),
                material_input=self.material_input,
                parts_lists=list(self.parts_lists),
                report_title=(
                    f'{Path(self.material_input[0]).stem} - All Parts'
                    if self.material_input
                    else 'All Parts'
                ),
                outline_nodes=deepcopy(
                    (self.owner.project or {})
                    .get('outline_organization', {})
                    .get('tree', {})
                    .get('nodes', [])
                ),
            ),
        )

    def _online(self):
        if self.result:
            self._start(
                'online',
                dict(result=deepcopy(self.result), bom_path=self.bom_path or None),
            )

    def _export(self, *, pdf=False):
        if self.result:
            path = filedialog.asksaveasfilename(
                parent=self,
                title='Export parts list and available reference PDFs',
                defaultextension='.pdf' if pdf else '.zip',
                filetypes=[('Linked All Parts PDF', '*.pdf')]
                if pdf
                else [('ZIP bundle', '*.zip')],
            )
            if path:
                self._start(
                    'export', dict(result=deepcopy(self.result), target=path)
                )

    def _import(self):
        path = filedialog.askopenfilename(
            parent=self,
            title='Import an All Parts PDF report',
            filetypes=[('All Parts PDF', '*.pdf')],
        )
        if path:
            self._start('import', dict(path=path))

    def _start(self, kind, arguments):
        if self.running:
            return
        if self.owner.running or self.owner.is_comparing():
            self.status.set('Finish or cancel the current app operation first.')
            return
        self.running = True
        self.operation_ok = False
        self.cancel.clear()
        self.status.set(
            'Searching sources...'
            if kind == 'search'
            else 'Processing reference PDFs...'
        )
        self._buttons()
        threading.Thread(
            target=self._worker,
            args=(kind, arguments, self.events, self.cancel),
            daemon=True,
        ).start()
        self.after(100, self._poll)

    @staticmethod
    def _worker(kind, arguments, events, cancel):
        directory = default_index_directory()
        cache = directory.parent / 'bom-pdf-text.sqlite'
        progress = lambda message: events.put(('progress', message))
        try:
            if kind in {'search', 'workflow'}:
                report_title = arguments.pop('report_title', 'All Parts')
                outline_nodes = arguments.pop('outline_nodes', [])
                material = arguments.pop('material_input')
                if material and not arguments.get('material_report'):
                    from comparison.material_bom import compare_documents

                    arguments['material_report'] = compare_documents(
                        material[0],
                        arguments['bom_path'],
                        material_pages=material[1],
                        progress=progress,
                        cancel_event=cancel,
                    )
                    if arguments['material_report'] is None:
                        raise PdfExtractionCancelled(
                            'Material reading canceled'
                        )
                result = find_all_parts(
                    **arguments,
                    cache_path=cache,
                    directory=directory,
                    progress=progress,
                    cancel=cancel,
                    on_result=lambda update: events.put(
                        ('lookup_partial', update)
                    ),
                )
                result['outline_nodes'] = [
                    node for node in outline_nodes
                    if not result.get('search_scope')
                    or node['kind'] == 'nameplate' or node.get('outline_callout')
                ]
                result['report_title'] = report_title
                if kind == 'workflow':
                    reports = directory.parent / 'reports'
                    reports.mkdir(parents=True, exist_ok=True)
                    target = (
                        Path(tempfile.mkdtemp(prefix='all-parts-', dir=reports))
                        / 'All Parts.pdf'
                    )
                    result['report_path'] = export_parts_bundle(
                        result, target, progress=progress, cancel=cancel
                    )
            elif kind == 'import':
                result = import_parts_pdf(
                    **arguments,
                    directory=directory.parent / 'imported-reports',
                    progress=progress,
                    cancel=cancel,
                )
                result['errors'].extend(
                    inspect_references(
                        result['records'],
                        cache,
                        progress=progress,
                        cancel=cancel,
                    )
                )
            elif kind == 'online':
                result = download_missing_pdfs(
                    **arguments,
                    directory=directory.parent / 'online-pdfs',
                    cache_path=cache,
                    progress=progress,
                    cancel=cancel,
                )
            else:
                result = export_parts_bundle(
                    **arguments, progress=progress, cancel=cancel
                )
            events.put(('done', kind, result))
        except PdfExtractionCancelled:
            events.put(('canceled',))
        except Exception as error:
            events.put(('error', str(error)))

    def _buttons(self):
        for button in (
            self.add_button,
            self.clear_button,
            self.search_button,
        ):
            button.configure(
                state='normal'
                if self.bom_path and not self.running
                else 'disabled'
            )
        for button in (self.online_button, self.export_button, self.pdf_button):
            button.configure(
                state='normal'
                if self.result
                and not self.running
                and not self.result.get('lookup_in_progress')
                else 'disabled'
            )
        self.cancel_button.configure(
            state='normal' if self.running else 'disabled'
        )
        self.online_button.configure(
            state='normal'
            if self.bom_path and self.result and not self.running
            else 'disabled'
        )
        self.open_report_button.configure(
            state='normal'
            if self.report_path and not self.running
            else 'disabled'
        )

    def _cancel_operation(self):
        self.cancel.set()
        self.cancel_button.configure(state='disabled')
        self.status.set(
            'Cancel requested. Finishing the current file or OCR call; completed readings are kept.'
        )

    def _poll(self):
        try:
            for _ in range(64):
                event = self.events.get_nowait()
                if event[0] == 'progress':
                    if not self.cancel.is_set():
                        self.status.set(event[1])
                    continue
                if event[0] == 'lookup_partial':
                    if not self.cancel.is_set() and not self.closing:
                        self.result = event[1]
                        self._populate()
                        self._publish()
                        self.status.set(
                            'Matching PDFs and pages are available now. Lookup is still running; remaining scan coverage needs review.'
                        )
                    continue
                self.running = False
                if self.closing:
                    self.destroy()
                    return
                if event[0] == 'done':
                    self.operation_ok = True
                    if event[1] == 'export':
                        if Path(event[2]).suffix.lower() == '.pdf':
                            self.report_path = event[2]
                        self.status.set('Saved: ' + event[2])
                    else:
                        self.result = event[2]
                        if event[1] == 'import':
                            self.bom_path, self.roots = '', []
                            self.material_report = self.material_input = None
                            self.parts_lists = []
                            self.report_path = self.result['imported_report']
                        else:
                            self.report_path = self.result.get('report_path')
                        self._populate()
                        if event[1] != 'import':
                            self._publish()
                        if self.report_path:
                            self.status.set(
                                self.status.get()
                                + '\nReport: '
                                + self.report_path
                            )
                elif event[0] == 'canceled':
                    self.status.set(
                        'Canceled. Visible matches and completed OCR cache entries were kept; lookup coverage is incomplete.'
                        if self.result and self.result.get('lookup_in_progress')
                        else 'Canceled. Previous results were kept.'
                    )
                else:
                    self.status.set(event[1])
                    messagebox.showerror(
                        'All parts & PDFs', event[1], parent=self
                    )
                self._buttons()
                callback = getattr(self.owner, 'on_report_ready', None)
                if callback is not None:
                    callback(self)
        except queue.Empty:
            pass
        if self.running:
            self.after(100, self._poll)

    def _populate(self):
        expanded = set()

        def remember(parent=''):
            for row in self.table.get_children(parent):
                if self.table.item(row, 'open'):
                    expanded.add(row)
                remember(row)

        remember()
        selected, view = self.table.selection(), self.table.yview()
        self.table.delete(*self.table.get_children())
        self.deferred_pdfs.clear()
        self.paths.clear()
        available = labels = 0
        for index, record in enumerate(self.result['records']):
            row = record['bom']
            references = reference_choices(record)
            status = availability(record, references)
            available += bool(references)
            labels += status == OUTLINE_LABEL
            parent = self.table.insert(
                '',
                'end',
                iid=f"part:{index}:{record['id']}",
                text=((', '.join(record['outline_tags']) + ': ') if record.get('outline_tags') else '') + row['description'],
                values=(
                    row['part_number'],
                    row['manufacturer_info'],
                    row['quantity'],
                    f'{record["origin"]} p{row["page"]}',
                    status,
                    review_status(record, references=references),
                ),
            )
            for candidate in references[:2]:
                self._insert_reference(parent, candidate, record)
            if len(references) > 2:

                def more(group, remaining=references[2:], item=record):
                    for candidate in remaining:
                        self._insert_reference(group, candidate, item)

                self.deferred_pdfs.add(
                    parent,
                    f'{len(references)-2} more matching PDFs — expand to view',
                    more,
                    iid=f'{parent}:more-pdfs',
                )
        for row in expanded:
            if self.table.exists(row):
                self.table.item(row, open=True)
                self.deferred_pdfs.load(row)
        if selected and self.table.exists(selected[0]):
            self.table.selection_set(selected)
        if view:
            self.table.yview_moveto(view[0])
        records = self.result['records']
        self.status.set(
            f'{len(records)} source rows; {available} PDF available; {len(records)-available-labels} No PDF found; {labels} outline labels without a part number. {len(self.result["duplicate_sources"])} duplicate BOM lists counted once. {len(self.result["errors"])} search warnings (included in export). Double-click a reference to open; Ctrl+C copies selected rows.'
        )
        if self.result.get('lookup_coverage', {}).get(
            'other_scans_require_deep_scan'
        ):
            self.status.set(
                self.status.get()
                + ' Model checks use candidate PDF title fields on the first two pages. Unresolved parts remain available for review.'
            )

    def _insert_reference(self, parent, candidate, record):
        pages = candidate.get('pages_hint') or candidate.get('identity_pages')
        part = (
            self.table.parent(parent)
            if parent.endswith(':more-pdfs')
            else parent
        )
        child = self.table.insert(
            parent,
            'end',
            iid=repr((part, candidate['path'], pages)),
            text=Path(candidate['path']).name
            + (f" — pages {', '.join(map(str, pages))}" if pages else ''),
            values=(
                '',
                candidate.get('reason', ''),
                '',
                '',
                'PDF available',
                discovery_review(record, candidate=candidate),
            ),
        )
        self.paths[child] = candidate

    def _publish(self):
        from comparison.bom_comparison_summary import source_key

        # Suggestions may enter the current picker; approvals and selected PDFs
        # are never replaced by a broader search or an online reference.
        project = self.owner.project
        if (
            not project
            or source_key(project['bom']['path']) != source_key(self.bom_path)
            or source_key(self.owner.bom_path.get().strip())
            != source_key(self.bom_path)
        ):
            return
        if parse_search_folders(self.owner.roots.get()) != self.roots:
            return
        try:
            if file_digest(self.bom_path) != project['bom']['sha256']:
                return
        except (OSError, ValueError, RuntimeError):
            return
        changed = project.get('all_parts_lists') != self.parts_lists
        project['all_parts_lists'] = list(self.parts_lists)
        if not self.result.get('lookup_in_progress'):
            for target, source in (
                ('search_coverage', 'search_coverage'),
                ('search_errors', 'errors'),
                ('text_search_coverage', 'text_search'),
                ('lookup_coverage', 'lookup_coverage'),
                ('indexed_pdfs', 'indexed_pdfs'),
            ):
                if (
                    source in self.result
                    and project.get(target) != self.result[source]
                ):
                    project[target] = deepcopy(self.result[source])
                    changed = True
        by_row = {
            json_row(record['bom']): record
            for record in self.result['records']
            if record['origin'] == 'BOM'
        }
        for item in project['items']:
            record = by_row.get(json_row(item['bom']))
            if not record:
                continue
            known = {c['path']: c for c in item['candidates']}
            selected = {
                item[key]['path']
                for key in ('confirmed_pdf', 'auto_pdf')
                if item.get(key)
            }
            for candidate in reference_candidates(record):
                existing = known.get(candidate['path'])
                if existing is None:
                    item['candidates'].append(deepcopy(candidate))
                    changed = True
                elif not (
                    existing.get('manual')
                    or existing.get('rejected')
                    or existing.get('pdf_review')
                    or candidate['path'] in selected
                ):
                    if any(
                        existing.get(key) != value
                        for key, value in candidate.items()
                    ):
                        existing.update(deepcopy(candidate))
                        changed = True
        material_rows = {
            (
                r['bom']['description'],
                r['bom']['manufacturer_info'],
                r['bom']['location'],
                r['bom']['page'],
            ): r
            for r in self.result['records']
            if r['origin'] == 'Outline material list'
        }
        for entry in project.get('material_report', {}).get('results', []):
            material = entry['material']
            record = material_rows.get(
                (
                    material['description'],
                    material['manufacturer_info'],
                    material['device'],
                    material['source']['page'],
                )
            )
            if record is None:
                continue
            known = {c['path']: c for c in entry.get('pdf_candidates', [])}
            for candidate in reference_candidates(record):
                existing = known.get(candidate['path'])
                if existing is None:
                    known[candidate['path']] = deepcopy(candidate)
                    changed = True
                elif not any(
                    existing.get(k)
                    for k in ('manual', 'rejected', 'pdf_review')
                ):
                    if any(existing.get(k) != v for k, v in candidate.items()):
                        existing.update(deepcopy(candidate))
                        changed = True
            entry['pdf_candidates'] = list(known.values())
        if (
            changed
            and getattr(self.owner, 'material_tab', None) is not None
            and project.get('material_report')
        ):
            self.owner.material_tab.report = deepcopy(
                project['material_report']
            )
        if changed:
            self.owner._populate()
            if self.owner.on_change:
                self.owner.on_change()

    def _open(self, _event=None):
        selected = self.table.selection()
        candidate = self.paths.get(selected[0]) if selected else None
        if candidate:
            open_pdf(candidate['path'], self)

    def _copy(self, _event=None):
        lines = [
            self.table.item(row, 'text')
            + '\t'
            + '\t'.join(map(str, self.table.item(row, 'values')))
            for row in self.table.selection()
        ]
        if lines:
            self.clipboard_clear()
            self.clipboard_append('\n'.join(lines))
        return 'break'

    def destroy(self):
        self.deferred_pdfs.clear()
        super().destroy()
        # Release Tcl variables here, before worker GC collects the window cycle.
        self.status = self.extra_label = None

    def _close(self):
        if self.running:
            self.closing = True
            self.cancel.set()
            self.status.set('Canceling current operation...')
        else:
            self.destroy()


def json_row(row):
    return tuple(
        row.get(key, '')
        for key in (
            'item',
            'quantity',
            'part_number',
            'description',
            'manufacturer_info',
            'location',
        )
    )
