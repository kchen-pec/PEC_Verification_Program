"""Native Windows desktop UI for panel-to-part verification."""

from __future__ import annotations

import os
import sys

# A --windowed exe has no console, so these are None; PaddleOCR writes
# download progress to stderr on first run and would crash.
for _stream in ('stdout', 'stderr'):
    if getattr(sys, _stream) is None:
        setattr(sys, _stream, open(os.devnull, 'w', encoding='utf-8'))

from drawing_preview import ZoomablePreview

import json
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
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
    summarize_detail_matches,
    measurement_key,
    thread_key,
)
from comparison.detail_matches import (
    combine_detail_matches,
    combine_detail_missing,
    combine_assigned_detail_missing,
    related_to_detail,
)
from comparison.assignment_review import restore_assignments
from comparison.report_verification import compare_record
from input.pdf_dimensions import PdfExtractionCancelled as _PdfExtractionCancelled, file_digest, page_needs_ocr, select_pages
from comparison.compatibility_scope import panel_layout, cutout_requirement
from comparison.manual_review import correct_measurement
from comparison.component_assignment import (
    compare_assigned_detail,
    requirement_id,
    requirements,
    suggest_assignments,
)
from grouping.details import extract_detail_measurements
from input.dxf import extract_dxf
from input.pdf_folder_index import app_cache_root
from input.panels import combine_panel_details, panel_digest, validate_panel_sources, detail_sort_key
from input.part import extract_part, load_part_json, ExtractionRequiredError
from output.serialization import save_progress
from rendering.drawing import render_drawing_png


# Tag colours (background, text): each pair passes 4.5:1, and the words still carry the status.
STATUS_COLOURS = {
    'PASS': ('#E3F4EA', '#0F6B43'),
    'REVIEW': ('#FDF0D5', '#7A4A00'),
    'MODEL': ('#F3EEFB', '#4B2A86'),
    'MISSING': ('#FDE8E6', '#A1281C'),
    'FAIL': ('#FDE8E6', '#A1281C'),
}


def status_colour_key(status):
    """Colour group for a result status such as 'MODEL REVIEW / VALUES MATCH'."""
    text = str(status).upper()
    if text.startswith(('MODEL', 'SOURCE CONFLICT')):
        return 'MODEL'
    if text.startswith(('PASS', 'VALUES MATCH')) and 'REVIEW' not in text:
        return 'PASS'
    if text.startswith(('MISSING', 'NO DIMENSIONS', 'NO MATCH')):
        return 'MISSING'
    if text.startswith(('FAIL', 'MISMATCH')):
        return 'FAIL'
    if text in ('', '—', 'NOT_APPLICABLE'):
        return None
    return 'REVIEW'


def _one_line(values):
    """Table rows are one line high; a DXF label like "5.47\\nCUTOUT" would be clipped."""
    return tuple(' '.join(v.split()) if isinstance(v, str) else v for v in values)


# Routine Review notes that still_to_confirm() says in one line instead.
SUMMARISED_NOTES = (
    'Only the saved mounting area was read.',
    'PDF pages checked:',
    'Reference PDF requires model or dimension review',
)


STALE_CORRECTION = (
    'The drawings changed while this window was open. '
    'Close it and select the part again.'
)
COVERAGE_REASON = 'PDF part page coverage and applicability require review'
UNMATCHED_SIZES = (
    'panel sizes without a CUTOUT label',
    'the part labels its cutout',
    'the matching PDF sizes are not identified',
    'unclear text ',
)


def still_to_confirm(result, detail, overview=False):
    """One line under the result title: what a person still has to confirm."""
    from comparison.report_verification import ROUTINE_REASONS

    comparison = result['comparison']
    row = result.get('report_row')
    unconfirmed = row is not None and not row.get('reference_model_confirmation')
    area = comparison.get('mounting_area')
    omitted = comparison.get('page_coverage', {}).get('omitted_pages')
    items = ['right model and placement'] if unconfirmed else []
    if area:
        items.append(f"only the boxed area on page {area['page']} was read")
    elif omitted:
        items.append(f"PDF pages {', '.join(map(str, omitted))} were not read")
    elif unconfirmed:
        items.append('right PDF pages')
    reasons = detail.get('review_reasons', [])
    if COVERAGE_REASON in reasons:
        count = len(detail.get('part_quality', {}).get('unresolved', []))
        if count:
            items.append(f'{count} other PDF readings are unsettled')
        elif not items:
            items.append('this PDF covers the whole part')
    if not items:
        return ''
    # An overview covers several parts, so one part cannot vouch for its sizes.
    match = (
        not overview
        and detail.get('requirements_satisfied')
        # Anything else wrong with the detail, such as an unmatched panel size.
        and set(reasons) <= ROUTINE_REASONS
        and not any(detail.get('pending_review', {}).values())
        and not any(
            detail.get('panel_quality', {}).get(group)
            for group in ('invalid', 'unverified', 'unresolved')
        )
    )
    lead = 'Sizes match. ' if match else ''
    if overview:
        lead = f"{result['part']['part_number']}: "
    return f"{lead}Still to confirm: {'; '.join(items)}."


def window_title(folder=Path(__file__).parent):
    """The release build bundles version.txt; a source checkout has none."""
    try:
        version = (folder / 'version.txt').read_text(encoding='utf-8').strip()
    except OSError:
        return 'Panel Part Verification'
    return f'Panel Part Verification {version}'


def item_label(row):
    return 'Not in BOM' if row.get('not_in_bom') else f"Item {row['bom'].get('item', '')}"


