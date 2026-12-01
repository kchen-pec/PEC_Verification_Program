"""Review part-to-detail placement before calculating compatibility."""

from copy import deepcopy
from pathlib import Path
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from drawing_preview import ZoomablePreview
from pdf_open_ui import open_pdf
from input.pdf_dimensions import file_digest
from input.panels import panel_digest, validate_panel_sources, detail_sort_key


def assignment_key(result):
    return repr((result['path'], result.get('prepared_sha256'),
                 result.get('report_row', {}).get('id'),
                 result.get('report_row', {}).get('reference_pdf', {}).get('pages')))


def compare_selected(panel, results, assignments, mode, scope):
    """Only explicit links enter comparison; validate prepared sources first."""
    from comparison.detail_part import compare_all_details
    from comparison.report_verification import compare_report_part
    from comparison.bom_measurement_checks import numeric_part

    validate_panel_sources(panel)
    for result in results:
        if result.get('error'):
            continue
        if file_digest(result['path']) != result['prepared_sha256']:
            raise ValueError('Part drawing changed; prepare and assign the drawings again.')
        if result.get('report_path') and file_digest(result['report_path']) != result['report_sha256']:
            raise ValueError('All Parts report changed; import it again.')
    output = deepcopy(results)
    for result in output:
        if result.get('error'):
            continue
        names = assignments.get(assignment_key(result), [])
        if any(name not in panel['details'] for name in names):
            raise ValueError('An assigned detail no longer exists; prepare the drawings again.')
        metadata = result.get('comparison', {})
        if not names:
            result['comparison'] = dict(metadata, results={}, matching_details=[],
                                        status='REVIEW', source_details=[],
                                        notes=['Unassigned part: no detail verification performed.'])
            continue
        selected = dict(panel, details={name: panel['details'][name] for name in names})
        if 'report_row' in result:
            row = deepcopy(result['report_row'])
            row.pop('detail_links', None)
            part, numeric = numeric_part(result['part'], all_dimensions=True)
            comparison = compare_report_part(selected, part, row,
                comparison_mode='displayed_values' if numeric else 'verified')
            if row.get('verification_excluded_reason'):
                # Keep the explicit assignment visible without comparing the disputed model.
                empty = dict(part, measurements=[], unresolved_dimensions=[],
                             thread_callouts=[], invalid_measurements=[],
                             unverified_measurements=[], hole_callouts=[])
                comparison = compare_all_details(selected, empty, comparison_mode='verified')
                comparison['status'] = 'REVIEW'
                comparison['matching_details'] = []
                for check in comparison['results'].values():
                    check.update(status='REVIEW', requirements_satisfied=False,
                                 geometry_verified=False)
                    check.setdefault('notes', []).append(row['verification_excluded_reason'])
        else:
            comparison = compare_all_details(selected, result['part'],
                comparison_mode=mode, comparison_scope='all')
        result['comparison'] = dict(metadata, **comparison)
        result['comparison']['reviewed_detail_assignment'] = list(names)
    validate_panel_sources(panel)
    return output


