"""Choose a source mounting diagram without approving its values or model."""

import tkinter as tk
from tkinter import messagebox, ttk

import pymupdf

from drawing_preview import ZoomablePreview
from input.pdf_dimensions import _native
from input.pdf_mounting import suggest_area, validate_area
from input.pdf_open import reading_pdf


def _labelled_page(result):
    """First selected page with a unique mounting label (e.g. "Drilling plan"),
    so the box is not drawn on a product photo page by default."""
    pages = result['part'].get('selected_pages') or [1]
    try:
        with reading_pdf(result['path']) as document:
            for number in pages:
                page = document[number - 1]
                page.set_rotation(0)
                if suggest_area(_native(page), page.rect.width, page.rect.height):
                    return number
    except (OSError, RuntimeError, ValueError, IndexError):
        pass
    return pages[0]


class MountingAreaDialog(tk.Toplevel):

    def __init__(self, parent, result, area, on_apply):
        super().__init__(parent)
        self.title('Mounting area — ' + result['part']['part_number'])
        self.geometry('1000x760')
        self.minsize(760, 540)
        self.transient(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.result, self.on_apply = result, on_apply
        self.box, self._start = None, None
        self.bounds, self.items = None, []
        self.page = tk.IntVar(
            value=area['page'] if area else _labelled_page(result)
        )
        self.unit = tk.StringVar(
            value=(area.get('unit') if area else None) or 'Read from drawing'
        )
        self.status = tk.StringVar()
        self.draw = tk.BooleanVar(value=True)
        controls = ttk.Frame(self, padding=8)
        controls.grid(row=0, column=0, sticky='ew')
        ttk.Label(controls, text='PDF page').pack(side='left')
        page = ttk.Combobox(
            controls,
            textvariable=self.page,
            values=list(range(1, result['part']['page_count'] + 1)),
            state='readonly',
            width=7,
        )
        page.pack(side='left', padx=6)
        page.bind('<<ComboboxSelected>>', lambda _: self._load_page())
        ttk.Checkbutton(
            controls, text='Draw area (turn off to pan)', variable=self.draw
        ).pack(side='left', padx=8)
        ttk.Button(controls, text='Suggest area', command=self._suggest).pack(
            side='left', padx=6
        )
        ttk.Label(controls, text='Units').pack(side='left', padx=(10, 4))
        ttk.Combobox(
            controls,
            textvariable=self.unit,
            values=['Read from drawing', 'inch', 'mm'],
            state='readonly',
            width=18,
        ).pack(side='left')
        self.preview = ZoomablePreview(self)
        self.preview.grid(row=1, column=0, sticky='nsew', padx=8)
        self.preview.canvas.bind('<ButtonPress-1>', self._select_start)
        self.preview.canvas.bind('<B1-Motion>', self._select_drag)
        self.preview.canvas.bind('<ButtonRelease-1>', self._select_end)
        ttk.Label(
            self,
            text='Drag around the mounting/cutout diagram. Include all needed dimensions, quantities and unit notes.\nOnly this area on this page will be read; model and placement still require review.',
            padding=8,
        ).grid(row=2, column=0, sticky='w')
        ttk.Label(
            self, textvariable=self.status, padding=(8, 0), wraplength=950
        ).grid(row=3, column=0, sticky='w')
        buttons = ttk.Frame(self, padding=8)
        buttons.grid(row=4, column=0, sticky='ew')
        ttk.Button(
            buttons,
            text='Use report pages (remove saved area)',
            command=lambda: self._apply(None),
        ).pack(side='left')
        ttk.Button(buttons, text='Cancel', command=self.destroy).pack(
            side='right'
        )
        self.apply_button = ttk.Button(
            buttons, text='Use area and compare', command=self._save
        )
        self.apply_button.pack(side='right', padx=8)
        self._load_page(area['bbox'] if area else None)

    def _load_page(self, box=None):
        self.box, self._start, self.bounds = None, None, None
        self.apply_button.configure(state='disabled')
        self.preview.set_hotspots([], None)
        try:
            with reading_pdf(self.result['path']) as document:
                page = document[self.page.get() - 1]
                page.set_rotation(0)
                self.bounds = (page.rect.width, page.rect.height)
                self.items = _native(page)
                self.items += [
                    i
                    for record in self.result['part'].get('pages', [])
                    if record['page'] == self.page.get()
                    for i in record.get('text', [])
                ]
                scale = min(1.5, 1700 / max(self.bounds))
                png = page.get_pixmap(
                    matrix=pymupdf.Matrix(scale, scale), alpha=False
                ).tobytes('png')
            self.preview.show_png(png)
            if box:
                self.box = validate_area(
                    dict(page=self.page.get(), bbox=box), self.bounds
                )['bbox']
                self.status.set(
                    'Saved mounting area. Drag a new box to adjust it.'
                )
                self._draw_box()
            else:
                self._suggest()
        except (OSError, ValueError, RuntimeError, IndexError) as error:
            self.bounds = None
            self.preview.set_message('PDF page unavailable')
            self.status.set(str(error))

    def _suggest(self):
        if self.bounds is None:
            return
        self.box = suggest_area(self.items, *self.bounds)
        self.status.set(
            'Suggested area: check the diagram and adjust the box before using it.'
            if self.box
            else 'No unique mounting label found. Draw a box around the applicable diagram.'
        )
        self._draw_box()

    def _point(self, event):
        canvas = self.preview.canvas
        return (
            max(
                0, min(1, canvas.canvasx(event.x) / self.preview.rendered_width)
            ),
            max(
                0,
                min(1, canvas.canvasy(event.y) / self.preview.rendered_height),
            ),
        )

    def _select_start(self, event):
        if not self.draw.get():
            return self.preview._pan_start(event)
        if self.bounds:
            self._start = self._point(event)
        return 'break'

    def _select_drag(self, event):
        if self._start is None:
            if not self.draw.get():
                self.preview._pan_drag(event)
            return
        x, y = self._point(event)
        a, b = self._start
        w, h = self.bounds
        self.box = [min(a, x) * w, min(b, y) * h, max(a, x) * w, max(b, y) * h]
        self._draw_box()
        return 'break'

    def _select_end(self, event):
        if self._start is None:
            return self.preview._click_release(event)
        self._select_drag(event)
        self._start = None
        self.status.set(
            'Selected area. Check that unit notes and all mounting callouts are included.'
        )
        return 'break'

    def _draw_box(self):
        valid = False
        if self.box:
            try:
                validate_area(
                    dict(page=self.page.get(), bbox=self.box), self.bounds
                )
                valid = True
            except ValueError:
                pass
        self.apply_button.configure(state='normal' if valid else 'disabled')
        w, h = self.bounds
        self.preview.set_hotspots(
            [
                dict(
                    key='mounting',
                    bbox=[
                        self.box[0] / w,
                        self.box[1] / h,
                        self.box[2] / w,
                        self.box[3] / h,
                    ],
                )
            ]
            if self.box
            else [],
            None,
        )

    def _save(self):
        try:
            area = validate_area(
                dict(
                    page=self.page.get(),
                    bbox=self.box,
                    unit=None
                    if self.unit.get() == 'Read from drawing'
                    else self.unit.get(),
                ),
                self.bounds,
            )
            self._apply(area)
        except ValueError as error:
            messagebox.showerror(
                'Invalid mounting area', str(error), parent=self
            )

    def _apply(self, area):
        try:
            self.on_apply(area)
        except (OSError, ValueError) as error:
            messagebox.showerror(
                'Cannot save mounting area', str(error), parent=self
            )
            return
        self.destroy()
