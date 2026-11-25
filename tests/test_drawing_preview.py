"""Preview interaction keeps the selected point stable and avoids repeated work."""

from io import BytesIO
import time
import tkinter as tk
from unittest.mock import patch

from PIL import Image
import pytest

from desktop_app import ZoomablePreview


def png(color):
    stream = BytesIO()
    Image.new('RGB', (1800, 1200), color).save(stream, format='PNG')
    return stream.getvalue()


@pytest.fixture
def preview():
    root = tk.Tk()
    root.geometry('700x500')
    view = ZoomablePreview(root)
    view.pack(fill='both', expand=True)
    root.update()
    view.show_png(png('white'))
    yield root, view
    root.destroy()


def drain_resize(root):
    deadline = time.monotonic() + 0.1
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.001)


def test_zoom_keeps_the_source_point_under_the_pointer(preview):
    _, view = preview
    x, y = 250, 200
    point = (
        view.canvas.canvasx(x) / view.rendered_width,
        view.canvas.canvasy(y) / view.rendered_height,
    )
    for factor in (2, 1.25, 0.8, 0.5):
        view.zoom_by(factor, (x, y))
        assert view.canvas.canvasx(x) / view.rendered_width == pytest.approx(
            point[0], abs=2 / view.rendered_width
        )
        assert view.canvas.canvasy(y) / view.rendered_height == pytest.approx(
            point[1], abs=2 / view.rendered_height
        )


def test_resize_burst_renders_once_at_the_latest_size(preview):
    root, view = preview
    with patch.object(
        view.canvas, 'winfo_width', return_value=500
    ), patch.object(
        view.source_image, 'resize', wraps=view.source_image.resize
    ) as resize:
        for _ in range(20):
            view._on_canvas_resize(None)
        drain_resize(root)
        assert resize.call_count == 1
        assert view.rendered_width == 500


def test_same_size_reuses_image_but_fit_still_resets_pan(preview):
    _, view = preview
    view.zoom_by(8)
    view.canvas.xview_moveto(0.2)
    assert view.canvas.canvasx(0) > 0
    with patch.object(
        view.source_image, 'resize', wraps=view.source_image.resize
    ) as resize:
        view.zoom_by(2)
        resize.assert_not_called()
    view.fit()
    with patch.object(
        view.source_image, 'resize', wraps=view.source_image.resize
    ) as resize:
        view.fit()
        resize.assert_not_called()
    assert abs(view.canvas.canvasx(0)) <= 1
    assert abs(view.canvas.canvasy(0)) <= 1


def test_new_same_size_source_replaces_pixels_and_updates_hotspots(preview):
    _, view = preview
    view.show_png(png('red'))
    photo = view.photo
    view.set_hotspots(
        [{'key': 'A', 'bbox': [0.25, 0.25, 0.5, 0.5]}], lambda _: None
    )
    assert len(view.canvas.find_withtag('hotspot')) == 1
    view.show_png(png('blue'))
    assert view.photo is not photo
    assert view.photo._PhotoImage__photo.get(10, 10) == (0, 0, 255)
    view.zoom_by(2)
    assert view.canvas.coords(view.canvas.find_withtag('hotspot')[0]) == [
        view.rendered_width * 0.25,
        view.rendered_height * 0.25,
        view.rendered_width * 0.5,
        view.rendered_height * 0.5,
    ]


@pytest.mark.parametrize('action', ['message', 'source', 'destroy'])
def test_pending_resize_is_discarded_when_preview_changes(preview, action):
    root, view = preview
    errors = []
    root.report_callback_exception = lambda *error: errors.append(error)
    view._on_canvas_resize(None)
    if action == 'message':
        view.set_message('Select a part')
    elif action == 'source':
        view.show_png(png('blue'))
    else:
        view.destroy()
    with patch.object(view, '_render_image') as render:
        drain_resize(root)
        render.assert_not_called()
    assert not errors
