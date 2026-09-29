"""Native Windows desktop UI for panel-to-part verification."""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from io import BytesIO
import tempfile
from copy import deepcopy

# PaddleOCR and Matplotlib may import plotting support before the preview
# renderer runs. Point its cache at a writable location before either imports.
_mpl_cache = Path(tempfile.gettempdir()) / 'pec-matplotlib-cache'
_mpl_cache.mkdir(parents=True, exist_ok=True)
os.environ.setdefault('MPLCONFIGDIR', str(_mpl_cache))

from PIL import Image, ImageTk

from comparison.detail_part import (
    compare_all_details,
    summarize_detail_matches,
    measurement_key,
    thread_key,
)
from comparison.detail_matches import (
    combine_detail_matches,
    combine_detail_missing,
    combine_assigned_detail_missing,
)
from comparison.assignment_review import restore_assignments
from input.pdf_dimensions import PdfExtractionCancelled as _PdfExtractionCancelled, file_digest
from comparison.compatibility_scope import panel_layout
from comparison.manual_review import correct_measurement
from comparison.component_assignment import (
    compare_assigned_detail,
    requirement_id,
    requirements,
    suggest_assignments,
)
from grouping.details import extract_detail_measurements
from input.dxf import extract_dxf
from input.part import extract_part, load_part_json, ExtractionRequiredError
from rendering.drawing import render_drawing_png