class PanelPartApp(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title(window_title())
        self.geometry('1320x820')
        self.minsize(1050, 680)
        self.panel_path = None
        self.panel_paths = []
        self.part_paths = []
        self.discovered_part_specs = {}
        self.verification_report_path = None
        self.discovery_tree = None
        self.bom_pdf_inventory = None
        self.comparison_running = False
        self.pdf_review_sources = {}
        self.results = []
        self.component_assignments = {}
        self.component_reports = {}
        self._unreviewed_assignments = set()
        self.result_lookup = {}
        self.image_refs = []
        self.worker_messages = queue.Queue()
        self.pdf_cancel_event = None
        self.comparison_mode = 'displayed_values'
        self.comparison_scope = 'cutout_diameter'
        self.manual_corrections = []
        self._manual_snapshots = {'panel': {}, 'parts': {}}
        self._build_ui()

    def _apply_theme(self):
        """One light theme for the whole window: grey ground, white cards, one blue accent."""
        style = ttk.Style(self)
        style.theme_use('clam')
        ink, muted, line, ground, card, accent = (
            '#1B1F24', '#59636E', '#DDE1E6', '#F4F5F7', '#FFFFFF', '#1F5FBF'
        )
        self.configure(background=ground)
        style.configure('.', font=('Segoe UI', 10), background=ground, foreground=ink,
                        bordercolor=line, lightcolor=card, darkcolor=line,
                        troughcolor='#E8EBEE', focuscolor=accent)
        style.configure('TFrame', background=ground)
        style.configure('TLabel', background=ground, foreground=ink)
        style.configure('Card.TFrame', background=card, relief='solid', borderwidth=1)
        style.configure('Bar.TFrame', background=card)
        for name, bg in (('Card', card), ('Bar', card)):
            style.configure(f'{name}.TLabel', background=bg, foreground=ink)
            style.configure(f'{name}.Muted.TLabel', background=bg, foreground=muted, font=('Segoe UI', 9))
            style.configure(f'{name}.Strong.TLabel', background=bg, foreground=ink, font=('Segoe UI', 10, 'bold'))
        style.configure('Card.Title.TLabel', background=card, foreground=ink, font=('Segoe UI', 11, 'bold'))
        style.configure('Card.Heading.TLabel', background=card, foreground=ink, font=('Segoe UI', 14, 'bold'))
        style.configure('Step.TLabel', background='#E3F4EA', foreground='#0F6B43',
                        font=('Segoe UI', 9, 'bold'), padding=(7, 1))
        style.configure('TButton', padding=(12, 6), background=card, bordercolor='#C4CAD1',
                        lightcolor=card, darkcolor=card, relief='solid')
        style.map('TButton', background=[('disabled', card), ('active', '#F0F4FA')],
                  foreground=[('disabled', '#8A939D')])
        style.configure('Accent.TButton', font=('Segoe UI', 10, 'bold'), foreground=card,
                        background=accent, bordercolor=accent, lightcolor=accent, darkcolor=accent)
        style.map('Accent.TButton', background=[('disabled', '#A9BEDD'), ('active', '#174A94')],
                  bordercolor=[('disabled', '#A9BEDD')], foreground=[('disabled', card)])
        style.configure('Dark.TButton', font=('Segoe UI', 10, 'bold'), foreground=card,
                        background=ink, bordercolor=ink, lightcolor=ink, darkcolor=ink)
        style.map('Dark.TButton', background=[('disabled', '#C4CAD1'), ('active', '#3D4651')],
                  bordercolor=[('disabled', '#C4CAD1')])
        style.configure('Link.TButton', padding=(6, 2), foreground=accent, background=card,
                        bordercolor=card, lightcolor=card, darkcolor=card)
        style.map('Link.TButton', background=[('active', '#EAF1FB')], foreground=[('disabled', '#8A939D')])
        style.configure('TNotebook', background=ground, borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure('TNotebook.Tab', padding=(14, 7), background=ground, foreground=muted,
                        bordercolor=line, lightcolor=ground)
        style.map('TNotebook.Tab', background=[('selected', card)], foreground=[('selected', ink)],
                  lightcolor=[('selected', card)])
        style.configure('Treeview', background=card, fieldbackground=card, foreground=ink,
                        rowheight=28, bordercolor=line, borderwidth=0)
        style.map('Treeview', background=[('selected', '#DCE8F8')], foreground=[('selected', ink)])
        style.configure('Treeview.Heading', font=('Segoe UI', 9, 'bold'), background='#F7F8FA',
                        foreground=muted, relief='flat', padding=(8, 6), bordercolor=line)
        style.map('Treeview.Heading', background=[('active', '#EEF1F4')])
        style.configure('TPanedwindow', background=ground)
        style.configure('TProgressbar', background=accent, bordercolor=line, lightcolor=accent, darkcolor=accent)
        style.configure('TEntry', fieldbackground=card, bordercolor='#C4CAD1', padding=(6, 4))
        for status, (bg, fg) in STATUS_COLOURS.items():
            style.configure(f'{status}.Badge.TLabel', background=bg, foreground=fg,
                            font=('Segoe UI', 10, 'bold'), padding=(10, 3))

    def _build_ui(self):
        self._apply_theme()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.workflow_tabs = ttk.Notebook(self)
        self.workflow_tabs.grid(row=0, column=0, sticky='nsew')
        verification = ttk.Frame(self.workflow_tabs)
        verification.columnconfigure(0, weight=1)
        verification.rowconfigure(1, weight=1)
        self.workflow_tabs.add(verification, text='Verification')

        # Drawing files: two numbered steps, then one primary action.
        controls = ttk.Frame(verification, style='Bar.TFrame', padding=(20, 14))
        controls.grid(row=0, column=0, sticky='ew')
        controls.columnconfigure((0, 1), weight=1, uniform='steps')
        steps = []
        for column, number, title in ((0, '1', 'PANEL DXFS'), (1, '2', 'PART DRAWINGS')):
            step = ttk.Frame(controls, style='Card.TFrame', padding=(12, 8))
            step.grid(row=0, column=column, sticky='nsew', padx=(0, 12))
            step.columnconfigure(1, weight=1)
            ttk.Label(step, text=number, style='Step.TLabel').grid(row=0, column=0, rowspan=2, padx=(0, 10))
            ttk.Label(step, text=title, style='Card.Muted.TLabel').grid(row=0, column=1, sticky='w')
            steps.append(step)
        for step in steps:
            # Wrap the file name to the card's width instead of cutting it off.
            step.bind('<Configure>', lambda e, s=step: s.grid_slaves(row=1, column=1)[0].configure(
                wraplength=max(e.width - 60, 120)))
        self.panel_label = ttk.Label(steps[0], text='No panel selected', style='Card.Strong.TLabel')
        self.panel_label.grid(row=1, column=1, sticky='w')
        ttk.Button(
            steps[0], text='Choose Panel DXFs', style='Link.TButton', command=self.choose_panel
        ).grid(row=2, column=1, sticky='w', pady=(4, 0))
        self.parts_label = ttk.Label(steps[1], text='No parts selected', style='Card.Strong.TLabel')
        self.parts_label.grid(row=1, column=1, sticky='w')
        part_links = ttk.Frame(steps[1], style='Bar.TFrame')
        part_links.grid(row=2, column=1, sticky='w', pady=(4, 0))
        ttk.Button(
            part_links, text='Add Part Drawings', style='Link.TButton', command=self.add_parts
        ).pack(side='left')
        ttk.Button(
            part_links, text='Clear Parts', style='Link.TButton', command=self.clear_parts
        ).pack(side='left')
        actions = ttk.Frame(controls, style='Bar.TFrame')
        actions.grid(row=0, column=2, sticky='e')
        self.verification_import_button = ttk.Button(
            actions,
            text='Import All Parts PDF',
            command=self.import_verification_report,
        )
        self.verification_import_button.pack(side='left', padx=(0, 8))
        ttk.Button(
            actions, text='Manual Correction', command=self.manual_correction
        ).pack(side='left', padx=(0, 8))
        self.assign_button = ttk.Button(
            actions,
            text='Assign Detail Components',
            command=self.assign_components,
            state='disabled',
        )
        self.assign_button.pack(side='left', padx=(0, 8))
        self.compare_button = ttk.Button(
            actions,
            text='Prepare and Assign Parts',
            style='Accent.TButton',
            command=self.start_comparison,
            state='disabled',
        )
        self.compare_button.pack(side='left')
        page_links = ttk.Frame(controls, style='Bar.TFrame')
        page_links.grid(row=1, column=2, sticky='e', pady=(4, 0))
        self.pages_button = ttk.Button(
            page_links,
            text='Review selected PDF pages',
            style='Link.TButton',
            command=self.review_pdf_pages,
        )
        self.pages_button.pack(side='left')
        self.mounting_button = ttk.Button(
            page_links,
            text='Mounting area...',
            style='Link.TButton',
            command=self.review_mounting_area,
        )
        self.mounting_button.pack(side='left')
        ttk.Separator(verification).grid(row=0, column=0, sticky='sew')
        # No longer shown; importing a report still turns both on.
        self.fast_report_pages = tk.BooleanVar(value=True)
        self.read_scanned_pdfs = tk.BooleanVar(value=False)

        self.verification_views = ttk.Notebook(verification)
        self.verification_views.grid(row=1, column=0, sticky='nsew', padx=20, pady=(14, 0))
        comparison_view = ttk.Frame(self.verification_views, padding=(0, 12, 0, 0))
        comparison_view.columnconfigure(0, weight=1)
        comparison_view.rowconfigure(1, weight=1)
        self.verification_views.add(comparison_view, text='Detail Comparison')
        body = ttk.Panedwindow(comparison_view, orient=tk.HORIZONTAL)
        body.grid(row=1, column=0, sticky='nsew')
        left = ttk.Frame(body, style='Card.TFrame', padding=1)
        right = ttk.Frame(body, padding=(12, 0, 0, 0))
        body.add(left, weight=1)
        body.add(right, weight=3)
        left.rowconfigure(2, weight=1)
        left.columnconfigure(0, weight=1)
        heading = ttk.Frame(left, style='Bar.TFrame', padding=(14, 12, 14, 4))
        heading.grid(row=0, column=0, sticky='ew')
        heading.columnconfigure(0, weight=1)
        ttk.Label(heading, text='Details', style='Card.Title.TLabel').grid(row=0, column=0, sticky='w')
        self.details_summary = ttk.Label(heading, text='', style='Card.Muted.TLabel')
        self.details_summary.grid(row=1, column=0, sticky='w', pady=(2, 0))
        ttk.Separator(left).grid(row=1, column=0, sticky='ew', pady=(8, 0))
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
        self.result_tree.column('status', width=210, anchor='center')
        for status, (_bg, fg) in STATUS_COLOURS.items():
            self.result_tree.tag_configure(status, foreground=fg)
        self.result_tree.tag_configure('detail', font=('Segoe UI', 10, 'bold'))
        self.result_tree.grid(row=2, column=0, sticky='nsew')
        self.result_tree.bind('<<TreeviewSelect>>', self.show_selected)
        self.result_tree.bind(
            '<<TreeviewSelect>>',
            lambda _e: self.after_idle(self._refresh_detail_chrome),
            add='+',
        )

        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        header = ttk.Frame(right, style='Card.TFrame', padding=(16, 10))
        header.grid(row=0, column=0, sticky='ew', pady=(0, 12))
        header.columnconfigure(0, weight=1)
        self.detail_title = ttk.Label(
            header, text='Select a result', style='Card.Heading.TLabel', wraplength=760
        )
        self.detail_title.grid(row=0, column=0, sticky='ew')
        # The badge beside it changes width, so wrap to what the title gets.
        self.detail_title.bind(
            '<Configure>',
            lambda e: self.detail_title.configure(wraplength=e.width),
        )
        self.detail_badge = ttk.Label(header, text='')
        self.detail_badge.grid(row=0, column=1, sticky='e', padx=(12, 0))
        self.detail_badge.grid_remove()
        self.detail_caveats = ttk.Label(header, style='Card.Strong.TLabel')
        self.detail_caveats.grid(row=1, column=0, columnspan=2, sticky='w')
        self.detail_caveats.grid_remove()

        def wrap(event):
            self.detail_caveats.configure(wraplength=max(200, event.width - 40))

        header.bind('<Configure>', wrap)
        detail_pane = ttk.Panedwindow(right, orient=tk.VERTICAL)
        detail_pane.grid(row=1, column=0, sticky='nsew')
        previews = ttk.Frame(detail_pane)
        previews.columnconfigure((0, 1), weight=1, uniform='previews')
        previews.rowconfigure(0, weight=1)
        preview_cards = []
        for column in (0, 1):
            card = ttk.Frame(previews, style='Card.TFrame', padding=1)
            card.grid(row=0, column=column, sticky='nsew', padx=(0, 6) if column == 0 else (6, 0))
            card.columnconfigure(0, weight=1)
            card.rowconfigure(1, weight=1)
            preview_cards.append(card)
        self.panel_preview_title = ttk.Label(
            preview_cards[0], text='Panel detail', style='Card.Muted.TLabel', padding=(10, 6)
        )
        self.panel_preview_title.grid(row=0, column=0, sticky='w')
        self.part_preview_title = ttk.Label(
            preview_cards[1], text='Part drawing', style='Card.Muted.TLabel', padding=(10, 6)
        )
        self.part_preview_title.grid(row=0, column=0, sticky='w')
        self.panel_image_label = ZoomablePreview(preview_cards[0])
        self.panel_image_label.grid(row=1, column=0, sticky='nsew')
        self.part_image_label = ZoomablePreview(preview_cards[1])
        self.part_image_label.grid(row=1, column=0, sticky='nsew')
        detail_pane.add(previews, weight=2)

        self.tabs = ttk.Notebook(detail_pane)
        self.tables = {}
        self._table_rows = {}
        self._tab_names = {}
        for name in ('Matched', 'Review', 'Missing', 'Panel Layout'):
            frame = ttk.Frame(self.tabs, style='Bar.TFrame', padding=8)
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
                # New columns clear the old headings, so set them all again.
                table.heading('type', text='Type')
                table.heading('value', text='Value / Thread')
                table.heading('unit', text='Unit')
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
                    text='Each row is one source file. Counts are not added across files.',
                    style='Card.Muted.TLabel',
                    wraplength=800,
                ).grid(row=1, column=0, sticky='w', pady=(6, 0))
            if name == 'Missing':
                ttk.Label(
                    frame,
                    text='Not met by any single part. Counts use the best single-part match.',
                    style='Card.Muted.TLabel',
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
                    text='Panel layout features are outside the part check. Assign an extra diameter to a part if it belongs to the cutout check.',
                    style='Card.Muted.TLabel',
                    wraplength=800,
                ).grid(row=1, column=0, sticky='w', pady=(6, 0))
            self.tabs.add(frame, text=name)
            self.tables[name.lower()] = table
            self._table_rows[name.lower()] = {}
            self._tab_names[name.lower()] = name
        detail_pane.add(self.tabs, weight=1)

        footer = ttk.Frame(verification, style='Bar.TFrame', padding=(20, 8))
        footer.grid(row=2, column=0, sticky='ew', pady=(12, 0))
        footer.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(footer, text='Ready', style='Bar.TLabel', wraplength=800)
        self.status_label.grid(row=0, column=0, sticky='w')
        self.progress = ttk.Progressbar(
            footer, mode='indeterminate', length=180
        )
        self.progress.grid(row=0, column=1, padx=10)
        self.abort_pdf_button = ttk.Button(
            footer,
            text='Abort PDF extraction',
            command=self.abort_pdf_extraction,
            state='disabled',
        )
        self.abort_pdf_button.grid(row=0, column=2, padx=(0, 8))
        self.save_button = ttk.Button(
            footer,
            text='Save JSON Report',
            style='Dark.TButton',
            command=self.save_report,
            state='disabled',
        )
        self.save_button.grid(row=0, column=3)

        from bom_workflow_ui import BomWorkflowFrame

        self.bom_workflow = BomWorkflowFrame(self.workflow_tabs)
        self.bom_workflow.on_verify_report = self.import_verification_report
        self.bom_tabs = self.bom_workflow.tabs
        self.material_bom_tab = self.bom_workflow.material
        self.part_discovery_tab = self.bom_workflow.parts
        self.bom_pdf_tab = self.bom_workflow.pdfs
        self.workflow_tabs.add(self.bom_workflow, text='BOM Verification')

    def _refresh_detail_chrome(self):
        """Status badge for the selected row and a row count on each result tab."""
        if 'detail_badge' not in self.__dict__:
            return  # headless callers build only part of the window
        for key, table in self.tables.items():
            count = len(table.get_children())
            self.tabs.tab(table.master, text=f'{self._tab_names[key]}  {count}' if count else self._tab_names[key])
        selection = self.result_tree.selection()
        values = self.result_tree.item(selection[0], 'values') if selection else ()
        status = status_colour_key(values[0]) if values else None
        if status:
            self.detail_badge.configure(text=values[0], style=f'{status}.Badge.TLabel')
            self.detail_badge.grid()
        else:
            self.detail_badge.grid_remove()

    def _colour_result_rows(self):
        """Colour each row by its status; count the detail statuses for the summary line."""
        if 'details_summary' not in self.__dict__:
            return  # headless callers build only part of the window
        counts = {}

        def walk(item, depth):
            for child in self.result_tree.get_children(item):
                values = self.result_tree.item(child, 'values')
                key = status_colour_key(values[0]) if values else None
                tags = [key] if key else []
                if depth == 0:
                    tags.append('detail')
                    if key:
                        counts[key] = counts.get(key, 0) + 1
                self.result_tree.item(child, tags=tags)
                walk(child, depth + 1)

        walk('', 0)
        order = ('PASS', 'REVIEW', 'MODEL', 'MISSING', 'FAIL')
        words = {'PASS': 'pass', 'REVIEW': 'review', 'MODEL': 'model review', 'MISSING': 'missing', 'FAIL': 'fail'}
        self.details_summary.configure(
            text=' · '.join(f'{counts[k]} {words[k]}' for k in order if counts.get(k))
        )
        self._refresh_detail_chrome()

    def _selected_panel_paths(self):
        return self.__dict__.get('panel_paths') or [self.panel_path]

    def review_pdf_pages(self):
        if self.__dict__.get('comparison_running'):
            return
        selection = self.result_tree.selection()
        selected = self.result_lookup.get(selection[0]) if selection else None
        result = selected[0] if selected else None
        if (
            not result
            or result.get('error')
            or 'report_row' not in result
            or not result.get('part', {}).get('page_count')
        ):
            messagebox.showinfo(
                'Review PDF pages',
                'Select a PDF result from the imported All Parts report first.',
                parent=self,
            )
            return
        part = result['part']
        count = part['page_count']
        pages = part['selected_pages']
        answer = simpledialog.askstring(
            'Review PDF pages',
            f"{Path(result['path']).name} — {part['part_number']}\n"
            f'Checked {len(pages)} of {count} pages. Omitted pages have not been checked.\n'
            'Enter all to check the complete PDF, or page ranges such as 1-3,8.\n'
            + (
                "Changing pages removes this part's saved mounting area.\n"
                if part.get('mounting_area')
                else ''
            )
            + 'This reviews the page selection; measurements still require source review.',
            initialvalue='all'
            if len(pages) == count
            else ','.join(map(str, pages)),
            parent=self,
        )
        if answer is None:
            return
        try:
            pages = select_pages(answer.strip().lower(), count)
        except (ValueError, TypeError) as error:
            messagebox.showerror('Invalid PDF pages', str(error), parent=self)
            return
        key = (
            result['report_sha256'],
            result['report_row']['id'],
            result['path'],
            part['source']['sha256'],
        )
        if part.get('mounting_area'):
            from input.pdf_mounting import part_identity, save_area

            try:
                save_area(
                    part['source']['sha256'],
                    part_identity(result['report_row']),
                    None,
                )
            except OSError as error:
                messagebox.showerror(
                    'Cannot change PDF pages', str(error), parent=self
                )
                return
        self.__dict__.setdefault('_pdf_page_selections', {})[key] = pages
        self.start_comparison()

    def review_mounting_area(self):
        if self.__dict__.get('comparison_running'):
            return
        selection = self.result_tree.selection()
        chosen = self.result_lookup.get(selection[0]) if selection else None
        result = chosen[0] if chosen else None
        if (
            not result
            or result.get('error')
            or 'report_row' not in result
            or not result.get('part', {}).get('page_count')
        ):
            messagebox.showinfo(
                'Mounting area',
                'Select a PDF part row from the imported All Parts report first.',
                parent=self,
            )
            return
        try:
            from input.pdf_mounting import load_area, part_identity
            from mounting_area_ui import MountingAreaDialog

            digest = file_digest(result['path'])
            if digest != result['part']['source']['sha256']:
                raise ValueError(
                    'The PDF changed; import the current report again.'
                )
            MountingAreaDialog(
                self,
                result,
                load_area(digest, part_identity(result['report_row'])),
                lambda area: self._apply_mounting_area(result, area),
            )
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror(
                'Cannot open mounting area', str(error), parent=self
            )

    def _apply_mounting_area(self, result, area):
        from input.pdf_mounting import part_identity, save_area

        if self.__dict__.get('comparison_running') or not any(
            r is result for r in self.results
        ):
            raise ValueError(
                'Verification results changed; reopen Mounting area after the current check finishes.'
            )
        digest = file_digest(result['path'])
        if digest != result['part']['source']['sha256']:
            raise ValueError(
                'The PDF changed; import the current report again.'
            )
        save_area(digest, part_identity(result['report_row']), area)
        key = (
            result['report_sha256'],
            result['report_row']['id'],
            result['path'],
            digest,
        )
        self.__dict__.get('_pdf_page_selections', {}).pop(key, None)
        if area is not None:
            self.read_scanned_pdfs.set(True)
        self.start_comparison()

    def _update_panel_label(self):
        paths = self._selected_panel_paths()
        self.panel_label.configure(
            text=str(paths[0])
            if len(paths) == 1
            else f'{len(paths)} panel DXFs: '
            + '; '.join(p.name for p in paths),
            wraplength=720,
        )

    def choose_panel(self, paths=None):
        if self.comparison_running:
            return
        if paths is None:
            paths = filedialog.askopenfilenames(
                title='Choose panel DXFs (select all sheets)',
                filetypes=(('DXF drawings', '*.dxf'),),
            )
        if paths:
            panels = list(dict.fromkeys(Path(path) for path in paths))
            if panels != self._selected_panel_paths():
                self.component_assignments = {}
                self.component_reports = {}
                self.manual_corrections = []
                self._manual_snapshots = {'panel': {}, 'parts': {}}
                self.results = []
                self.result_lookup.clear()
                self.result_tree.delete(*self.result_tree.get_children())
                self.assign_button.configure(state='disabled')
                self.save_button.configure(state='disabled')
            self.panel_paths = panels
            self.panel_path = panels[0]
            self._update_panel_label()
            self._update_compare_state()

    def import_verification_report(self, path=None, *, replace=True):
        if not replace and self.results:
            return False  # never drop existing work without a click
        if (
            self.__dict__.get('comparison_running')
            or self.__dict__.get('pdf_cancel_event') is not None
        ):
            self.status_label.configure(
                text='Finish or cancel the current operation before importing a report.'
            )
            return False
        if path is None:
            path = filedialog.askopenfilename(
                parent=self,
                title='Choose the All Parts report to verify',
                filetypes=(('All Parts PDF', '*.pdf'),),
            )
        if not path:
            return False
        if not self.panel_path:
            self.choose_panel()
        if not self.panel_path:
            return False
        self.verification_report_path = Path(path)
        self.fast_report_pages.set(True)
        self.read_scanned_pdfs.set(True)
        self.parts_label.configure(
            text=f'Report: {Path(path).name} — all listed part PDFs'
        )
        self.workflow_tabs.select(0)
        self._update_compare_state()
        self.start_comparison()
        return True

    def add_parts(self):
        if self.__dict__.get('comparison_running'):
            return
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
        from comparison.report_verification import is_parts_report

        reports = [Path(path) for path in paths if is_parts_report(path)]
        if reports:
            if len(paths) != 1:
                messagebox.showinfo(
                    'Choose one All Parts report',
                    'Add the All Parts report on its own. Its individual part drawings will be loaded for assignment.',
                    parent=self,
                )
                return
            if self.part_paths:
                messagebox.showinfo(
                    'Clear the part drawings first',
                    'The All Parts report is compared on its own, so the part drawings already selected would be ignored. Clear them, then add the report.',
                    parent=self,
                )
                return
            self.verification_report_path = reports[0]
            self.fast_report_pages.set(True)
            self.read_scanned_pdfs.set(True)
            self.parts_label.configure(text=f'Report: {reports[0].name} — individual part drawings')
            self._update_compare_state()
            return
        if paths:
            self.verification_report_path = None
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
        if self.__dict__.get('comparison_running'):
            return
        self.verification_report_path = None
        self.part_paths.clear()
        self.bom_pdf_inventory = None
        self.pdf_review_sources.clear()
        self.discovered_part_specs.clear()
        self.parts_label.configure(text='No parts selected')
        self._update_compare_state()

    def abort_pdf_extraction(self):
        if self.pdf_cancel_event is not None:
            self.pdf_cancel_event.set()
            self.abort_pdf_button.configure(state='disabled')
            self.status_label.configure(
                text='Stopping verification; waiting for the current drawing/OCR step...'
                if self.__dict__.get('comparison_running')
                else 'Stopping extraction; waiting for the current OCR step...'
            )

    def _update_compare_state(self):
        self.compare_button.configure(
            state='normal'
            if self.panel_path
            and (
                self.part_paths or self.__dict__.get('verification_report_path')
            )
            and not self.__dict__.get('comparison_running')
            and self.__dict__.get('pdf_cancel_event') is None
            else 'disabled'
        )

    def start_comparison(self):
        if (
            self.__dict__.get('comparison_running')
            or self.__dict__.get('pdf_cancel_event') is not None
        ):
            return
        self._prepare_only = True
        self.comparison_running = True
        self.pdf_cancel_event = threading.Event()
        fast_pages = self.__dict__.get('fast_report_pages')
        self._report_model_pages = (
            bool(fast_pages.get()) if fast_pages is not None else False
        )
        scans = self.__dict__.get('read_scanned_pdfs')
        self._verification_read_scans = (
            bool(scans.get()) if scans is not None else False
        )
        self._verification_has_partial = False
        if self.__dict__.get('verification_import_button') is not None:
            self.verification_import_button.configure(state='disabled')
        self.abort_pdf_button.configure(
            state='normal', text='Cancel verification'
        )
        self.compare_button.configure(state='disabled')
        self.assign_button.configure(state='disabled')
        self.save_button.configure(state='disabled')
        self.status_label.configure(text='Processing drawings…')
        self.progress.start(10)
        self.result_tree.selection_remove(self.result_tree.selection())
        if not self.__dict__.get('verification_report_path'):
            self.result_lookup.clear()
            for item in self.result_tree.get_children():
                self.result_tree.delete(item)
        threading.Thread(target=self._run_comparison, daemon=True).start()
        self.after(100, self._poll_worker)

    def _run_comparison(self):
        cancel_event = self.__dict__.get('pdf_cancel_event')

        def progress(text):
            if cancel_event is not None and cancel_event.is_set():
                raise _PdfExtractionCancelled()
            self.worker_messages.put(('progress', text))

        previous_panels = self.__dict__.get('_verification_panels', {})
        previous_native = self.__dict__.get('_verification_native_panels', {})
        native_panels = {}
        previous_previews = self.__dict__.get('_verification_previews', {})
        prepared_panels, rendered_previews = {}, {}

        def cached_preview(path, digest, *args, **options):
            key = (str(path), digest, repr((args, options)))
            if key not in rendered_previews:
                rendered_previews[key] = (
                    previous_previews[key]
                    if key in previous_previews
                    else render_drawing_png(path, *args, **options)
                )
            return rendered_previews[key]

        try:
            report_path = self.__dict__.get('verification_report_path')
            if not report_path:
                from comparison.report_verification import is_parts_report

                reports = [path for path in self.part_paths if is_parts_report(path)]
                if reports:
                    if len(self.part_paths) != 1:
                        raise ValueError('Load one All Parts report on its own to prepare its individual part drawings.')
                    report_path = reports[0]
                    self.verification_report_path = Path(report_path)
            if report_path:
                from comparison.report_verification import report_jobs

                requests = report_jobs(
                    report_path,
                    app_cache_root()
                    / 'PanelPartVerification'
                    / 'imported-reports',
                    progress=progress,
                    cancel=cancel_event,
                    model_pages=self.__dict__.get('_report_model_pages', False),
                    read_scanned=self.__dict__.get(
                        '_verification_read_scans', False
                    ),
                )
            else:
                requests = [dict(path=str(path)) for path in self.part_paths]
            panel_paths = list(self._selected_panel_paths())
            drawings = []
            for index, path in enumerate(panel_paths, 1):
                progress(
                    f'Reading panel DXF {index}/{len(panel_paths)}: {path.name}'
                )
                digest = file_digest(path)
                panel_key = (str(path), digest)
                drawing = previous_panels.get(panel_key)
                if drawing is None:
                    native_panels[panel_key] = extract_dxf(path)
                    drawing = extract_detail_measurements(native_panels[panel_key])
                    if file_digest(path) != digest:
                        raise ValueError(
                            'Panel DXF changed during verification; run comparison again'
                        )
                else:
                    progress(f'Using prepared panel DXF: {path.name}')
                    if panel_key in previous_native:
                        native_panels[panel_key] = previous_native[panel_key]
                drawing['source'] = dict(
                    drawing.get('source', {}), cad_file=str(path), sha256=digest
                )
                prepared_panels[panel_key] = drawing
                drawings.append(drawing)
            panel_data = combine_panel_details(drawings)
            if report_path and not panel_data['details']:
                raise ValueError(
                    'No dimensioned DXF details were found; choose the panel detail sheets.'
                )
            snapshots = self.__dict__.get('_manual_snapshots', {})
            panel_snapshot = snapshots.get('panel', {})
            if panel_snapshot and panel_snapshot.get('sha256') == panel_digest(
                panel_paths
            ):
                panel_data['details'].update(
                    deepcopy(panel_snapshot['details'])
                )
            panel_images = {}
            for index, (name, detail) in enumerate(
                panel_data['details'].items(), 1
            ):
                progress(
                    f'Preparing panel preview {index}/{len(panel_data["details"])}: {name}'
                )
                panel_images[name] = cached_preview(
                    Path(
                        detail.get('source', {}).get(
                            'cad_file', self.panel_path
                        )
                    ),
                    detail.get('source', {}).get('sha256'),
                    detail.get('screenshot_region', detail['region']),
                    text_handles=detail.get('screenshot_text_handles'),
                    entity_handles=detail.get('screenshot_entity_handles'),
                )
            results, ocr_engine = [], []
            report_extractions, report_digests, report_comparisons = {}, {}, {}
            partial_digests = set()
            work = [
                (index, request, 'cached')
                for index, request in enumerate(requests, 1)
            ]
            for index, request, ocr_mode in work:
                part_path = Path(request['path'])
                mounting_area = None
                try:
                    if request.get('error'):
                        raise ValueError(request['error'])
                    progress(
                        f'{"Reading scanned PDF" if ocr_mode == "auto" else "Reading part"} {index}/{len(requests)}: {part_path.name}'
                    )
                    part_digest = (
                        report_digests.get(part_path) if report_path else None
                    )
                    if part_digest is None:
                        part_digest = file_digest(part_path)
                    if report_path:
                        report_digests[part_path] = part_digest
                    saved_part = (
                        {}
                        if report_path
                        else snapshots.get('parts', {}).get(str(part_path), {})
                    )
                    discovered = request.get('spec') or self.__dict__.get(
                        'discovered_part_specs', {}
                    ).get(str(part_path), {})
                    page_key = (
                        request.get('report_sha256'),
                        request.get('report_row', {}).get('id'),
                        str(part_path),
                        part_digest,
                    )
                    reviewed_pages = self.__dict__.get(
                        '_pdf_page_selections', {}
                    ).get(page_key)
                    if report_path and reviewed_pages is not None:
                        discovered = dict(discovered, pages=reviewed_pages)
                    if report_path:
                        from input.pdf_mounting import load_area, part_identity

                        mounting_area = load_area(
                            part_digest, part_identity(request['report_row'])
                        )
                        if mounting_area:
                            discovered = dict(
                                discovered, pages=[mounting_area['page']]
                            )
                            request['report_row'] = dict(
                                request['report_row'],
                                mounting_area=mounting_area,
                                reference_review_required=True,
                            )
                    if (
                        part_path.suffix.lower() == '.pdf'
                        and discovered.get('sha256')
                        and part_digest != discovered['sha256']
                    ):
                        raise ValueError(
                            'Linked part PDF changed; reload its report or prepare the BOM comparison again'
                        )
                    saved_valid = saved_part.get('sha256') == part_digest
                    if saved_valid and part_path.suffix.lower() in {
                        '.pdf',
                        '.dxf',
                    }:
                        part = deepcopy(saved_part['data'])
                        preview_path = part_path
                    elif part_path.suffix.lower() == '.json':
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
                        options = {}
                        if part_path.suffix.lower() == '.pdf':
                            options = {
                                'ocr_mode': ocr_mode,
                                'cache_dir': app_cache_root()
                                / 'PanelPartVerification'
                                / 'pdf-cache',
                                'cancel_event': cancel_event,
                                'ocr_engine': ocr_engine,
                                'progress': lambda page, total: progress(
                                    f'Reading PDF {index}/{len(requests)}, page {page}/{total}: {part_path.name}'
                                ),
                                'ocr_progress': lambda message: progress(
                                    f'Reading PDF {index}/{len(requests)}, {message}: {part_path.name}'
                                ),
                            }
                            if discovered:
                                options['pages'] = discovered['pages']
                            if (
                                'scan_pages' in discovered
                                and reviewed_pages is None
                                and not mounting_area
                            ):
                                options['ocr_pages'] = discovered['scan_pages']
                            if mounting_area:
                                options['mounting_area'] = mounting_area
                                options['dpi'] = 450
                        extraction_key = (
                            str(part_path),
                            part_digest,
                            repr(discovered.get('pages')),
                            ocr_mode,
                            repr(mounting_area),
                            repr(options.get('ocr_pages')),
                        )
                        if report_path and extraction_key in report_extractions:
                            part = deepcopy(report_extractions[extraction_key])
                        else:
                            part = extract_part(
                                part_path,
                                discovered['part_number']
                                if discovered
                                else part_path.stem,
                                **options,
                            )
                            if report_path:
                                report_extractions[extraction_key] = deepcopy(
                                    part
                                )
                        if report_path:
                            part['part_number'] = discovered['part_number']
                        preview_path = part_path
                    if saved_valid:
                        part = deepcopy(saved_part['data'])
                    if (
                        not report_path
                        and file_digest(part_path) != part_digest
                    ):
                        raise ValueError(
                            'Part drawing changed during verification; run comparison again'
                        )
                    progress(
                        f'Comparing measurements {index}/{len(requests)}: {part_path.name}'
                    )
                    row = request.get('report_row', {})
                    comparison_key = (
                        extraction_key
                        + (
                            json.dumps(
                                [
                                    row.get('detail_links'),
                                    row.get('component_type')
                                    or row.get('bom', {}).get('component_type'),
                                    row.get('bom', {}).get('description'),
                                    row.get('verification_excluded_reason'),
                                    row.get('reference_model_unconfirmed'),
                                ],
                                sort_keys=True,
                            ),
                        )
                        if report_path
                        else None
                    )
                    if self.__dict__.get('_prepare_only'):
                        comparison = dict(results={}, matching_details=[], status='REVIEW')
                    elif report_path and comparison_key in report_comparisons:
                        comparison = deepcopy(
                            report_comparisons[comparison_key]
                        )
                        comparison['part_number'] = part['part_number']
                        for check in comparison['results'].values():
                            check['part_number'] = part['part_number']
                    else:
                        comparison = compare_record(
                            panel_data,
                            dict(request, part=part),
                            comparison_mode=getattr(
                                self, 'comparison_mode', 'displayed_values'
                            ),
                            comparison_scope=self.__dict__.get(
                                'comparison_scope', 'cutout_diameter'
                            ),
                        )
                        if report_path:
                            report_comparisons[comparison_key] = comparison
                    if report_path or part.get('source', {}).get('format') == 'PDF':
                        comparison = deepcopy(comparison)
                        comparison['pdf_pages'] = part.get(
                            'selected_pages', discovered.get('pages')
                        )
                        comparison['page_selection'] = (
                            'reviewed mounting area'
                            if mounting_area
                            else 'part extraction pages'
                            if not report_path
                            else 'reviewed page selection'
                            if reviewed_pages is not None
                            else 'report/model pages'
                            if self.__dict__.get('_report_model_pages')
                            else 'report pages or complete PDF'
                        )
                        selected_pages = part.get('selected_pages', [])
                        count = part.get('page_count', 0)
                        omitted_pages = sorted(
                            set(range(1, count + 1)) - set(selected_pages)
                        )
                        comparison['page_coverage'] = dict(
                            selected_pages=selected_pages,
                            omitted_pages=omitted_pages,
                            selection_reviewed=reviewed_pages is not None,
                            coverage_confirmed=part.get(
                                'coverage_confirmed', False
                            ),
                        )
                        if mounting_area:
                            comparison['mounting_area'] = mounting_area
                            comparison.setdefault('notes', []).append(
                                'Only the saved mounting area was read. The rest of its page and other pages are unchecked. Area selection does not confirm values, model or placement.'
                            )
                            if comparison.get('results') and not any(
                                any(check.get('matched', {}).values())
                                or any(check.get('pending_review', {}).values())
                                for check in comparison['results'].values()
                            ):
                                comparison['notes'].append(
                                    f"Nothing in the saved mounting area on page {mounting_area['page']} matches the assigned details. "
                                    'Open Mounting area... and check that the box covers the cutout or drilling drawing, or remove the saved area.'
                                )
                        comparison.setdefault('notes', []).append(
                            f'PDF pages checked: {selected_pages}; unchecked: {omitted_pages}. '
                            'For imported reports, use Review selected PDF pages to inspect or expand the selection; otherwise extract the required PDF pages again. Page selection does not approve measurements or model applicability.'
                        )
                    preview_error = None
                    part_detail_images = {}
                    try:
                        progress(
                            f'Preparing part preview {index}/{len(requests)}: {part_path.name}'
                        )
                        preview_page = (
                            discovered['pages'][0]
                            if report_path and discovered.get('pages')
                            else 1
                        )
                        if report_path and not mounting_area:
                            preview_page = next(
                                (
                                    item['source']['page']
                                    for section in ('measurements', 'unresolved_dimensions', 'thread_callouts')
                                    for item in part.get(section, [])
                                    if item.get('source', {}).get('page') in part.get('selected_pages', [])
                                    and (item.get('category') == 'diameter' or cutout_requirement(item))
                                ),
                                preview_page,
                            )
                        part_image = (
                            cached_preview(
                                preview_path,
                                part_digest,
                                page_number=preview_page,
                                **(
                                    dict(
                                        highlight_bbox=mounting_area['bbox'],
                                        focus=True,
                                        highlight_space='unrotated',
                                    )
                                    if mounting_area
                                    else {}
                                ),
                            )
                            if report_path
                            else render_drawing_png(preview_path)
                        )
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
                    except _PdfExtractionCancelled:
                        raise
                    except Exception as exc:
                        part_image = None
                        preview_error = str(exc)
                    result = {
                        'path': str(part_path),
                        'prepared_sha256': part_digest,
                        'part': part,
                        'comparison': comparison,
                        'part_image': part_image,
                        'part_detail_images': part_detail_images,
                        'preview_error': preview_error,
                        'error': None,
                        **(
                            {
                                k: request[k]
                                for k in (
                                    'report_row',
                                    'report_path',
                                    'report_sha256',
                                )
                            }
                            if report_path
                            else {}
                        ),
                    }
                    needs_ocr = any(
                        page_needs_ocr(page) for page in part.get('pages', [])
                    )
                    comparison['needs_ocr'] = (
                        needs_ocr and comparison.get('source_details') != []
                    )
                    if (
                        report_path
                        and needs_ocr
                        and not discovered.get('pages')
                        and part.get('page_count', 0) > 1
                    ):
                        comparison['ocr_scope_required'] = True
                        comparison.setdefault('notes', []).append(
                            'Automatic OCR paused: no mounting/model pages were identified. '
                            'Use Review selected PDF pages or Mounting area before reading scanned pages. '
                            'Unselected pages remain unchecked.'
                        )
                    if ocr_mode == 'auto':
                        results[index - 1] = result
                    else:
                        results.append(result)
                        if (
                            needs_ocr
                            and part_path.suffix.lower() == '.pdf'
                            and not saved_valid
                            and comparison.get('source_details') != []
                            and not request.get('report_row', {}).get(
                                'reference_model_unconfirmed'
                            )
                            and self.__dict__.get('_verification_read_scans')
                            and not comparison.get('ocr_scope_required')
                        ):
                            work.append((index, request, 'auto'))
                except _PdfExtractionCancelled:
                    raise
                except Exception as exc:
                    if ocr_mode == 'auto':
                        previous = results[index - 1]
                        results[index - 1] = dict(
                            previous,
                            comparison=dict(
                                previous['comparison'], ocr_error=str(exc)
                            ),
                        )
                    else:
                        failed = dict(
                            request, path=str(part_path), error=str(exc)
                        )
                        if not self.__dict__.get('_prepare_only') and report_path and (
                            'detail_links' in request['report_row']
                            or request['report_row'].get('component_type')
                            or request['report_row']['bom'].get(
                                'component_type'
                            )
                        ):
                            empty = {
                                'purpose': 'part_measurements',
                                'source': {'format': 'PDF'},
                                'part_number': request['report_row']['bom'].get(
                                    'part_number'
                                )
                                or request['report_row']['bom'].get(
                                    'manufacturer_info'
                                )
                                or request['report_row']['id'],
                            }
                            try:
                                failed.update(
                                    part=empty,
                                    comparison=compare_record(
                                        panel_data,
                                        dict(request, part=empty),
                                        comparison_mode='verified',
                                        comparison_scope='cutout_diameter',
                                    ),
                                )
                            except ValueError:
                                pass
                        results.append(failed)
                if report_path:
                    validate_panel_sources(panel_data)
                    validation_key = (part_path, ocr_mode)
                    if (
                        not results[index - 1].get('error')
                        and validation_key not in partial_digests
                    ):
                        try:
                            if (
                                file_digest(part_path)
                                != report_digests[part_path]
                            ):
                                raise ValueError(
                                    'Linked PDF changed during verification; import the report again.'
                                )
                            partial_digests.add(validation_key)
                        except (OSError, ValueError, RuntimeError) as exc:
                            results[index - 1] = dict(
                                results[index - 1],
                                error=str(exc),
                                report_status='PDF UNAVAILABLE',
                            )
                    if not self.__dict__.get('_prepare_only'):
                        self.worker_messages.put(
                            ('partial', panel_data, panel_images, list(results))
                        )
            progress('Finishing measurement comparison...')
            valid_preview_sources = set(prepared_panels)
            for path, expected in report_digests.items():
                progress(f'Validating report reference: {path.name}')
                try:
                    if file_digest(path) != expected:
                        raise ValueError(
                            'Linked PDF changed during report verification; import the report again.'
                        )
                    valid_preview_sources.add((str(path), expected))
                except (OSError, ValueError, RuntimeError) as error:
                    for result in results:
                        if Path(result['path']) == path:
                            result.update(
                                error=str(error),
                                report_status='PDF UNAVAILABLE',
                            )
            if (
                report_path
                and file_digest(report_path) != requests[0]['report_sha256']
            ):
                raise ValueError(
                    'All Parts report changed during verification; import it again.'
                )
            validate_panel_sources(panel_data)
            # Commit only the current batch's validated source data and images.
            self._verification_panels = prepared_panels
            self._verification_native_panels = native_panels
            self._verification_previews = {
                key: png
                for key, png in rendered_previews.items()
                if key[:2] in valid_preview_sources
            }
            self.worker_messages.put(
                ('done', panel_data, panel_images, results)
            )
        except _PdfExtractionCancelled:
            self.worker_messages.put(('cancelled',))
        except Exception as exc:
            self.worker_messages.put(('fatal', str(exc)))

    def _poll_worker(self):
        message, latest, partial = None, None, None
        for _ in range(64):
            try:
                update = self.worker_messages.get_nowait()
            except queue.Empty:
                break
            if update[0] == 'progress':
                latest = update[1]
            elif update[0] == 'partial':
                partial = update
            else:
                message = update
                break
        if latest is not None:
            self.status_label.configure(text=latest)
        if message is None:
            if partial is not None:
                selection = self.result_tree.selection()
                selected = (
                    self.result_lookup.get(selection[0]) if selection else None
                )
                overview = bool(selection and selection[0] in self.detail_nodes)
                _, self.panel_data, self.panel_images, self.results = partial
                self._verification_has_partial = True
                self._populate_results()
                if selected is not None:
                    old_result, old_name = selected
                    for node, (result, name) in self.result_lookup.items():
                        if (
                            name != old_name
                            or (node in self.detail_nodes) != overview
                        ):
                            continue
                        if not overview and (
                            result is None
                            or old_result is None
                            or result['path'] != old_result['path']
                            or result.get('report_row', {}).get('id')
                            != old_result.get('report_row', {}).get('id')
                            or result.get('comparison', {}).get('pdf_pages')
                            != old_result.get('comparison', {}).get('pdf_pages')
                        ):
                            continue
                        self.result_tree.selection_set(node)
                        self.show_selected()
                        break
                self.save_button.configure(state='disabled')
                self.status_label.configure(
                    text=f'{latest or "Checking PDFs"} — {len(self.results)} checks available; scan OCR runs only when enabled.'
                )
            self.after(100, self._poll_worker)
            return
        self.progress.stop()
        self.comparison_running = False
        self.pdf_cancel_event = None
        if self.__dict__.get('verification_import_button') is not None:
            self.verification_import_button.configure(state='normal')
        if self.__dict__.get('abort_pdf_button') is not None:
            self.abort_pdf_button.configure(
                state='disabled', text='Abort PDF extraction'
            )
        self.compare_button.configure(state='normal')
        if message[0] == 'cancelled':
            if (
                self.__dict__.get('verification_report_path')
                and self.results
                and not self.__dict__.get('_verification_has_partial')
            ):
                self.save_button.configure(state='normal')
            self.assign_button.configure(state='disabled')
            self.status_label.configure(
                text='Verification canceled; completed PDF cache entries remain available for retry.'
            )
            return
        if message[0] == 'fatal':
            if (
                self.__dict__.get('verification_report_path')
                and self.results
                and not self.__dict__.get('_verification_has_partial')
            ):
                self.save_button.configure(state='normal')
            self.status_label.configure(text='Failed')
            messagebox.showerror('Comparison failed', message[1])
            return
        _, self.panel_data, self.panel_images, self.results = message
        self._verification_has_partial = False
        if self.__dict__.get('_prepare_only'):
            self._prepare_only = False
            # Keep component_assignments: restored after verification if the drawings are unchanged.
            self.component_reports = {}
            self.result_lookup.clear()
            for item in self.result_tree.get_children():
                self.result_tree.delete(item)
            self.save_button.configure(state='disabled')
            self.status_label.configure(text='Drawings prepared. Assign parts to details before verification.')
            from detail_assignment_ui import assign_before_verification
            try:
                assign_before_verification(self)
            except (OSError, ValueError) as error:
                messagebox.showerror('Cannot assign parts to details', str(error), parent=self)
            return
        if any('reviewed_detail_assignment' in r.get('comparison', {}) for r in self.results):
            previous = self.component_assignments
            self.component_assignments = {}
            self.component_reports = {}
            if previous:
                try:
                    self._apply_component_assignments(
                        restore_assignments(
                            {
                                'component_assignments': previous,
                                'assignment_part_sha256': self.__dict__.get(
                                    '_assignment_part_sha256', {}
                                ),
                                'panel_sha256': self.__dict__.get(
                                    '_assignment_panel_sha256'
                                ),
                            },
                            self._selected_panel_paths(),
                            self.panel_data,
                            [r['path'] for r in self.results if not r.get('error')],
                        )
                    )
                except ValueError:
                    previous = None  # Changed drawings or unloaded parts require a fresh assignment.
            self.assign_button.configure(state='normal' if self.results and 'report_row' not in self.results[0] else 'disabled')
            self._populate_results()
            if previous is None:
                self.status_label.configure(
                    text='Verification finished; previous component assignments no longer match these inputs. Reassign components.'
                )
            return
        if self.results and 'report_row' in self.results[0]:
            self.assign_button.configure(state='disabled')
            self._populate_results()
            return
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
                        'assignment_part_sha256': self.__dict__.get(
                            '_assignment_part_sha256', {}
                        ),
                        'panel_sha256': self.__dict__.get(
                            '_assignment_panel_sha256'
                        ),
                    },
                    self._selected_panel_paths(),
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
                self._apply_component_assignments(useful, reviewed=False)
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
                text=f"{self.status_label.cget('text')} Automatic ownership suggestions need review in Assign Detail Components. Matching values do not confirm the component owner."
            )
        if previous and not restored:
            self.status_label.configure(
                text='Comparison finished; previous assignments no longer match these inputs. Reassign components.'
            )
        inventory = self.__dict__.get('bom_pdf_inventory')
        if inventory and not inventory.get('coverage', {}).get(
            'complete', True
        ):
            coverage = inventory['coverage']
            self.status_label.configure(
                text=f"{self.status_label.cget('text')} Compared {coverage['ready']} reviewed BOM item(s); {coverage['required'] - coverage['ready']} included item(s) still need PDF review."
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
            text='Exact matches suggest an owner; confirm each suggestion against the drawing. Choose Panel layout / spacing for panel-designed spacing and offsets; these are reviewed separately and do not count as missing from the part.',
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
            eligible = {
                r['path'] for r in valid
                if 'reviewed_detail_assignment' not in r.get('comparison', {})
                or detail_name in r['comparison']['reviewed_detail_assignment']
            }
            choices = {label: value for label, value in labels.items()
                       if value in (None, 'assembly') or value in eligible}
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
                    content, values=list(choices), state='readonly', width=42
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
                    assignments, force=True, reviewed=True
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

    def _apply_component_assignments(
        self, assignments, *, force=False, reviewed=None
    ):
        validate_panel_sources(self.panel_data)
        unreviewed = self.__dict__.get('_unreviewed_assignments', set())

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
            or (reviewed is True and name in unreviewed)
        }
        # A user pressing Apply expects a fresh comparison even if the selected
        # owner did not change. Avoid recalculating unrelated details when the
        # dialog also contains other detail assignments.
        if force and not changed:
            changed = dict(assignments)
        valid = [result for result in self.results if not result.get('error')]
        parts = {result['path']: result['part'] for result in valid}
        part_hashes = {
            result['path']: result['prepared_sha256']
            for result in valid
            if result.get('prepared_sha256')
        }
        owners = {
            owner for mapping in assignments.values() for owner in mapping.values()
            if owner not in (None, 'assembly')
        }
        for owner in owners:
            try:
                if owner in part_hashes and file_digest(owner) != part_hashes[owner]:
                    raise ValueError('Part drawing changed; prepare and assign the drawings again.')
            except OSError as error:
                raise ValueError('Part drawing unavailable; prepare and assign the drawings again.') from error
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
                assignments_reviewed=reviewed is True
                or (reviewed is None and name not in unreviewed),
            )
            for name, mapping in changed.items()
        }
        self.component_assignments.update(changed)
        self._assignment_part_sha256 = part_hashes
        self.component_reports.update(reports)
        self._unreviewed_assignments = set(unreviewed)
        for name in changed:
            if reviewed is False:
                self._unreviewed_assignments.add(name)
            elif reviewed is True:
                self._unreviewed_assignments.discard(name)
        if self.__dict__.get('panel_path') and Path(self.panel_path).is_file():
            self._assignment_panel_sha256 = panel_digest(
                self._selected_panel_paths()
            )
        for result in valid:
            comparison = result['comparison']
            for name, report in reports.items():
                comparison['results'][name] = report['parts'][result['path']]
            if not comparison['results']:
                continue  # Unassigned: keep REVIEW rather than "not applicable".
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
        from comparison.report_verification import (
            MATCH_STATUSES,
            detail_row_status,
            report_result_status,
            status_rank,
        )

        self.result_tree.selection_remove(self.result_tree.selection())
        for item in self.result_tree.get_children():
            self.result_tree.delete(item)
        self.result_lookup.clear()
        self.detail_nodes = set()
        report_mode = bool(self.results and 'report_row' in self.results[0])
        detail_statuses = self._detail_statuses()
        names = self.__dict__.get('panel_data', {}).get(
            'details', detail_statuses
        )
        self.detail_results = {}
        detail_items = {}
        shown_statuses = []
        def listed_status(result, name):
            """What a part's row says; the detail row sums up the same text."""
            status = report_result_status(result, name)
            row = result['report_row']
            if row.get('source_conflicts') and not status.startswith(
                'SOURCE CONFLICT'
            ):
                return 'SOURCE CONFLICT' + (
                    f' / {status}' if status in MATCH_STATUSES else ''
                )
            return status

        for name in sorted(names, key=detail_sort_key):
            assignments = (
                {}
                if report_mode
                else self.__dict__.get('component_assignments', {}).get(
                    name, {}
                )
            )
            parts = [
                r
                for r in self.results
                if related_to_detail(r, name, assignments)
            ]
            if not parts:
                continue
            parts.sort(
                key=lambda r: (
                    not r['comparison']['results'][name].get(
                        'requirements_satisfied',
                        r['comparison']['results'][name]['status'] == 'PASS',
                    ),
                    -sum(
                        row['count']
                        for rows in r['comparison']['results'][name]
                        .get('matched', {})
                        .values()
                        for row in rows
                    ),
                )
            )
            self.detail_results[name] = parts
            # A row shows, and opens, the best of its PDFs.
            best = {}
            if report_mode:
                for r in sorted(
                    parts, key=lambda r: status_rank(listed_status(r, name))
                ):
                    best.setdefault(r['report_row']['id'], r)
            source_name = (
                self.__dict__.get('panel_data', {})
                .get('details', {})
                .get(name, {})
                .get('detail_name', name)
            )
            roles = list(
                dict.fromkeys(
                    r.get('report_row', {})
                    .get('detail_links', {})
                    .get('details', {})
                    .get(source_name, {})
                    .get('role', '')
                    or r.get('comparison', {})
                    .get('results', {})
                    .get(name, {})
                    .get('component_role', '')
                    for r in parts
                )
            )
            role_label = ', '.join(role for role in roles if role)
            if report_mode:
                status = detail_row_status(
                    (r['report_row']['id'], listed_status(r, name))
                    for r in parts
                )
                if any(
                    'source_details' in r.get('comparison', {}) for r in parts
                ):
                    status = 'REVIEW'
                layout_status = 'Needs review'
            else:
                status = detail_statuses.get(name, 'REVIEW')
                layout_status = (
                    'REVIEW'
                    if self._panel_layout(name).get('status') == 'REVIEW'
                    else '—'
                )
            shown_statuses.append(status)
            has_cutout = any(
                r['comparison']['results'][name].get('requirement_scope')
                == 'cutout'
                for r in parts
            )
            parent = self.result_tree.insert(
                '',
                'end',
                text=(f'{name} - Cutout' if has_cutout else name)
                + (f' | {role_label}' if role_label else ''),
                values=(status, layout_status),
                open=True,
            )
            detail_items[name] = parent
            self.detail_nodes.add(parent)
            first = best[parts[0]['report_row']['id']] if best else parts[0]
            self.result_lookup[parent] = (first, name)
            row_nodes = {}
            for result in parts:
                check = result['comparison']['results'][name]
                if report_mode:
                    row = result['report_row']
                    bom = row['bom']
                    child_status = listed_status(result, name)
                    if row['id'] not in row_nodes:
                        child = self.result_tree.insert(
                            parent,
                            'end',
                            text=(
                                (', '.join(row['outline_tags']) + ' | ')
                                if row.get('outline_tags')
                                else ''
                            )
                            + f"{bom.get('part_number') or bom.get('description', '')} | {item_label(row)} | {bom.get('location', '')}",
                            values=(
                                listed_status(best[row['id']], name),
                                'Needs review',
                            ),
                            open=True,
                        )
                        row_nodes[row['id']] = child
                        self.result_lookup[child] = (best[row['id']], name)
                    leaf = self.result_tree.insert(
                        row_nodes[row['id']],
                        'end',
                        text=result.get('report_status', 'PDF unavailable')
                        if result.get('error')
                        else Path(result['path']).name,
                        values=(child_status,),
                    )
                    self.result_lookup[leaf] = (result, name)
                else:
                    child = self.result_tree.insert(
                        parent,
                        'end',
                        text=result['part']['part_number'],
                        values=(check['status'],),
                    )
                    self.result_lookup[child] = (result, name)
        failed = sum(bool(r.get('error')) for r in self.results)
        shown = {id(r) for parts in self.detail_results.values() for r in parts}
        unlinked = [r for r in self.results if id(r) not in shown]
        if report_mode and unlinked:
            parent = self.result_tree.insert(
                '',
                'end',
                text='Parts without a detail match',
                values=('Needs review', 'Needs review'),
                open=True,
            )
            for result in unlinked:
                bom = result['report_row']['bom']
                child = self.result_tree.insert(
                    parent,
                    'end',
                    text=(
                        (
                            ', '.join(result['report_row']['outline_tags'])
                            + ' | '
                        )
                        if result['report_row'].get('outline_tags')
                        else ''
                    )
                    + f"{bom.get('part_number') or bom.get('manufacturer_info') or bom.get('description', '')} | {item_label(result['report_row'])} | {bom.get('location', '')}",
                    values=(report_result_status(result), 'Needs review'),
                )
                self.result_lookup[child] = (result, None)
        hidden = sum(
            not r.get('error') and id(r) not in shown for r in self.results
        )
        needs_ocr = sum(
            not r.get('error')
            and r.get('comparison', {}).get('needs_ocr', False)
            and not r.get('report_row', {}).get('reference_model_unconfirmed')
            for r in self.results
        )
        if report_mode:
            rows = len({r['report_row']['id'] for r in self.results})
            text = f'Report verification: {len(detail_items)} details with parts; {rows} part rows; {len(self.results) - failed} PDF checks.'
            if set(shown_statuses) != {'VALUES MATCH'}:
                text += ' Model, pages and placement need review.'
            missing_sources = {
                path
                for result in self.results
                for path in result['report_row'].get(
                    'unrepresented_sources', []
                )
            }
            if missing_sources:
                text += f' This report omits {len(missing_sources)} source list(s); regenerate All Parts PDF with the updated program.'
        else:
            text = f'Finished: {len(detail_items)} details with parts; {len(self.results)} part drawing(s).'
        coverage = self.__dict__.get('panel_data', {}).get('coverage', {})
        if coverage:
            text += f" Checked {len(coverage['loaded_sources'])} loaded DXF sheet(s)."
            if coverage['unchecked_sources']:
                text += (
                    ' Unchecked sibling sheets: '
                    + '; '.join(
                        Path(p).name for p in coverage['unchecked_sources']
                    )
                    + '. Use Choose Panel DXFs to include them.'
                )
        scan_note = (
            'No scan OCR pending.'
            if not needs_ocr
            else f'{needs_ocr} scan checks remain incomplete; inspect their review notes or retry.'
            if self.__dict__.get('_verification_read_scans')
            else f'{needs_ocr} PDF checks need scan OCR; enable Read scanned PDFs to include them.'
        )
        visibility = (
            f'{len(unlinked)} references listed without a detail match'
            if report_mode
            else f'{hidden} references without a related footprint hidden'
        )
        self.status_label.configure(
            text=f'{text} {visibility}; {failed} missing or failed. {scan_note} All references remain in Save JSON Report.'
        )
        self.save_button.configure(state='normal')
        self._colour_result_rows()
        if select_detail in detail_items:
            item = detail_items[select_detail]
            self.result_tree.selection_set(item)
            self.result_tree.focus(item)
            self.result_tree.see(item)
            self.show_selected()

    def _show_unmatched_detail(self, name):
        part = {
            'purpose': 'part_measurements',
            'part_number': 'No related parts',
        }
        check = compare_record(
            dict(
                self.panel_data,
                details={name: self.panel_data['details'][name]},
            ),
            {'part': part},
            comparison_mode=self.comparison_mode,
            comparison_scope='all'
            if self.results and 'report_row' in self.results[0]
            else self.comparison_scope,
        )['results'][name]
        self._preview_context = None
        self.open_pdf_report_button.configure(state='disabled')
        known = bool(self.__dict__.get('detail_results', {}).get(name))
        self.detail_title.configure(
            text=f'{name}: {"Related parts need a readable drawing" if known else "No related parts found"}'
        )
        self.panel_preview_title.configure(text='Panel detail')
        self.part_preview_title.configure(text='Part drawing')
        self._base_panel_preview = self.panel_images[name]
        self._base_part_preview = None
        self._show_png(self.panel_image_label, self.panel_images[name])
        self.part_image_label.set_message('No related part drawing found')
        self._table_rows['matched'] = self._fill_combined_matches(
            self.tables['matched'], {'measurements': [], 'threads': []}
        )
        self._table_rows['missing'] = self._fill_table(
            self.tables['missing'], check['missing_from_part']
        )
        self._table_rows['review'] = self._fill_review_table(
            self.tables['review'], check['panel_quality']
        )
        self._table_rows['panel layout'] = self._fill_layout_table(
            self.tables['panel layout'], self._panel_layout(name)
        )
        self.tabs.select(self.tables['missing'].master)

    def _show_unlinked_part(self, result):
        from comparison.report_verification import MATCH_STATUSES, report_result_status

        row = result['report_row']
        bom = row['bom']
        status = report_result_status(result)
        self.detail_title.configure(
            text=f"{bom.get('part_number') or bom.get('manufacturer_info') or bom.get('description', '')}: {status} - no associated panel detail"
        )
        self._preview_context = None
        self._base_panel_preview = None
        self._base_part_preview = result.get('part_image')
        self.panel_preview_title.configure(text='Panel detail')
        self.part_preview_title.configure(text=Path(result['path']).name)
        self.panel_image_label.set_message('No associated panel detail')
        if self._base_part_preview:
            self._show_png(self.part_image_label, self._base_part_preview)
        else:
            self.part_image_label.set_message(
                result.get('error')
                or result.get('preview_error')
                or 'Part preview unavailable'
            )
        self.open_pdf_report_button.configure(
            state='normal'
            if self._review_report_path(result.get('part', {}))
            else 'disabled'
        )
        for name, table in self.tables.items():
            for item in table.get_children():
                table.delete(item)
            self._table_rows[name] = {}
        reasons = [
            result.get('error')
            or row.get('verification_excluded_reason')
            or 'No associated DXF detail was established. Review the source drawing and component placement.',
            *(row.get('source_conflicts') or []),
            *(row.get('reference_review_notes') or []),
            *result.get('comparison', {}).get('notes', []),
        ]
        if result.get('comparison', {}).get('needs_ocr') and not row.get(
            'reference_model_unconfirmed'
        ):
            reasons.append(
                'Enable Read scanned PDFs and compare again to read the remaining scanned pages.'
            )
        self._table_rows['review'] = self._fill_review_table(
            self.tables['review'],
            {
                'document': [
                    dict(
                        category='Report reference',
                        display_value=status,
                        reason=reason,
                    )
                    for reason in dict.fromkeys(reasons)
                ]
            },
        )
        self.tabs.select(self.tables['review'].master)

    def _set_caveats(self, text):
        label = self.__dict__.get('detail_caveats')
        if label is None:
            return  # headless callers build only part of the window
        label.configure(text=text)
        label.grid() if text else label.grid_remove()

    def show_selected(self, _event=None):
        from comparison.report_verification import MATCH_STATUSES, report_result_status

        selection = self.result_tree.selection()
        if not selection:
            return
        selected = self.result_lookup.get(selection[0])
        if selected is None:
            return
        result, detail_name = selected
        self._set_caveats('')
        if detail_name is None:
            self._show_unlinked_part(result)
            return
        overview = selection[0] in self.detail_nodes
        if overview and not any(
            not r.get('error')
            for r in self.__dict__.get('detail_results', {}).get(
                detail_name, [result]
            )
            if r is not None
        ):
            self._show_unmatched_detail(detail_name)
            return
        if result is None:
            return
        if result['error']:
            if (
                detail_name
                in result.get('comparison', {}).get('source_details', [])
                or result.get('report_row', {}).get('component_type')
                or result.get('report_row', {})
                .get('bom', {})
                .get('component_type')
            ):
                self._show_unmatched_detail(detail_name)
                row = result['report_row']
                source_name = self.panel_data['details'][detail_name].get(
                    'detail_name', detail_name
                )
                link = (
                    row.get('detail_links', {})
                    .get('details', {})
                    .get(source_name, {})
                )
                self.detail_title.configure(
                    text=f"{detail_name}: {link.get('role') or row['bom'].get('description', '')} - {report_result_status(result, detail_name)}"
                )
                self.part_image_label.set_message(result['error'])
                return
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
        related = self.__dict__.get('detail_results', {}).get(
            detail_name, self.results
        )
        combined = combine_detail_matches(
            [result] if 'report_row' in result and not overview else related,
            detail_name,
        )
        # The detail row sums up every part, so it says what the list says.
        shown_status = (
            self.result_tree.item(selection[0], 'values')[0]
            if overview and 'report_row' in result
            else None
        )
        title = (
            f'{detail_name}: {shown_status or self._detail_statuses()[detail_name]} — matches across related parts'
            if overview
            else f"{detail_name} → {result['part']['part_number']}: {detail['status']}{scope}"
        )
        if 'report_row' in result:
            title += (
                ' — report reference; model and pages confirmed, physical placement not checked'
                if result['report_row'].get('reference_model_confirmation')
                else ' — report reference'
            )
        self.detail_title.configure(text=title)
        line = still_to_confirm(result, detail, overview)
        if shown_status and shown_status != 'VALUES MATCH':
            # The tabs cover one part at a time, so name the ones holding it back.
            waiting = [
                f"{self.result_tree.item(node, 'text').split(' | Item')[0]}: {self.result_tree.item(node, 'values')[0]}"
                for node in self.result_tree.get_children(selection[0])
                if self.result_tree.item(node, 'values')[0] != 'VALUES MATCH'
            ]
            line = '\n'.join(filter(None, ['; '.join(waiting), line]))
        self._set_caveats(line)
        layout = (
            panel_layout(
                self.panel_data['details'][detail_name], [result['part']]
            )
            if 'report_row' in result
            else self._panel_layout(detail_name)
        )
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
            self.part_image_label.set_message(
                f"Preview unavailable\n{result.get('preview_error', '')}"
            )
        self._table_rows['matched'] = self._fill_combined_matches(
            self.tables['matched'], combined
        )
        if overview:
            assignment_report = (
                None
                if 'report_row' in result
                else self.component_reports.get(detail_name)
            )
            if assignment_report:
                missing = combine_assigned_detail_missing(
                    self.panel_data,
                    detail_name,
                    self.component_assignments.get(detail_name, {}),
                    assignment_report,
                )
            else:
                missing = combine_detail_missing(related, detail_name)
            self._table_rows['missing'] = self._fill_table(
                self.tables['missing'], missing
            )
        else:
            self._table_rows['missing'] = self._fill_table(
                self.tables['missing'], detail['missing_from_part']
            )
        quality = dict(detail.get('panel_quality', {}))
        # Relevant PDF readings are the candidates of pending rows, which
        # already show their reasons and highlight them; listing them again
        # here duplicated every value.
        quality['unresolved'] = [
            dict(item, _source_side='panel')
            for item in quality.get('unresolved', [])
        ]
        # The line under the title cannot vouch for these, so name them here.
        quality['document'] = [
            {
                'category': 'Panel size',
                'display_value': reason,
                'reason': 'Check this size against the part',
            }
            for reason in detail.get('review_reasons', [])
            if reason.startswith(UNMATCHED_SIZES)
        ]
        quality['document'].extend(
            dict(
                category='Coverage',
                display_value=note,
                reason='Review source coverage before relying on the complete project result',
            )
            for note in [
                *result['comparison'].get('notes', []),
                *[
                    f'Unchecked DXF sheet: {path}'
                    for path in self.__dict__.get('panel_data', {}).get('coverage', {}).get(
                        'unchecked_sources', []
                    )
                ],
                *self.__dict__.get('panel_data', {}).get('coverage', {}).get('issues', []),
            ]
            if not note.startswith(SUMMARISED_NOTES)
        )
        quality['document'].extend(
            {
                'category': 'Source conflict',
                'display_value': reason,
                'reason': 'Confirm the correct model and source before approval',
            }
            for reason in result.get('report_row', {}).get('source_conflicts')
            or []
        )
        quality['document'].extend(
            {
                'category': 'Report PDF review',
                'display_value': reason,
                'reason': 'Confirm the model, mounting drawing and selected pages',
            }
            for reason in result.get('report_row', {}).get(
                'reference_review_notes', []
            )
            if not reason.startswith(SUMMARISED_NOTES)
        )
        if result['comparison'].get('ocr_error'):
            quality['document'].append(
                {
                    'category': 'Scan OCR',
                    'display_value': result['comparison']['ocr_error'],
                    'reason': 'Readable values are retained; scan OCR must be retried',
                }
            )
        self._table_rows['review'] = self._fill_review_table(
            self.tables['review'],
            quality,
            detail.get('pending_review', {}),
            detail.get('extra_in_part', {}),
        )
        # Nothing to review and nothing missing: say only that the values match.
        if (
            'report_row' in result
            and not self._table_rows.get('review')
            and not self._table_rows.get('missing')
            and (shown_status or report_result_status(result, detail_name))
            == 'VALUES MATCH'
        ):
            name = detail_name if overview else f"{detail_name} → {result['part']['part_number']}"
            self.detail_title.configure(text=f'{name}: VALUES MATCH')
            self._set_caveats('')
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
        if self.__dict__.get('comparison_running'):
            self.status_label.configure(
                text='Finish or cancel verification before editing measurements.'
            )
            return
        selection = self.result_tree.selection()
        selected = self.result_lookup.get(selection[0]) if selection else None
        if not selected or selected[0] is None or selected[0].get('error'):
            messagebox.showinfo(
                'Manual correction', 'Select a detail or part first.'
            )
            return
        result, name = selected
        opened_panel = self.panel_data

        def check_still_current():
            # Not modal, so drawings can be reloaded while this is open.
            if self.panel_data is not opened_panel or not any(
                r is result for r in self.results
            ):
                raise ValueError(STALE_CORRECTION)

        window = tk.Toplevel(self)
        window.title(f'Manual correction — {name}')
        window.transient(self)
        window.columnconfigure(1, weight=1)
        from comparison.bom_measurement_checks import with_twin_units

        choices = {}
        for target, document in [
            ('Panel', self.panel_data['details'][name]),
            ('Part', with_twin_units(result['part'])),
        ]:
            for section in (
                'measurements',
                'unresolved_dimensions',
                'invalid_measurements',
                'unverified_measurements',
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
        model_confirmed = tk.BooleanVar(value=False)
        if 'report_row' in result:
            ttk.Checkbutton(
                window,
                text='I also checked the model and page in this report PDF (clears its reference review)',
                variable=model_confirmed,
            ).grid(row=10, column=0, columnspan=2, sticky='w', padx=10)

        def assign_measure():
            try:
                check_still_current()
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
                if key == 'quantity' and item.get('quantity_unresolved'):
                    value = None
                if isinstance(field, ttk.Combobox):
                    field.set(value or '')
                else:
                    field.delete(0, 'end')
                    field.insert(
                        0,
                        '' if value is None or key == 'reason' else str(value),
                    )
            confirmed.set(False)
            # Report rows keep their own rules; owner assignment would bypass them.
            is_panel_measure = target == 'Panel' and 'report_row' not in result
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
                    text='Owner assignment is not available for imported reports.'
                    if 'report_row' in result
                    else 'Part measurements cannot own panel requirements.'
                )

        selector.bind('<<ComboboxSelected>>', choose)
        if choices:
            selector.current(0)
            # Start on the PDF reading behind the pending row selected in Review.
            picked = self.tables['review'].selection() if 'review' in self.tables else ()
            source = self._table_rows.get('review', {}).get(picked[0]) if picked else None
            wanted = {
                c.get('id') for c in (source or {}).get('item', {}).get('candidates', [])
            } - {None}
            for position, (target, _, _, item) in enumerate(choices.values()):
                if target == 'Part' and item.get('id') in wanted:
                    selector.current(position)
                    break
            choose()

        def apply():
            try:
                check_still_current()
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
                    result=result,
                    model_confirmed=model_confirmed.get(),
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
        *,
        result=None,
        model_confirmed=False,
    ):
        validate_panel_sources(self.panel_data)
        # Report rows can share one PDF, so prefer the exact selected result.
        position = next(
            i
            for i, r in enumerate(self.results)
            if (r is result if result is not None else r['path'] == part_path)
            and not r.get('error')
        )
        result = self.results[position]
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
            records[position]['part'] = corrected
        if model_confirmed:
            row = records[position].get('report_row')
            if row is None:
                raise ValueError('Only report rows have a reference model to confirm')
            if confirmed is not True or not reason.strip():
                raise ValueError('Confirm the source and provide a reason')
            # Checking the model and page is the page-coverage confirmation for this PDF.
            records[position]['part'] = dict(
                records[position]['part'], coverage_confirmed=True
            )
            records[position]['report_row'] = dict(
                row,
                reference_review_required=False,
                reference_model_unconfirmed=False,
                reference_review_notes=[],
                reference_model_confirmation=dict(
                    corrected['manual_corrections'][-1], kind='model_and_pages'
                ),
            )
        verified = self.__dict__.get('_reviewed_detail_parts', {}).get('parts')
        # Unassigned parts carry no marker; a fresh comparison leaves none at all.
        if verified and any(
            'reviewed_detail_assignment' in r.get('comparison', {})
            for r in records
        ):
            from detail_assignment_ui import compare_selected

            # Recompare exactly as "Verify assigned details" did: same links, same report rules.
            records = compare_selected(
                panel, records, verified, self.comparison_mode, self.comparison_scope
            )
        else:
            for record in records:
                if record.get('error'):
                    continue
                fresh = compare_record(
                    panel,
                    record,
                    comparison_mode=self.comparison_mode,
                    comparison_scope=self.comparison_scope,
                )
                old = record.get('comparison', {})
                # Page coverage, OCR flags and notes survive the recalculation.
                record['comparison'] = dict(old, **fresh)
                notes = list(
                    dict.fromkeys([*old.get('notes', []), *fresh.get('notes', [])])
                )
                if notes:
                    record['comparison']['notes'] = notes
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
                'sha256': panel_digest(self._selected_panel_paths()),
                'details': deepcopy(panel['details']),
            }
        elif (
            target == 'Part'
            and 'report_row' not in result
            and Path(part_path).is_file()
        ):
            # shortcut: report-row approvals last for the session and the saved JSON, not a re-prepare;
            # snapshots are keyed by path and rows can share a PDF. Key by row id to keep them.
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
        selected = self.result_lookup.get(selection[0])
        if selected is None or selected[0] is None:
            return
        result, _ = selected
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
                and (
                    'report_row_id' not in item
                    or (
                        candidate.get('report_row', {}).get('id')
                        == item['report_row_id']
                        and candidate.get('comparison', {}).get('pdf_pages')
                        == item.get('pdf_pages')
                    )
                )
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
            values = result['part'].get(section, [])
            if 'report_row' in result:
                values = values + result['part'].get(
                    'unresolved_dimensions', []
                )
            evidence = [
                candidate
                for candidate in values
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
                    Path(
                        detail.get('source', {}).get(
                            'cad_file', self.panel_path
                        )
                    ),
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
        if isinstance(label, ZoomablePreview):
            label.show_png(data)
            return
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
                values=_one_line((
                    label,
                    value,
                    item.get('unit', ''),
                    item.get('quantity', 1),
                )),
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
                    values=_one_line((category, value, unit, item['count'], source)),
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
                '', 'end', values=_one_line((category, value, unit, item['count']))
            )
            row_sources[row] = {'kind': 'measurements', 'item': item}
        for item in section.get('threads', []):
            thread, quantity = item['key']
            row = table.insert(
                '',
                'end',
                values=_one_line((
                    'thread',
                    thread,
                    f'quantity {quantity}',
                    item['count'],
                )),
            )
            row_sources[row] = {'kind': 'threads', 'item': item}
        return row_sources

    @staticmethod
    def _fill_review_table(table, quality, pending=None, additional=None):
        row_sources = {}
        for item in table.get_children():
            table.delete(item)

        def reason_for(item, review_reason):
            # The PDF readings behind a pending row keep their own reasons here, once.
            notes = dict.fromkeys(
                c['reason'] for c in item.get('candidates', []) if c.get('reason')
            )
            return '; '.join([review_reason, *notes])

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
                    values=_one_line((
                        category,
                        item.get('display_value', value),
                        unit,
                        item.get('count', 1),
                        reason_for(item, review_reason),
                    )),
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
                    values=_one_line((
                        'thread',
                        thread,
                        f'quantity {quantity}',
                        item.get('count', 1),
                        reason_for(item, review_reason),
                    )),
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
                    values=_one_line((
                        item.get('category', group),
                        value,
                        item.get('unit', ''),
                        'Unknown' if item.get('quantity_unresolved') else item.get('quantity', item.get('count', 1)),
                        reason,
                    )),
                )
                row_sources[row] = {'kind': 'quality', 'item': item}
        return row_sources

    def save_report(self):
        try:
            validate_panel_sources(self.__dict__.get('panel_data', {}))
        except (ValueError, OSError) as error:
            messagebox.showerror(
                'Cannot save comparison', str(error), parent=self
            )
            return
        path = filedialog.asksaveasfilename(
            title='Save comparison report',
            defaultextension='.json',
            filetypes=(('JSON', '*.json'),),
        )
        if not path:
            return
        try:
            self._write_report(path)
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror(
                'Cannot save comparison', str(error), parent=self
            )
            return
        self.status_label.configure(text=f'Report saved: {path}')

    def _write_report(self, path):
        target = Path(path).resolve()
        inputs = [
            *self._selected_panel_paths(), *self.part_paths,
            *self.pdf_review_sources.values(), self.verification_report_path,
        ]
        for result in self.results:
            part = result.get('part', {})
            inputs.extend([
                result['path'], result.get('report_path'),
                part.get('source', {}).get('pdf_file'),
                part.get('source', {}).get('cad_file'),
                part.get('review_import', {}).get('extraction_file'),
                part.get('review_import', {}).get('decisions_file'),
            ])
        if target.suffix.lower() != '.json' or target in {Path(p).resolve() for p in inputs if p}:
            raise ValueError('Choose a JSON report path separate from the source and part files.')
        report_mode = bool(self.results and 'report_row' in self.results[0])
        report = {
            'panel': str(self.panel_path),
            'panel_sha256': panel_digest(self._selected_panel_paths()),
            'panels': [
                {'path': str(p), 'sha256': file_digest(p)}
                for p in self._selected_panel_paths()
            ],
            'panel_coverage': self.__dict__.get('panel_data', {}).get(
                'coverage', {}
            ),
            'reviewed_detail_parts': self.__dict__.get('_reviewed_detail_parts', {}),
            'detail_sources': {
                name: detail.get('source', {'cad_file': str(self.panel_path)})
                for name, detail in self.panel_data['details'].items()
            }
            if self.__dict__.get('panel_data')
            else {},
            # Report rows can be approved too; keep the audit trail in both modes.
            'manual_corrections': self.manual_corrections,
            'comparison_scope': 'all' if report_mode else self.comparison_scope,
            'panel_layout': {}
            if report_mode
            else {
                name: self._panel_layout(name)
                for name in self._detail_statuses()
            },
            'component_assignments': {}
            if report_mode
            else self.component_assignments,
            'assignment_part_sha256': {} if report_mode else self.__dict__.get(
                '_assignment_part_sha256', {}
            ),
            'component_reports': {} if report_mode else self.component_reports,
            'unreviewed_component_assignments': []
            if report_mode
            else sorted(self.__dict__.get('_unreviewed_assignments', set())),
            'discovery_tree': None if report_mode else self.discovery_tree,
            'bom_pdf_inventory': None
            if report_mode
            else self.__dict__.get('bom_pdf_inventory'),
            'detail_statuses': {} if report_mode else self._detail_statuses(),
            'detail_matches': {}
            if report_mode
            else {
                name: combine_detail_matches(self.results, name)
                for name in self._detail_statuses()
            },
            'parts': [
                dict(
                    {'path': result['path'], 'error': result['error']}
                    if result['error']
                    else {
                        'path': result['path'],
                        'comparison': result['comparison'],
                    },
                    **(
                        {
                            key: result[key]
                            for key in (
                                'report_row',
                                'report_path',
                                'report_sha256',
                            )
                        }
                        if 'report_row' in result
                        else {}
                    ),
                )
                for result in self.results
            ],
        }
        save_progress(report, target)


if __name__ == '__main__':
    app = PanelPartApp()
    import sys
    from input.pdf_folder_index import prune_stale_pdf_cache

    threading.Thread(
        target=prune_stale_pdf_cache,
        args=(app_cache_root() / 'PanelPartVerification' / 'pdf-cache',),
        daemon=True,
    ).start()

    if len(sys.argv) == 3 and sys.argv[1] == '--bom-smoke':
        from release_smoke import start_bom_smoke

        start_bom_smoke(app, sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == '--workflow-smoke':
        from release_smoke import start_workflow_smoke

        start_workflow_smoke(app, sys.argv[2])
    elif (
        len(sys.argv) == 5
        and sys.argv[1] == '--verify-report'
        and sys.argv[3] == '--panel'
    ):
        app.choose_panel([sys.argv[4]])
        app.after_idle(lambda: app.import_verification_report(sys.argv[2]))
    app.mainloop()