def assign_before_verification(app):
    # Read the DXFs before opening the modal window so a read error leaves no half-built dialog.
    signature = panel_digest(app._selected_panel_paths())
    window = tk.Toplevel(app)
    window.title('Assign parts to details before verification')
    window.geometry('1180x760')
    window.transient(app)
    window.grab_set()
    window.columnconfigure((1, 2), weight=1)
    window.rowconfigure(2, weight=1)
    ttk.Label(window, text='Select a detail, then select all parts that belong to it. '
              'Click each part to select or deselect it; multiple parts can belong to one detail. Unassigned parts remain unverified.').grid(
                  row=0, column=0, columnspan=3, sticky='w', padx=12, pady=10)
    details = sorted(app.panel_data['details'], key=detail_sort_key)
    valid = [(i, r) for i, r in enumerate(app.results) if not r.get('error')]
    previous = app.__dict__.get('_reviewed_detail_parts', {})
    links = deepcopy(previous.get('parts', {})) if previous.get('panel_sha256') == signature else {}
    current = [None]
    detail_list = tk.Listbox(window, exportselection=False, width=28)
    detail_list.grid(row=1, column=0, rowspan=2, sticky='nsew', padx=10)
    for name in details:
        detail_list.insert('end', name)
    part_list = tk.Listbox(window, selectmode='multiple', exportselection=False, height=14)
    part_list.grid(row=1, column=1, columnspan=2, sticky='ew', padx=10)
    for _, result in valid:
        row = result.get('report_row', {})
        tags = ', '.join(row.get('outline_tags', []))
        pages = row.get('reference_pdf', {}).get('pages')
        page_label = f' | pages {", ".join(map(str, pages))}' if pages else ''
        part_list.insert('end', f"{tags}  {result['part'].get('part_number', '')} | {Path(result['path']).name}{page_label}")
    panel_preview, part_preview = ZoomablePreview(window), ZoomablePreview(window)
    panel_preview.grid(row=2, column=1, sticky='nsew', padx=5, pady=8)
    part_preview.grid(row=2, column=2, sticky='nsew', padx=5, pady=8)

    def remember():
        if current[0] is None:
            return
        selected = set(part_list.curselection())
        for index, (_, result) in enumerate(valid):
            key = assignment_key(result)
            names = [n for n in links.get(key, []) if n != current[0]]
            if index in selected:
                names.append(current[0])
            links[key] = names

    def show_part(_event=None):
        selected = part_list.curselection()
        if selected:
            result = valid[selected[-1]][1]
            if result.get('part_image'):
                part_preview.show_png(result['part_image'])
            else:
                part_preview.set_message(result.get('preview_error') or 'No preview available')
        else:
            part_preview.set_message('Select a part to inspect its drawing')

    def show_detail(_event=None):
        remember()
        selected = detail_list.curselection()
        if not selected:
            return
        current[0] = details[selected[0]]
        previous_button.configure(state='normal' if selected[0] > 0 else 'disabled')
        next_button.configure(state='normal' if selected[0] + 1 < len(details) else 'disabled')
        part_list.selection_clear(0, 'end')
        for index, (_, result) in enumerate(valid):
            if current[0] in links.get(assignment_key(result), []):
                part_list.selection_set(index)
        image = app.panel_images.get(current[0])
        if image:
            panel_preview.show_png(image)
        else:
            panel_preview.set_message('No detail preview available')
        show_part()

    def move_detail(step):
        selected = detail_list.curselection()
        if not selected or not 0 <= selected[0] + step < len(details):
            return
        index = selected[0] + step
        detail_list.selection_clear(0, 'end')
        detail_list.selection_set(index)
        detail_list.activate(index)
        detail_list.see(index)
        show_detail()

    def verify():
        remember()
        active = {assignment_key(r): links.get(assignment_key(r), []) for _, r in valid}
        if not any(active.values()):
            messagebox.showinfo('Assign parts first', 'Select at least one part for a detail.', parent=window)
            return
        app._reviewed_detail_parts = dict(panel_sha256=signature, parts=active)
        window.destroy()
        app.comparison_running = True
        app.compare_button.configure(state='disabled')
        app.assign_button.configure(state='disabled')
        # Same lockout as start_comparison: _poll_worker resets the PDF cancel handle when this finishes.
        app.pdf_button.configure(state='disabled')
        if app.__dict__.get('verification_import_button') is not None:
            app.verification_import_button.configure(state='disabled')
        app.progress.start(10)
        app.status_label.configure(text='Verifying assigned details...')

        def run():
            try:
                results = compare_selected(app.panel_data, app.results, active,
                    app.comparison_mode, app.comparison_scope)
                app.worker_messages.put(('done', app.panel_data, app.panel_images, results))
            except Exception as error:
                app.worker_messages.put(('fatal', str(error)))
        threading.Thread(target=run, daemon=True).start()
        app.after(100, app._poll_worker)

    def open_outline():
        path = filedialog.askopenfilename(parent=window, title='Open outline for visual reference',
                                         filetypes=(('Outline PDF', '*.pdf'),))
        if path:
            open_pdf(path, window)

    detail_list.bind('<<ListboxSelect>>', show_detail)
    part_list.bind('<<ListboxSelect>>', show_part)
    ttk.Button(window, text='Open outline reference', command=open_outline).grid(row=3, column=0, pady=10)
    navigation = ttk.Frame(window)
    navigation.grid(row=3, column=1, sticky='e', padx=12, pady=10)
    previous_button = ttk.Button(navigation, text='Previous Detail', command=lambda: move_detail(-1), state='disabled')
    previous_button.pack(side='left', padx=4)
    next_button = ttk.Button(navigation, text='Next Detail', command=lambda: move_detail(1), state='disabled')
    next_button.pack(side='left', padx=4)
    ttk.Button(window, text='Verify assigned details', command=verify).grid(row=3, column=2, sticky='e', padx=12, pady=10)
    if details:
        detail_list.selection_set(0)
        show_detail()