class PanelPartApp(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title('Panel Part Verification')
        self.geometry('1320x820')
        self.minsize(1050, 680)
        self.panel_path = None
        self.part_paths = []
        self.pdf_review_sources = {}
        self.results = []
        self.component_assignments = {}
        self.component_reports = {}
        self.result_lookup = {}
        self.image_refs = []
        self.worker_messages = queue.Queue()
        self.pdf_cancel_event = None
        self.comparison_mode = 'displayed_values'
        self.comparison_scope = 'cutout_diameter'
        self.manual_corrections = []
        self._manual_snapshots = {'panel': {}, 'parts': {}}
        self._build_ui()

    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        controls = ttk.LabelFrame(self, text='Drawing Files', padding=12)
        controls.grid(row=0, column=0, sticky='ew', padx=12, pady=10)
        controls.columnconfigure(1, weight=1)

        ttk.Button(
            controls, text='Choose Panel DXF', command=self.choose_panel
        ).grid(row=0, column=0, padx=(0, 8))
        self.panel_label = ttk.Label(controls, text='No panel selected')
        self.panel_label.grid(row=0, column=1, sticky='w')
        ttk.Button(
            controls, text='Add Part Drawings', command=self.add_parts
        ).grid(row=1, column=0, padx=(0, 8), pady=(8, 0))
        self.parts_label = ttk.Label(controls, text='No parts selected')
        self.parts_label.grid(row=1, column=1, sticky='w', pady=(8, 0))
        ttk.Button(controls, text='Clear Parts', command=self.clear_parts).grid(
            row=1, column=2, pady=(8, 0)
        )
        self.compare_button = ttk.Button(
            controls,
            text='Compare Parts',
            command=self.start_comparison,
            state='disabled',
        )
        self.compare_button.grid(row=0, column=2, padx=(8, 0))
        self.assign_button = ttk.Button(
            controls,
            text='Assign Detail Components',
            command=self.assign_components,
            state='disabled',
        )
        self.assign_button.grid(row=0, column=3, padx=(8, 0))
        ttk.Button(
            controls, text='Manual Correction', command=self.manual_correction
        ).grid(row=2, column=3, padx=(8, 0))
        ttk.Label(controls, text='Comparison').grid(
            row=2, column=0, sticky='w', pady=(8, 0)
        )
        self.mode_choice = ttk.Combobox(
            controls,
            state='readonly',
            width=32,
            values=('Displayed values', 'Verified measurements'),
        )
        self.mode_choice.current(0)
        self.mode_choice.grid(row=2, column=1, sticky='w', pady=(8, 0))
        self.pdf_button = ttk.Button(
            controls,
            text='Extract PDF Dimensions',
            command=self.extract_pdf_report,
        )
        self.pdf_button.grid(row=2, column=2, padx=(8, 0), pady=(8, 0))
        ttk.Label(
            controls,
            text='PDF: extract pages, review highlighted values, then add the downloaded decisions as a part drawing.',
        ).grid(row=3, column=0, columnspan=3, sticky='w', pady=(8, 0))

        body = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        body.grid(row=1, column=0, sticky='nsew', padx=12, pady=(0, 8))
        left = ttk.Frame(body, padding=(0, 0, 8, 0))
        right = ttk.Frame(body)
        body.add(left, weight=1)
        body.add(right, weight=3)
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)
        ttk.Label(left, text='Results', font=('Segoe UI', 13, 'bold')).grid(
            row=0, column=0, sticky='w', pady=(0, 6)
        )
        self.result_tree = ttk.Treeview(
            left,
            columns=('status', 'layout'),
            show='tree headings',
            selectmode='browse',
        )
        self.result_tree.heading('#0', text='Detail / Part')
        self.result_tree.heading('status', text='Part compatibility')
        self.result_tree.heading('layout', text='Panel layout')
        self.result_tree.column('layout', width=90, anchor='center')
        self.result_tree.column('#0', width=220)
        self.result_tree.column('status', width=130, anchor='center')
        self.result_tree.grid(row=1, column=0, sticky='nsew')
        self.result_tree.bind('<<TreeviewSelect>>', self.show_selected)

        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        self.detail_title = ttk.Label(
            right, text='Select a result', font=('Segoe UI', 13, 'bold')
        )
        self.detail_title.grid(row=0, column=0, sticky='w', pady=(0, 6))
        detail_pane = ttk.Panedwindow(right, orient=tk.VERTICAL)
        detail_pane.grid(row=1, column=0, sticky='nsew')
        previews = ttk.Frame(detail_pane)
        previews.columnconfigure((0, 1), weight=1)
        previews.rowconfigure(1, weight=1)
        self.panel_preview_title = ttk.Label(previews, text='Panel detail')
        self.panel_preview_title.grid(row=0, column=0)
        self.part_preview_title = ttk.Label(previews, text='Part drawing')
        self.part_preview_title.grid(row=0, column=1)
        self.panel_image_label = ttk.Label(previews, anchor='center')
        self.panel_image_label.grid(row=1, column=0, sticky='nsew', padx=(0, 4))
        self.part_image_label = ttk.Label(previews, anchor='center')
        self.part_image_label.grid(row=1, column=1, sticky='nsew', padx=(4, 0))
        detail_pane.add(previews, weight=2)

        self.tabs = ttk.Notebook(detail_pane)
        self.tables = {}
        self._table_rows = {}
        for name in ('Matched', 'Review', 'Missing', 'Panel Layout'):
            frame = ttk.Frame(self.tabs, padding=6)
            frame.rowconfigure(0, weight=1)
            frame.columnconfigure(0, weight=1)
            table = ttk.Treeview(
                frame,
                columns=('type', 'value', 'unit', 'count'),
                show='headings',
            )
            for column, title, width in (
                ('type', 'Type', 180),
                ('value', 'Value / Thread', 180),
                ('unit', 'Unit', 80),
                ('count', 'Count', 70),
            ):
                table.heading(column, text=title)
                table.column(column, width=width, anchor='center')
            table.grid(row=0, column=0, sticky='nsew')
            table.bind('<<TreeviewSelect>>', self.highlight_selected_source)
            if name == 'Matched':
                table.configure(
                    columns=('type', 'value', 'unit', 'count', 'source')
                )
                table.heading('count', text='Count in source')
                table.column('count', width=110)
                table.heading('source', text='Source part / file')
                table.column('source', width=300, anchor='w')
                scroll = ttk.Scrollbar(
                    frame, orient='horizontal', command=table.xview
                )
                scroll.grid(row=2, column=0, sticky='ew')
                table.configure(xscrollcommand=scroll.set)
                ttk.Label(
                    frame,
                    text='All part files for this detail. Each row is one source; counts are not added across files.',
                    wraplength=800,
                ).grid(row=1, column=0, sticky='w', pady=(6, 0))
            if name == 'Missing':
                ttk.Label(
                    frame,
                    text='Values not satisfied by any one part. Counts use the best single-part match.',
                    wraplength=800,
                ).grid(row=1, column=0, sticky='w', pady=(6, 0))
            if name == 'Review':
                table.configure(
                    columns=('type', 'value', 'unit', 'count', 'reason')
                )
                table.heading('type', text='Type')
                table.heading('value', text='Value / Thread')
                table.heading('unit', text='Unit')
                table.heading('count', text='Count')
                table.heading('reason', text='Review reason')
                table.column('reason', width=380, anchor='w')
                self.open_pdf_report_button = ttk.Button(
                    frame,
                    text='Open PDF Review Report',
                    command=self.open_selected_pdf_review,
                    state='disabled',
                )
                self.open_pdf_report_button.grid(
                    row=1, column=0, sticky='w', pady=(6, 0)
                )
            if name == 'Panel Layout':
                ttk.Label(
                    frame,
                    text='Panel layout and other detail features are outside this part check. Assign an additional diameter to a part if it belongs to the cutout check.',
                    wraplength=800,
                ).grid(row=1, column=0, sticky='w', pady=(6, 0))
            self.tabs.add(frame, text=name)
            self.tables[name.lower()] = table
            self._table_rows[name.lower()] = {}
        detail_pane.add(self.tabs, weight=1)

        footer = ttk.Frame(self, padding=(12, 0, 12, 10))
        footer.grid(row=2, column=0, sticky='ew')
        footer.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(footer, text='Ready')
        self.status_label.grid(row=0, column=0, sticky='w')
        self.progress = ttk.Progressbar(
            footer, mode='indeterminate', length=180
        )
        self.progress.grid(row=0, column=1, padx=10)
        self.save_button = ttk.Button(
            footer,
            text='Save JSON Report',
            command=self.save_report,
            state='disabled',
        )
        self.save_button.grid(row=0, column=2)
        self.abort_pdf_button = ttk.Button(
            footer,
            text='Abort PDF extraction',
            command=self.abort_pdf_extraction,
            state='disabled',
        )
        self.abort_pdf_button.grid(row=0, column=3, padx=(8, 0))

    def choose_panel(self):
        path = filedialog.askopenfilename(
            title='Choose main panel DXF',
            filetypes=(('DXF drawings', '*.dxf'),),
        )
        if path:
            if Path(path) != self.panel_path:
                self.component_assignments = {}
                self.component_reports = {}
                self.manual_corrections = []
                self._manual_snapshots = {'panel': {}, 'parts': {}}
            self.panel_path = Path(path)
            self.panel_label.configure(text=str(self.panel_path))
            self._update_compare_state()

    def add_parts(self):
        paths = filedialog.askopenfilenames(
            parent=self,
            title='Choose part drawings or PDF review decisions',
            filetypes=(
                ('Part drawings / review JSON', '*.dxf *.pdf *.json'),
                ('DXF', '*.dxf'),
                ('PDF', '*.pdf'),
                ('Part or review JSON', '*.json'),
                ('All files', '*.*'),
            ),
        )
        for value in paths:
            path = Path(value)
            if path.suffix.lower() == '.json':
                try:
                    try:
                        part = load_part_json(path)
                    except ExtractionRequiredError:
                        messagebox.showinfo(
                            'Original extraction needed',
                            'This older review file does not include its PDF extraction. Select the matching extraction.json from the PDF review report.',
                            parent=self,
                        )
                        extraction = filedialog.askopenfilename(
                            parent=self,
                            title='Choose the matching original extraction.json',
                            filetypes=(
                                ('JSON', '*.json'),
                                ('All files', '*.*'),
                            ),
                        )
                        if not extraction:
                            continue
                        part = load_part_json(path, extraction_path=extraction)
                    review_import = part.get('review_import', {})
                    if review_import.get('extraction_file'):
                        self.pdf_review_sources[path] = review_import[
                            'extraction_file'
                        ]
                    if review_import:
                        self.status_label.configure(
                            text=f"Review decisions loaded: {len(part['measurements'])} approved measurements"
                        )
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    messagebox.showerror('Cannot add part JSON', str(exc))
                    continue
            if path not in self.part_paths:
                self.part_paths.append(path)
        self.parts_label.configure(
            text=f'{len(self.part_paths)} selected'
            if self.part_paths
            else 'No parts selected'
        )
        self._update_compare_state()

    def clear_parts(self):
        self.part_paths.clear()
        self.pdf_review_sources.clear()
        self.parts_label.configure(text='No parts selected')
        self._update_compare_state()

    def extract_pdf_report(self):
        paths = filedialog.askopenfilenames(
            title='Extract all PDF pages', filetypes=(('PDF', '*.pdf'),)
        )
        if not paths:
            return
        directory = filedialog.askdirectory(
            title='Choose parent folder for the new evidence report'
        )
        if not directory:
            return
        messages = queue.Queue()
        cancel_event = threading.Event()
        self.pdf_cancel_event = cancel_event
        self.pdf_button.configure(state='disabled')
        self.compare_button.configure(state='disabled')
        self.abort_pdf_button.configure(state='normal')
        self.progress.stop()
        self.progress.configure(mode='determinate', maximum=100, value=0)
        self.status_label.configure(
            text=f'Preparing to extract {len(paths)} PDF(s)...'
        )

        def worker():
            reports, errors = [], []
            try:
                from output.pdf_review import write_pdf_review
            except Exception as exc:
                messages.put(
                    ('done', (reports, [str(exc)], cancel_event.is_set()))
                )
                return
            page_counts = []
            try:
                import pymupdf

                for value in paths:
                    if cancel_event.is_set():
                        break
                    try:
                        with pymupdf.open(value) as document:
                            page_counts.append(max(1, len(document)))
                    except Exception:
                        page_counts.append(1)
            except Exception:
                page_counts = [1] * len(paths)
            while len(page_counts) < len(paths):
                page_counts.append(1)
            total_pages = max(1, sum(page_counts))
            completed_pages = 0

            for index, value in enumerate(paths, 1):
                if cancel_event.is_set():
                    break
                path = Path(value)
                try:
                    cache_root = Path(
                        os.environ.get('LOCALAPPDATA', Path.home())
                    )
                    cache_dir = (
                        cache_root / 'PanelPartVerification' / 'pdf-cache'
                    )
                    completed_before = completed_pages

                    def page_progress(
                        page,
                        total,
                        name=path.name,
                        file_index=index,
                        page_offset=completed_before,
                    ):
                        if cancel_event.is_set():
                            raise _PdfExtractionCancelled()
                        fraction = (
                            page_offset + max(0, page - 1)
                        ) / total_pages
                        percent = min(100, fraction * 100)
                        messages.put(
                            (
                                'progress',
                                percent,
                                f'{name}: PDF {file_index}/{len(paths)}, page {page}/{total} ({percent:.0f}%)',
                            )
                        )

                    part = extract_part(
                        path,
                        path.stem,
                        cache_dir=cache_dir,
                        progress=page_progress,
                        cancel_event=cancel_event,
                    )
                    if cancel_event.is_set():
                        raise _PdfExtractionCancelled()
                    messages.put(
                        (
                            'progress',
                            min(100, completed_pages / total_pages * 100),
                            f'Saving review report for PDF {index}/{len(paths)}: {path.name}',
                        )
                    )
                    target = Path(
                        tempfile.mkdtemp(prefix='pdf-review-', dir=directory)
                    )
                    reports.append(write_pdf_review(part, target))
                except _PdfExtractionCancelled:
                    break
                except Exception as exc:
                    errors.append(f'{path.name}: {exc}')
                completed_pages += page_counts[index - 1]
                messages.put(
                    (
                        'progress',
                        min(100, completed_pages / total_pages * 100),
                        f'Finished PDF {index}/{len(paths)}: {path.name}',
                    )
                )
            messages.put(('done', (reports, errors, cancel_event.is_set())))

        def poll():
            latest_progress = None
            completed = None
            while True:
                try:
                    message = messages.get_nowait()
                except queue.Empty:
                    break
                if message[0] == 'progress':
                    latest_progress = message
                elif message[0] == 'done':
                    completed = message[1]
            if latest_progress:
                _, percent, status = latest_progress
                self.progress.configure(value=percent)
                self.status_label.configure(text=status)
            if completed is None:
                self.after(100, poll)
                return

            self.pdf_button.configure(state='normal')
            self.abort_pdf_button.configure(state='disabled')
            cancelled = completed[2] or bool(
                self.pdf_cancel_event and self.pdf_cancel_event.is_set()
            )
            self.pdf_cancel_event = None
            self.progress.stop()
            self.progress.configure(mode='indeterminate', value=0)
            self._update_compare_state()
            reports, errors, _ = completed
            if not cancelled:
                import webbrowser

                for report in reports:
                    webbrowser.open(report.resolve().as_uri())
            if errors and not cancelled:
                messagebox.showerror(
                    'Some PDFs could not be extracted', '\n'.join(errors)
                )
            if cancelled:
                self.status_label.configure(
                    text=f'PDF extraction canceled. {len(reports)} completed report(s) remain in the chosen folder; ready to retry.'
                )
            else:
                self.status_label.configure(
                    text=f'Opened {len(reports)} PDF review report(s); {len(errors)} failed'
                )

        threading.Thread(target=worker, daemon=True).start()
        self.after(100, poll)

    def abort_pdf_extraction(self):
        if self.pdf_cancel_event is not None:
            self.pdf_cancel_event.set()
            self.abort_pdf_button.configure(state='disabled')
            self.status_label.configure(
                text='Stopping extraction; waiting for the current OCR step...'
            )

    def _update_compare_state(self):
        self.compare_button.configure(
            state='normal'
            if self.panel_path and self.part_paths
            else 'disabled'
        )

    def start_comparison(self):
        self.comparison_mode = (
            'displayed_values'
            if self.mode_choice.get() == 'Displayed values'
            else 'verified'
        )
        self.compare_button.configure(state='disabled')
        self.assign_button.configure(state='disabled')
        self.save_button.configure(state='disabled')
        self.status_label.configure(text='Processing drawings…')
        self.progress.start(10)
        self.result_tree.selection_remove(self.result_tree.selection())
        self.result_lookup.clear()
        for item in self.result_tree.get_children():
            self.result_tree.delete(item)
        threading.Thread(target=self._run_comparison, daemon=True).start()
        self.after(100, self._poll_worker)

    def _run_comparison(self):
        try:
            panel_data = extract_detail_measurements(
                extract_dxf(self.panel_path)
            )
            snapshots = self.__dict__.get('_manual_snapshots', {})
            panel_snapshot = snapshots.get('panel', {})
            if panel_snapshot.get('sha256') == file_digest(self.panel_path):
                panel_data['details'].update(
                    deepcopy(panel_snapshot['details'])
                )
            panel_images = {
                name: render_drawing_png(
                    self.panel_path,
                    detail.get('screenshot_region', detail['region']),
                    text_handles=detail.get('screenshot_text_handles'),
                    entity_handles=detail.get('screenshot_entity_handles'),
                )
                for name, detail in panel_data['details'].items()
            }
            results = []
            for part_path in self.part_paths:
                try:
                    if part_path.suffix.lower() == '.json':
                        part = load_part_json(
                            part_path,
                            extraction_path=self.pdf_review_sources.get(
                                part_path
                            ),
                        )
                        preview_path = Path(
                            part.get('source', {}).get('pdf_file', '')
                        )
                    else:
                        part = extract_part(part_path, part_path.stem)
                        preview_path = part_path
                    saved_part = snapshots.get('parts', {}).get(
                        str(part_path), {}
                    )
                    if saved_part.get('sha256') == file_digest(part_path):
                        part = deepcopy(saved_part['data'])
                    comparison = compare_all_details(
                        panel_data,
                        part,
                        comparison_mode=getattr(
                            self, 'comparison_mode', 'displayed_values'
                        ),
                        comparison_scope=self.__dict__.get(
                            'comparison_scope', 'cutout_diameter'
                        ),
                    )
                    preview_error = None
                    part_detail_images = {}
                    try:
                        part_image = render_drawing_png(preview_path)
                        if part_path.suffix.lower() == '.dxf':
                            part_details = extract_detail_measurements(
                                extract_dxf(part_path)
                            )
                            part_detail_images = {
                                name: render_drawing_png(
                                    part_path,
                                    detail.get(
                                        'screenshot_region', detail['region']
                                    ),
                                    text_handles=detail.get(
                                        'screenshot_text_handles'
                                    ),
                                    entity_handles=detail.get(
                                        'screenshot_entity_handles'
                                    ),
                                )
                                for name, detail in part_details[
                                    'details'
                                ].items()
                            }
                    except Exception as exc:
                        part_image = None
                        preview_error = str(exc)
                    results.append(
                        {
                            'path': str(part_path),
                            'part': part,
                            'comparison': comparison,
                            'part_image': part_image,
                            'part_detail_images': part_detail_images,
                            'preview_error': preview_error,
                            'error': None,
                        }
                    )
                except Exception as exc:
                    results.append({'path': str(part_path), 'error': str(exc)})
            self.worker_messages.put(
                ('done', panel_data, panel_images, results)
            )
        except Exception as exc:
            self.worker_messages.put(('fatal', str(exc)))

    def _poll_worker(self):
        try:
            message = self.worker_messages.get_nowait()
        except queue.Empty:
            self.after(100, self._poll_worker)
            return
        self.progress.stop()
        self.compare_button.configure(state='normal')
        if message[0] == 'fatal':
            self.status_label.configure(text='Failed')
            messagebox.showerror('Comparison failed', message[1])
            return
        _, self.panel_data, self.panel_images, self.results = message
        previous = self.component_assignments
        self.component_assignments = {}
        self.component_reports = {}
        restored = False
        auto_assigned = False
        if previous:
            try:
                mappings = restore_assignments(
                    {
                        'component_assignments': previous,
                        'panel_sha256': self.__dict__.get(
                            '_assignment_panel_sha256'
                        ),
                    },
                    self.panel_path,
                    self.panel_data,
                    [r['path'] for r in self.results if not r.get('error')],
                )
                self._apply_component_assignments(mappings)
                restored = True
            except ValueError:
                pass  # Changed drawings or unloaded parts require a fresh assignment.
        if not previous:
            suggestions = suggest_assignments(
                self.panel_data,
                self.results,
                comparison_scope=self.__dict__.get(
                    'comparison_scope', 'cutout_diameter'
                ),
            )
            useful = {
                name: mapping
                for name, mapping in suggestions.items()
                if any(owner is not None for owner in mapping.values())
            }
            if useful:
                self._apply_component_assignments(useful)
                restored = True
                auto_assigned = True
        self.assign_button.configure(
            state='normal'
            if any(not r.get('error') for r in self.results)
            else 'disabled'
        )
        self._populate_results()
        if auto_assigned:
            self.status_label.configure(
                text='Comparison finished; exact matches were assigned automatically. Review assignments if needed.'
            )
        if previous and not restored:
            self.status_label.configure(
                text='Comparison finished; previous assignments no longer match these inputs. Reassign components.'
            )

    def assign_components(self):
        """Review which physical part owns each DXF requirement in a DETAIL."""
        valid = [r for r in self.results if not r.get('error')]
        if not valid:
            return
        active_selection = self.result_tree.selection()
        active_item = (
            self.result_lookup.get(active_selection[0])
            if active_selection
            else None
        )
        selected_detail = active_item[1] if active_item else None
        window = tk.Toplevel(self)
        window.title('Assign dimensions to components')
        window.geometry('780x650')
        window.transient(self)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(
            window,
            text='Exact matches are assigned automatically. Correct any wrong owner here. Choose Panel layout / spacing for panel-designed spacing and offsets; these are reviewed separately and do not count as missing from the part.',
            wraplength=740,
        ).grid(row=0, column=0, sticky='w', padx=12, pady=10)
        canvas = tk.Canvas(window)
        scrollbar = ttk.Scrollbar(
            window, orient='vertical', command=canvas.yview
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=1, column=0, sticky='nsew')
        scrollbar.grid(row=1, column=1, sticky='ns')
        content = ttk.Frame(canvas, padding=10)
        canvas.create_window((0, 0), window=content, anchor='nw')
        content.bind(
            '<Configure>',
            lambda _e: canvas.configure(scrollregion=canvas.bbox('all')),
        )
        labels = {'Unassigned': None, 'Panel layout / spacing': 'assembly'}
        for result in valid:
            name = (
                f"{result['part']['part_number']} — {Path(result['path']).name}"
            )
            labels[name] = result['path']
        widgets = {}
        row = 0
        for detail_name, detail in self.panel_data['details'].items():
            ttk.Label(
                content, text=detail_name, font=('Segoe UI', 11, 'bold')
            ).grid(row=row, column=0, sticky='w', pady=(10, 4))
            row += 1
            for key, (section, item) in requirements(detail).items():
                display = item.get(
                    'display_value', item.get('value', item.get('thread', '?'))
                )
                description = (
                    f"{section}  {display} {item.get('unit') or ''}   [{key}]"
                )
                ttk.Label(content, text=description, width=68).grid(
                    row=row, column=0, sticky='w'
                )
                combo = ttk.Combobox(
                    content, values=list(labels), state='readonly', width=42
                )
                prior = self.component_assignments.get(detail_name, {}).get(key)
                combo.set(
                    next(
                        (
                            label
                            for label, value in labels.items()
                            if value == prior
                        ),
                        'Unassigned',
                    )
                )
                combo.grid(row=row, column=1, sticky='w', pady=2)
                widgets[(detail_name, key)] = combo
                row += 1

        def apply():
            assignments = {}
            try:
                for (detail_name, key), combo in widgets.items():
                    assignments.setdefault(detail_name, {})[key] = labels[
                        combo.get()
                    ]
                recalculated = self._apply_component_assignments(
                    assignments, force=True
                )
            except (ValueError, KeyError) as exc:
                messagebox.showerror(
                    'Cannot apply assignments', str(exc), parent=window
                )
                return
            if selected_detail in recalculated and len(recalculated) > 1:
                focus = selected_detail
            else:
                focus = next(iter(recalculated), selected_detail)
            self._populate_results(select_detail=focus)
            self.status_label.configure(
                text=f'Assignments applied; recalculated {len(recalculated)} detail(s).'
            )
            window.destroy()

        ttk.Button(
            window, text='Apply reviewed assignments', command=apply
        ).grid(row=2, column=0, sticky='e', padx=12, pady=10)

    def _apply_component_assignments(self, assignments, *, force=False):
        def explicit(mapping):
            return {
                key: value
                for key, value in mapping.items()
                if value is not None
            }

        changed = {
            name: mapping
            for name, mapping in assignments.items()
            if explicit(mapping)
            != explicit(self.component_assignments.get(name, {}))
        }
        # A user pressing Apply expects a fresh comparison even if the selected
        # owner did not change. Avoid recalculating unrelated details when the
        # dialog also contains other detail assignments.
        if force and not changed:
            changed = dict(assignments)
        valid = [result for result in self.results if not result.get('error')]
        parts = {result['path']: result['part'] for result in valid}
        # Calculate every changed detail before updating state, so errors leave
        # existing results intact. Untouched details retain their comparisons.
        reports = {
            name: compare_assigned_detail(
                self.panel_data,
                name,
                parts,
                mapping,
                comparison_mode=self.comparison_mode,
                comparison_scope=self.__dict__.get('comparison_scope', 'all'),
            )
            for name, mapping in changed.items()
        }
        self.component_assignments.update(changed)
        self.component_reports.update(reports)
        if self.__dict__.get('panel_path') and Path(self.panel_path).is_file():
            self._assignment_panel_sha256 = file_digest(self.panel_path)
        for result in valid:
            comparison = result['comparison']
            for name, report in reports.items():
                comparison['results'][name] = report['parts'][result['path']]
            comparison['matching_details'] = [
                name
                for name, detail in comparison['results'].items()
                if detail['status'] == 'PASS'
            ]
            comparison['status'] = (
                'PASS'
                if comparison['matching_details']
                else 'REVIEW'
                if any(
                    detail['status'] == 'REVIEW'
                    for detail in comparison['results'].values()
                )
                else 'MISSING'
                if any(
                    detail['status'] == 'MISSING'
                    for detail in comparison['results'].values()
                )
                else 'NOT_APPLICABLE'
                if all(
                    detail['status'] == 'NOT_APPLICABLE'
                    for detail in comparison['results'].values()
                )
                else 'FAIL'
            )
        return list(reports)

    def _detail_statuses(self):
        grouped = {}
        for result in self.results:
            if not result.get('error'):
                for name, detail in result['comparison']['results'].items():
                    grouped.setdefault(name, []).append(detail)
        statuses = {}
        for name, reports in grouped.items():
            assigned = self.component_reports.get(name)
            if assigned is not None:
                statuses[name] = assigned['status']
            elif any(
                report.get('comparison_mode') == 'displayed_values'
                for report in reports
            ):
                statuses[name] = summarize_detail_matches(reports)
            else:
                statuses[name] = next(
                    (
                        status
                        for status in ('PASS', 'REVIEW', 'MISSING', 'FAIL')
                        if any(report['status'] == status for report in reports)
                    ),
                    'REVIEW',
                )
        return statuses

    def _populate_results(self, select_detail=None):
        # Rebuilding the tree emits selection events while old item IDs are
        # still selected. Clear those IDs before replacing the lookup.
        self.result_tree.selection_remove(self.result_tree.selection())
        for item in self.result_tree.get_children():
            self.result_tree.delete(item)
        self.result_lookup.clear()
        self.detail_nodes = set()
        detail_statuses = self._detail_statuses()
        passed_details = {
            name
            for result in self.results
            if not result['error']
            for name, detail in result['comparison']['results'].items()
            if detail['status'] == 'PASS'
            and self.component_reports.get(name, {}).get('status', 'PASS')
            == 'PASS'
        }
        groups = {}
        detail_items = {}
        for result in self.results:
            if result['error']:
                parent = self.result_tree.insert(
                    '', 'end', text=Path(result['path']).name, values=('ERROR',)
                )
                self.result_lookup[parent] = (result, None)
                continue
            comparison = result['comparison']
            visible = self._visible_detail_names(comparison, passed_details)
            # Every contributing source remains selectable beside the combined
            # list, even if that part fully matches a different detail.
            visible = list(
                dict.fromkeys(
                    visible
                    + [
                        name
                        for name, detail in comparison['results'].items()
                        if any(detail.get('matched', {}).values())
                    ]
                )
            )
            if not visible:
                continue
            for detail_name in visible:
                groups.setdefault(detail_name, []).append(result)
        for detail_name in detail_statuses:
            if detail_name not in groups:
                groups[detail_name] = [
                    result
                    for result in self.results
                    if not result.get('error')
                    and detail_name in result['comparison']['results']
                ]
        for detail_name, parts in sorted(groups.items()):

            def rank(result):
                detail = result['comparison']['results'][detail_name]
                count = sum(
                    row['count']
                    for rows in detail.get('matched', {}).values()
                    for row in rows
                )
                return (
                    {'PASS': 0, 'REVIEW': 1, 'MISSING': 2, 'FAIL': 3}.get(
                        detail['status'], 4
                    ),
                    -count,
                )

            parts.sort(key=rank)
            status = detail_statuses[detail_name]
            has_cutout = any(
                result['comparison']['results'][detail_name].get(
                    'requirement_scope'
                )
                == 'cutout'
                for result in parts
            )
            section_title = (
                f'{detail_name} - Cutout' if has_cutout else detail_name
            )
            layout = self._panel_layout(detail_name)
            layout_status = layout.get('status', 'NOT_APPLICABLE')
            parent = self.result_tree.insert(
                '',
                'end',
                text=section_title,
                values=(status, 'REVIEW' if layout_status == 'REVIEW' else '—'),
                open=True,
            )
            detail_items[detail_name] = parent
            self.detail_nodes.add(parent)
            # Selecting the label previews its strongest visible part match.
            self.result_lookup[parent] = (parts[0], detail_name)
            for result in parts:
                detail = result['comparison']['results'][detail_name]
                if detail['status'] in {'MISSING', 'NOT_APPLICABLE'}:
                    continue
                child = self.result_tree.insert(
                    parent,
                    'end',
                    text=result['part']['part_number'],
                    values=(detail['status'],),
                )
                self.result_lookup[child] = (result, detail_name)
        self.status_label.configure(
            text=f'Finished: {len(self.results)} part drawing(s)'
        )
        self.save_button.configure(state='normal')
        if select_detail in detail_items:
            item = detail_items[select_detail]
            self.result_tree.selection_set(item)
            self.result_tree.focus(item)
            self.result_tree.see(item)
            self.show_selected()

    @staticmethod
    def _visible_detail_names(comparison, passed_details):
        results = comparison['results']
        passes = [
            name
            for name, detail in results.items()
            if detail['status'] == 'PASS'
        ]
        return passes or [
            name for name in results if name not in passed_details
        ]

    def show_selected(self, _event=None):
        selection = self.result_tree.selection()
        if not selection:
            return
        selected = self.result_lookup.get(selection[0])
        if selected is None:
            return
        result, detail_name = selected
        if result['error']:
            messagebox.showerror(
                'Part error',
                f"{Path(result['path']).name}\n\n{result['error']}",
            )
            return
        detail = result['comparison']['results'][detail_name]
        for table in self.tables.values():
            table.selection_remove(table.selection())
        self._preview_context = {'result': result, 'detail_name': detail_name}
        self.open_pdf_report_button.configure(
            state='normal'
            if self._review_report_path(result['part'])
            else 'disabled'
        )
        scope = (
            ' (displayed values)'
            if detail.get('comparison_mode') == 'displayed_values'
            else ''
        )
        if detail.get('requirement_scope') == 'cutout':
            scope += ' — CUTOUT dimensions'
        elif detail.get('requirement_scope') == 'cutout_diameter':
            scope += ' — cutouts, diameters, and labeled spacing'
        combined = combine_detail_matches(self.results, detail_name)
        overview = selection[0] in self.detail_nodes
        title = (
            f'{detail_name}: {self._detail_statuses()[detail_name]} — matches across all parts'
            if overview
            else f"{detail_name} → {result['part']['part_number']}: {detail['status']}{scope}"
        )
        self.detail_title.configure(text=title)
        layout = self._panel_layout(detail_name)
        if 'panel layout' in self.tables:
            self._table_rows['panel layout'] = self._fill_layout_table(
                self.tables['panel layout'], layout
            )
        self.panel_preview_title.configure(text='Panel detail')
        self.part_preview_title.configure(text='Part drawing')
        self._base_panel_preview = self.panel_images[detail_name]
        self._show_png(self.panel_image_label, self.panel_images[detail_name])
        part_preview = (
            result.get('part_detail_images', {}).get(detail_name)
            or result['part_image']
        )
        self._base_part_preview = part_preview
        if part_preview:
            self._show_png(self.part_image_label, part_preview)
        else:
            self.part_image_label.configure(
                image='',
                text=f"Preview unavailable\n{result.get('preview_error', '')}",
            )
        self._table_rows['matched'] = self._fill_combined_matches(
            self.tables['matched'], combined
        )
        if overview:
            assignment_report = self.component_reports.get(detail_name)
            if assignment_report:
                missing = combine_assigned_detail_missing(
                    self.panel_data,
                    detail_name,
                    self.component_assignments.get(detail_name, {}),
                    assignment_report,
                )
            else:
                missing = combine_detail_missing(self.results, detail_name)
            self._table_rows['missing'] = self._fill_table(
                self.tables['missing'], missing
            )
        else:
            self._table_rows['missing'] = self._fill_table(
                self.tables['missing'], detail['missing_from_part']
            )
        quality = dict(detail.get('panel_quality', {}))
        quality['unresolved'] = [
            dict(item, _source_side='panel')
            for item in quality.get('unresolved', [])
        ]
        quality['unresolved'].extend(
            dict(item, _source_side='part')
            for item in detail.get('part_quality', {}).get(
                'relevant_unresolved', []
            )
        )
        remaining_pdf = len(
            detail.get('part_quality', {}).get('unresolved', [])
        )
        quality['document'] = [
            {
                'category': 'PDF coverage',
                'display_value': f'{remaining_pdf} other PDF candidates',
                'reason': 'Resolve/reject them in PDF review, confirm page coverage, then add the downloaded decisions as a part drawing',
            }
            for reason in detail.get('review_reasons', [])
            if reason
            == 'PDF part page coverage and applicability require review'
        ]
        self._table_rows['review'] = self._fill_review_table(
            self.tables['review'],
            quality,
            detail.get('pending_review', {}),
            detail.get('extra_in_part', {}),
        )
        if any(combined.values()):
            self.tabs.select(self.tables['matched'].master)
        elif any(detail.get('pending_review', {}).values()) or any(
            detail.get('extra_in_part', {}).values()
        ):
            self.tabs.select(self.tables['review'].master)

    @staticmethod
    def _review_report_path(part):
        extraction = part.get('review_import', {}).get('extraction_file')
        if extraction:
            report = Path(extraction).with_name('index.html')
            if report.is_file():
                return report
        return None

    def _panel_layout(self, name):
        if (
            self.__dict__.get('comparison_scope') == 'cutout_diameter'
            and 'panel_data' in self.__dict__
        ):
            return panel_layout(
                self.panel_data['details'][name],
                {
                    r['path']: r['part']
                    for r in self.results
                    if not r.get('error')
                },
                self.component_assignments.get(name, {}),
            )
        return self.component_reports.get(name, {}).get('panel_layout', {})

    def manual_correction(self):
        selection = self.result_tree.selection()
        selected = self.result_lookup.get(selection[0]) if selection else None
        if not selected or selected[0].get('error'):
            messagebox.showinfo(
                'Manual correction', 'Select a detail or part first.'
            )
            return
        result, name = selected
        window = tk.Toplevel(self)
        window.title(f'Manual correction — {name}')
        window.transient(self)
        window.columnconfigure(1, weight=1)
        choices = {}
        for target, document in [
            ('Panel', self.panel_data['details'][name]),
            ('Part', result['part']),
        ]:
            for section in (
                'measurements',
                'unresolved_dimensions',
                'invalid_measurements',
            ):
                for index, item in enumerate(document.get(section, [])):
                    if item.get('category') in {'thread', 'detail_selection'}:
                        continue
                    label = f"{target} / {section} #{index+1}: {item.get('display_value', item.get('value'))} [{item.get('source', {}).get('handle', item.get('id', ''))}]"
                    choices[label] = (target, section, index, item)
        selector = ttk.Combobox(
            window, state='readonly', values=list(choices), width=95
        )
        selector.grid(row=0, column=0, columnspan=2, padx=10, pady=10)

        owners = {'Unassigned': None, 'Panel layout / spacing': 'assembly'}
        for part_result in self.results:
            if part_result.get('error'):
                continue
            part_label = f"{part_result['part'].get('part_number', 'Part')} — {Path(part_result['path']).name}"
            owners[part_label] = part_result['path']
        assignment_frame = ttk.LabelFrame(
            window, text=f'Assign a panel measure in {name}', padding=8
        )
        assignment_frame.grid(
            row=1, column=0, columnspan=2, sticky='ew', padx=10, pady=(0, 8)
        )
        assignment_frame.columnconfigure(1, weight=1)
        ttk.Label(assignment_frame, text='Assigned to').grid(
            row=0, column=0, sticky='w', padx=(0, 8)
        )
        owner_selector = ttk.Combobox(
            assignment_frame, state='readonly', values=list(owners), width=65
        )
        owner_selector.grid(row=0, column=1, sticky='ew', padx=(0, 8))
        assignment_status = ttk.Label(
            assignment_frame, text='Select a panel measure to assign its owner.'
        )
        assignment_status.grid(
            row=1, column=0, columnspan=3, sticky='w', pady=(5, 0)
        )
        fields = {}
        for row, key in enumerate(
            ('value', 'unit', 'category', 'quantity', 'feature', 'reason'), 2
        ):
            ttk.Label(window, text=key.title()).grid(
                row=row, column=0, sticky='w', padx=10
            )
            if key in ('unit', 'category'):
                field = ttk.Combobox(
                    window,
                    state='readonly',
                    values=(
                        ('inch', 'mm', 'cm', 'degree')
                        if key == 'unit'
                        else ('linear', 'diameter', 'radius', 'angle')
                    ),
                )
            else:
                field = ttk.Entry(window, width=65)
            field.grid(row=row, column=1, sticky='ew', padx=10, pady=4)
            fields[key] = field
        confirmed = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            window,
            text='I checked the source drawing and confirm this correction',
            variable=confirmed,
        ).grid(row=8, column=0, columnspan=2, sticky='w', padx=10, pady=8)

        def assign_measure():
            try:
                target, section, index, item = choices[selector.get()]
                if target != 'Panel':
                    raise ValueError(
                        'Choose a Panel measure to assign its part.'
                    )
                detail = self.panel_data['details'][name]
                key = requirement_id(section, item, index)
                mapping = {
                    req_key: self.component_assignments.get(name, {}).get(
                        req_key
                    )
                    for req_key in requirements(detail)
                }
                mapping[key] = owners[owner_selector.get()]
                self._apply_component_assignments({name: mapping}, force=True)
            except (ValueError, KeyError) as exc:
                messagebox.showerror(
                    'Cannot assign measure', str(exc), parent=window
                )
                return
            assignment_status.configure(text=f'Assignment updated for {name}.')
            self._populate_results(select_detail=name)
            self.status_label.configure(
                text=f'Assignment applied; recalculated {name}.'
            )

        assign_button = ttk.Button(
            assignment_frame, text='Apply assignment', command=assign_measure
        )
        assign_button.grid(row=0, column=2, sticky='e')

        def choose(_event=None):
            target, section, index, item = choices[selector.get()]
            for key, field in fields.items():
                value = item.get(key, 1 if key == 'quantity' else '')
                if isinstance(field, ttk.Combobox):
                    field.set(value or '')
                else:
                    field.delete(0, 'end')
                    field.insert(
                        0,
                        '' if value is None or key == 'reason' else str(value),
                    )
            confirmed.set(False)
            is_panel_measure = target == 'Panel'
            owner_selector.configure(
                state='readonly' if is_panel_measure else 'disabled'
            )
            assign_button.configure(
                state='normal' if is_panel_measure else 'disabled'
            )
            if is_panel_measure:
                key = requirement_id(section, item, index)
                current_owner = self.component_assignments.get(name, {}).get(
                    key
                )
                owner_selector.set(
                    next(
                        (
                            label
                            for label, owner in owners.items()
                            if owner == current_owner
                        ),
                        'Unassigned',
                    )
                )
                assignment_status.configure(
                    text=f'Assign this requirement from {name} to a part or panel layout.'
                )
            else:
                assignment_status.configure(
                    text='Part measurements cannot own panel requirements.'
                )

        selector.bind('<<ComboboxSelected>>', choose)
        if choices:
            selector.current(0)
            choose()

        def apply():
            try:
                target, section, index, _ = choices[selector.get()]
                changes = {
                    'value': float(fields['value'].get()),
                    'unit': fields['unit'].get(),
                    'category': fields['category'].get(),
                    'quantity': int(fields['quantity'].get()),
                    'feature': fields['feature'].get(),
                }
                self._apply_manual_correction(
                    result['path'],
                    name,
                    target,
                    section,
                    index,
                    changes,
                    fields['reason'].get(),
                    confirmed.get(),
                )
            except (ValueError, KeyError) as exc:
                messagebox.showerror(
                    'Cannot apply correction', str(exc), parent=window
                )
                return
            self._populate_results()
            window.destroy()

        ttk.Button(window, text='Confirm and recalculate', command=apply).grid(
            row=9, column=1, sticky='e', padx=10, pady=10
        )

    def _apply_manual_correction(
        self,
        part_path,
        name,
        target,
        section,
        index,
        changes,
        reason,
        confirmed,
    ):
        result = next(
            r
            for r in self.results
            if r['path'] == part_path and not r.get('error')
        )
        document = (
            self.panel_data['details'][name]
            if target == 'Panel'
            else result['part']
        )
        corrected = correct_measurement(
            document,
            section,
            index,
            changes,
            reason=reason,
            confirmed=confirmed,
        )
        panel = deepcopy(self.panel_data)
        records = [dict(record) for record in self.results]
        assignments = deepcopy(self.component_assignments)
        if target == 'Panel':
            panel['details'][name] = corrected
            if section != 'measurements':
                original = document[section][index]
                handle = original.get('source', {}).get('handle')
                old_key = (
                    f'{section}:{handle}'
                    if handle
                    else f'{section}:unlocated:{index}'
                )
                if old_key in assignments.get(name, {}):
                    if handle:
                        new_key = f'measurements:{handle}'
                    else:
                        moved_index = len(corrected['measurements']) - 1
                        new_key = f'measurements:unlocated:{moved_index}'
                    assignments[name][new_key] = assignments[name].pop(old_key)
        else:
            next(record for record in records if record['path'] == part_path)[
                'part'
            ] = corrected
        for record in records:
            if not record.get('error'):
                record['comparison'] = compare_all_details(
                    panel,
                    record['part'],
                    comparison_mode=self.comparison_mode,
                    comparison_scope=self.comparison_scope,
                )
        parts = {
            record['path']: record['part']
            for record in records
            if not record.get('error')
        }
        # Validate all saved mappings before committing the correction.
        for detail_name, mapping in assignments.items():
            compare_assigned_detail(
                panel,
                detail_name,
                parts,
                mapping,
                comparison_mode=self.comparison_mode,
                comparison_scope=self.comparison_scope,
            )
        self.panel_data, self.results = panel, records
        self.manual_corrections.append(
            dict(
                corrected['manual_corrections'][-1],
                target=target,
                detail=name,
                part_file=part_path,
            )
        )
        snapshots = self.__dict__.setdefault(
            '_manual_snapshots', {'panel': {}, 'parts': {}}
        )
        if (
            target == 'Panel'
            and self.__dict__.get('panel_path')
            and Path(self.panel_path).is_file()
        ):
            snapshots['panel'] = {
                'sha256': file_digest(self.panel_path),
                'details': deepcopy(panel['details']),
            }
        elif target == 'Part' and Path(part_path).is_file():
            snapshots['parts'][part_path] = {
                'sha256': file_digest(part_path),
                'data': deepcopy(corrected),
            }
        self.component_assignments = {}
        self.component_reports = {}
        self._apply_component_assignments(assignments)

    def open_selected_pdf_review(self):
        selection = self.result_tree.selection()
        if not selection:
            return
        result, _ = self.result_lookup[selection[0]]
        report = self._review_report_path(result.get('part', {}))
        if report:
            import webbrowser

            webbrowser.open(report.resolve().as_uri())

    @staticmethod
    def _source_key_matches(item, kind, key):
        try:
            if kind == 'threads':
                return tuple(thread_key(item)) == tuple(key)
            candidate = tuple(measurement_key(item))
            expected = tuple(key)
            return candidate == expected or (
                len(candidate) == len(expected) == 3
                and candidate[0] == str(expected[0]).split(':', 1)[0]
                and candidate[1:] == expected[1:]
            )
        except (KeyError, TypeError, ValueError):
            return False

    def _panel_source_handles(self, detail_name, row_data):
        if not row_data:
            return []
        kind, item = row_data.get('kind'), row_data.get('item', {})
        if kind == 'layout':
            source = item.get('source', {})
            return [source['handle']] if source.get('handle') else []
        if kind == 'quality':
            if item.get('_source_side', 'panel') != 'panel':
                return []
            source = item.get('source', {})
            return (
                [source['handle']]
                if source.get('type') == 'DXF' and source.get('handle')
                else []
            )
        key = item.get('key')
        if key is None or kind not in {'measurements', 'threads'}:
            return []
        detail = self.panel_data.get('details', {}).get(detail_name, {})
        section = (
            'measurements' if kind == 'measurements' else 'thread_callouts'
        )
        handles = []
        for requirement in detail.get(section, []):
            if self._source_key_matches(requirement, kind, key):
                handle = requirement.get('source', {}).get('handle')
                if handle and handle not in handles:
                    handles.append(handle)
        return handles

    def _part_source_image(self, row_data, selected_result):
        item = row_data.get('item', {})
        if (
            row_data.get('kind') == 'quality'
            and item.get('_source_side', 'panel') != 'part'
        ):
            return None
        part_file = (
            item.get('part_file')
            if row_data.get('kind') == 'measurements'
            or row_data.get('kind') == 'threads'
            else None
        )
        result = next(
            (
                candidate
                for candidate in self.results
                if not candidate.get('error')
                and candidate.get('path') == part_file
            ),
            None,
        )
        result = result or selected_result
        if not result or result.get('error'):
            return None

        evidence = list(item.get('candidates', []))
        source = item.get('source', {})
        if source:
            evidence.append(item)
        if not evidence and row_data.get('kind') in {'measurements', 'threads'}:
            key = item.get('key')
            section = (
                'measurements'
                if row_data['kind'] == 'measurements'
                else 'thread_callouts'
            )
            evidence = [
                candidate
                for candidate in result['part'].get(section, [])
                if self._source_key_matches(candidate, row_data['kind'], key)
            ]
        if not evidence:
            return None

        part_path = Path(result['path'])
        document_source = result['part'].get('source', {})
        for candidate in evidence:
            source = candidate.get('source', {})
            pdf_path = source.get('pdf_file') or document_source.get('pdf_file')
            drawing_path = (
                document_source.get('cad_file')
                or document_source.get('file')
                or document_source.get('path')
            )
            candidate_path = (
                Path(pdf_path or drawing_path)
                if (pdf_path or drawing_path)
                else part_path
            )
            if candidate_path.suffix.lower() == '.pdf':
                page, bbox = source.get('page'), source.get('bbox')
                if (
                    type(page) is not int
                    or not isinstance(bbox, (list, tuple))
                    or len(bbox) != 4
                ):
                    continue
                image = render_drawing_png(
                    candidate_path, page_number=page, highlight_bbox=bbox
                )
                return image, f'Part drawing — page {page} highlighted'
            handle = source.get('handle')
            if candidate_path.suffix.lower() == '.dxf' and handle:
                image = render_drawing_png(
                    candidate_path, highlight_handles=[handle]
                )
                return image, 'Part drawing — source highlighted'
        return None

    def highlight_selected_source(self, event):
        context = getattr(self, '_preview_context', None)
        if not context:
            return
        table = event.widget
        table_name = next(
            (
                name
                for name, candidate in self.tables.items()
                if candidate is table
            ),
            None,
        )
        if table_name is None:
            return
        selection = table.selection()
        row_data = (
            self._table_rows.get(table_name, {}).get(selection[0])
            if selection
            else None
        )
        result, detail_name = context['result'], context['detail_name']
        self._show_png(self.panel_image_label, self._base_panel_preview)
        self._show_png(
            self.part_image_label, self._base_part_preview
        ) if self._base_part_preview else None
        self.panel_preview_title.configure(text='Panel detail')
        self.part_preview_title.configure(text='Part drawing')
        if not row_data:
            return

        handles = self._panel_source_handles(detail_name, row_data)
        if handles:
            try:
                detail = self.panel_data['details'][detail_name]
                image = render_drawing_png(
                    self.panel_path,
                    detail.get('screenshot_region', detail['region']),
                    text_handles=detail.get('screenshot_text_handles'),
                    entity_handles=detail.get('screenshot_entity_handles'),
                    highlight_handles=handles,
                )
                self._show_png(self.panel_image_label, image)
                self.panel_preview_title.configure(
                    text='Panel detail — source highlighted'
                )
            except Exception as exc:
                self.status_label.configure(
                    text=f'Could not highlight source: {exc}'
                )
                return

        if table_name in {'matched', 'review'}:
            try:
                source_image = self._part_source_image(row_data, result)
            except Exception as exc:
                self.status_label.configure(
                    text=f'Could not highlight source: {exc}'
                )
                return
            if source_image:
                image, title = source_image
                self._show_png(self.part_image_label, image)
                self.part_preview_title.configure(text=title)

    def _show_png(self, label, data):
        image = Image.open(BytesIO(data))
        image.thumbnail((560, 330), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(image)
        label.configure(image=photo, text='')
        self.image_refs.append(photo)
        self.image_refs = self.image_refs[-4:]

    @staticmethod
    def _fill_layout_table(table, layout):
        row_sources = {}
        for item in table.get_children():
            table.delete(item)
        for item in layout.get('requirements', []):
            value = item.get('display_value') or item.get(
                'value', item.get('thread', '?')
            )
            label = f"{item.get('category', item['section'])} [{item['requirement_id']}]"
            row = table.insert(
                '',
                'end',
                values=(
                    label,
                    value,
                    item.get('unit', ''),
                    item.get('quantity', 1),
                ),
            )
            row_sources[row] = {'kind': 'layout', 'item': item}
        return row_sources

    @staticmethod
    def _fill_combined_matches(table, section):
        row_sources = {}
        for item in table.get_children():
            table.delete(item)
        for kind in ('measurements', 'threads'):
            for item in section[kind]:
                if kind == 'measurements':
                    category, value, unit = item.get('display_key', item['key'])
                    if item.get('feature'):
                        category += f" ({item['feature']})"
                else:
                    value, quantity = item['key']
                    category, unit = 'thread', f'quantity {quantity}'
                source = f"{item['part_number']} — {item['part_file']}"
                if item.get('association_status') == 'UNCONFIRMED':
                    source += ' [association unconfirmed]'
                row = table.insert(
                    '',
                    'end',
                    values=(category, value, unit, item['count'], source),
                )
                row_sources[row] = {'kind': kind, 'item': item}
        return row_sources

    @staticmethod
    def _fill_table(table, section):
        row_sources = {}
        for item in table.get_children():
            table.delete(item)
        for item in section.get('measurements', []):
            category, value, unit = item.get('display_key', item['key'])
            if item.get('feature'):
                category += f" ({item['feature']})"
            row = table.insert(
                '', 'end', values=(category, value, unit, item['count'])
            )
            row_sources[row] = {'kind': 'measurements', 'item': item}
        for item in section.get('threads', []):
            thread, quantity = item['key']
            row = table.insert(
                '',
                'end',
                values=(
                    'thread',
                    thread,
                    f'quantity {quantity}',
                    item['count'],
                ),
            )
            row_sources[row] = {'kind': 'threads', 'item': item}
        return row_sources

    @staticmethod
    def _fill_review_table(table, quality, pending=None, additional=None):
        row_sources = {}
        for item in table.get_children():
            table.delete(item)

        def add_measurements(section, review_reason, source_kind):
            section = section or {}
            for item in section.get('measurements', []):
                display = item.get(
                    'display_key',
                    item.get(
                        'key',
                        (
                            'measurement',
                            item.get('value'),
                            item.get('unit', ''),
                        ),
                    ),
                )
                if not isinstance(display, (list, tuple)) or len(display) < 2:
                    display = (
                        item.get('category', 'measurement'),
                        item.get('display_value', item.get('value', '?')),
                        item.get('unit', ''),
                    )
                category, value = display[0], display[1]
                unit = display[2] if len(display) > 2 else item.get('unit', '')
                if item.get('feature'):
                    category = f"{category} ({item['feature']})"
                row = table.insert(
                    '',
                    'end',
                    values=(
                        category,
                        item.get('display_value', value),
                        unit,
                        item.get('count', 1),
                        review_reason,
                    ),
                )
                row_sources[row] = {'kind': source_kind, 'item': item}
            for item in section.get('threads', []):
                key = item.get('key', ('?', 1))
                thread = (
                    key[0] if isinstance(key, (list, tuple)) and key else '?'
                )
                quantity = (
                    key[1]
                    if isinstance(key, (list, tuple)) and len(key) > 1
                    else 1
                )
                row = table.insert(
                    '',
                    'end',
                    values=(
                        'thread',
                        thread,
                        f'quantity {quantity}',
                        item.get('count', 1),
                        review_reason,
                    ),
                )
                row_sources[row] = {'kind': source_kind, 'item': item}

        add_measurements(
            pending, 'Possible PDF match; approval needed', 'pending'
        )
        add_measurements(
            additional, 'Additional value in part drawing', 'additional'
        )
        for group in ('invalid', 'unverified', 'unresolved', 'document'):
            for item in quality.get(group, []):
                value = item.get('display_value', item.get('value'))
                reason = item.get('reason', group)
                row = table.insert(
                    '',
                    'end',
                    values=(
                        item.get('category', group),
                        value,
                        item.get('unit', ''),
                        item.get('quantity', item.get('count', 1)),
                        reason,
                    ),
                )
                row_sources[row] = {'kind': 'quality', 'item': item}
        return row_sources

    def save_report(self):
        path = filedialog.asksaveasfilename(
            title='Save comparison report',
            defaultextension='.json',
            filetypes=(('JSON', '*.json'),),
        )
        if not path:
            return
        report = {
            'panel': str(self.panel_path),
            'panel_sha256': file_digest(self.panel_path),
            'manual_corrections': self.manual_corrections,
            'comparison_scope': self.comparison_scope,
            'panel_layout': {
                name: self._panel_layout(name)
                for name in self._detail_statuses()
            },
            'component_assignments': self.component_assignments,
            'component_reports': self.component_reports,
            'detail_statuses': self._detail_statuses(),
            'detail_matches': {
                name: combine_detail_matches(self.results, name)
                for name in self._detail_statuses()
            },
            'parts': [
                {'path': result['path'], 'error': result['error']}
                if result['error']
                else {
                    'path': result['path'],
                    'comparison': result['comparison'],
                }
                for result in self.results
            ],
        }
        Path(path).write_text(json.dumps(report, indent=2), encoding='utf-8')
        self.status_label.configure(text=f'Report saved: {path}')


if __name__ == '__main__':
    PanelPartApp().mainloop()
