"""Shared zoom and pan drawing preview."""

from io import BytesIO
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk


class ZoomablePreview(ttk.Frame):
    """Display a drawing preview with fit, zoom, and drag-to-pan controls."""

    def __init__(self, parent):
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.source_image = None
        self.photo = None
        self.zoom = 1.0
        self.rendered_width = 1
        self.rendered_height = 1
        self.hotspots = []
        self.on_hotspot = None
        self._press = None
        self._dragged = False
        self._resize_id = None
        self.bind('<Destroy>', self._destroyed, add='+')

        controls = ttk.Frame(self)
        controls.grid(row=0, column=0, sticky='ew', pady=(0, 4))
        ttk.Button(
            controls, text='-', width=3, command=lambda: self.zoom_by(0.8)
        ).pack(side='left')
        self.zoom_label = ttk.Label(
            controls, text='100%', width=6, anchor='center'
        )
        self.zoom_label.pack(side='left', padx=3)
        ttk.Button(
            controls, text='+', width=3, command=lambda: self.zoom_by(1.25)
        ).pack(side='left')
        ttk.Button(controls, text='Fit', command=self.fit).pack(
            side='left', padx=(4, 0)
        )
        ttk.Label(controls, text='Drag to pan; Ctrl + wheel to zoom').pack(
            side='left', padx=(8, 0)
        )

        self.canvas = tk.Canvas(
            self,
            background='#f4f6f9',
            highlightthickness=1,
            highlightbackground='#d7dee8',
            cursor='hand2',
        )
        self.canvas.grid(row=1, column=0, sticky='nsew')
        self.canvas.bind('<Configure>', self._on_canvas_resize)
        self.canvas.bind('<ButtonPress-1>', self._pan_start)
        self.canvas.bind('<B1-Motion>', self._pan_drag)
        self.canvas.bind('<ButtonRelease-1>', self._click_release)
        self.canvas.bind('<Control-MouseWheel>', self._on_mousewheel)

    def show_png(self, data):
        """Load a PNG preview and reset its zoom and position."""
        with Image.open(BytesIO(data)) as image:
            self.source_image = image.convert('RGB')
        self.photo = None
        self.zoom = 1.0
        self._render_image(reset_position=True)

    def set_message(self, message):
        """Replace the drawing with a short preview status message."""
        self._cancel_resize()
        self.source_image = None
        self.hotspots = []
        self.on_hotspot = None
        self.photo = None
        self.canvas.delete('all')
        self.canvas.create_text(
            12,
            12,
            anchor='nw',
            text=message,
            fill='#526174',
            width=max(self.canvas.winfo_width() - 24, 100),
        )

    def fit(self):
        """Fit the whole image inside the preview."""
        self.zoom = 1.0
        self._render_image(reset_position=True)

    def zoom_by(self, factor, anchor=None):
        """Zoom around the preview center or a supplied canvas point."""
        if self.source_image is None:
            return

        view_width = max(self.canvas.winfo_width(), 1)
        view_height = max(self.canvas.winfo_height(), 1)
        anchor_x, anchor_y = anchor or (view_width / 2, view_height / 2)
        image_x = self.canvas.canvasx(anchor_x)
        image_y = self.canvas.canvasy(anchor_y)
        fraction_x = image_x / max(self.rendered_width, 1)
        fraction_y = image_y / max(self.rendered_height, 1)

        self.zoom = min(max(self.zoom * factor, 0.25), 8.0)
        self._render_image()

        # Tk scroll fractions use the full image, including the canvas offset.
        self.canvas.xview_moveto(
            min(
                max(
                    self.canvas.xview()[0]
                    + (
                        fraction_x * self.rendered_width
                        - self.canvas.canvasx(anchor_x)
                    )
                    / self.rendered_width,
                    0,
                ),
                1,
            )
        )
        self.canvas.yview_moveto(
            min(
                max(
                    self.canvas.yview()[0]
                    + (
                        fraction_y * self.rendered_height
                        - self.canvas.canvasy(anchor_y)
                    )
                    / self.rendered_height,
                    0,
                ),
                1,
            )
        )

    def _on_mousewheel(self, event):
        """Zoom at the pointer when Ctrl and the wheel are used."""
        factor = 1.25 if event.delta > 0 else 0.8
        self.zoom_by(factor, (event.x, event.y))
        return 'break'

    def _pan_start(self, event):
        self._press = (event.x, event.y)
        self._dragged = False
        self.canvas.scan_mark(event.x, event.y)

    def _pan_drag(self, event):
        if (
            self._press
            and max(
                abs(event.x - self._press[0]), abs(event.y - self._press[1])
            )
            > 4
        ):
            self._dragged = True
        self.canvas.scan_dragto(event.x, event.y, gain=1)

    def set_hotspots(self, hotspots, on_select):
        """Select only marked labels, using image fractions so zoom and pan stay accurate."""
        self.hotspots, self.on_hotspot = hotspots, on_select
        self._draw_hotspots()

    def _draw_hotspots(self):
        self.canvas.delete('hotspot')
        for marker in self.hotspots:
            x0, y0, x1, y1 = marker['bbox']
            self.canvas.create_rectangle(
                x0 * self.rendered_width,
                y0 * self.rendered_height,
                x1 * self.rendered_width,
                y1 * self.rendered_height,
                outline='#1267cc',
                width=2,
                tags='hotspot',
            )

    def _click_release(self, event):
        if (
            self._press is None
            or self._dragged
            or self.source_image is None
            or not self.on_hotspot
        ):
            return
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        hits = [
            m
            for m in self.hotspots
            if m['bbox'][0] * self.rendered_width - 3
            <= x
            <= m['bbox'][2] * self.rendered_width + 3
            and m['bbox'][1] * self.rendered_height - 3
            <= y
            <= m['bbox'][3] * self.rendered_height + 3
        ]
        self._press = None
        if len(hits) == 1:
            self.on_hotspot(hits[0]['key'])

    def _on_canvas_resize(self, _event):
        if self.source_image is not None and self._resize_id is None:
            self._resize_id = self.after(40, self._render_image)

    def _cancel_resize(self):
        if self._resize_id is not None:
            self.after_cancel(self._resize_id)
            self._resize_id = None

    def _destroyed(self, event):
        if event.widget is self:
            self._cancel_resize()

    def _render_image(self, reset_position=False):
        self._cancel_resize()
        if self.source_image is None:
            return

        view_width = max(self.canvas.winfo_width(), 1)
        view_height = max(self.canvas.winfo_height(), 1)
        fit_scale = min(
            view_width / self.source_image.width,
            view_height / self.source_image.height,
            1.0,
        )
        scale = fit_scale * self.zoom
        size = (
            max(1, round(self.source_image.width * scale)),
            max(1, round(self.source_image.height * scale)),
        )
        if self.photo is None or size != (
            self.rendered_width,
            self.rendered_height,
        ):
            self.rendered_width, self.rendered_height = size
            resized = self.source_image.resize(
                size,
                Image.Resampling.LANCZOS,
                reducing_gap=3.0,
            )
            self.photo = ImageTk.PhotoImage(resized)
            self.canvas.delete('all')
            self.canvas.create_image(0, 0, anchor='nw', image=self.photo)
            self._draw_hotspots()
            self.canvas.configure(
                scrollregion=(0, 0, self.rendered_width, self.rendered_height)
            )
        self.zoom_label.configure(text=f'{self.zoom:.0%}')
        if reset_position:
            self.canvas.xview_moveto(0)
            self.canvas.yview_moveto(0)
