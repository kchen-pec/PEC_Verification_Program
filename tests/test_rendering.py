"""Display-only image crop tests."""

from pathlib import Path
import tempfile
import unittest

import cv2
import ezdxf
import numpy as np
import pymupdf

from rendering.drawing import _tighten_to_visible_ink, render_drawing_png


class RenderingTests(unittest.TestCase):
    def test_visual_crop_removes_whitespace_without_changing_ink(self):
        image = np.full((200, 300, 3), 255, dtype=np.uint8)
        cv2.rectangle(image, (120, 80), (180, 120), (0, 0, 0), 2)
        success, encoded = cv2.imencode(".png", image)
        self.assertTrue(success)
        cropped = cv2.imdecode(
            np.frombuffer(_tighten_to_visible_ink(encoded.tobytes(), padding=5), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )
        self.assertLess(cropped.shape[0], image.shape[0])
        self.assertLess(cropped.shape[1], image.shape[1])
        self.assertLess(int(cropped.min()), 10)

    def test_dxf_source_handle_is_overdrawn_in_highlight_color(self):
        with tempfile.TemporaryDirectory() as folder:
            document = ezdxf.new()
            line = document.modelspace().add_line((0, 0), (10, 10))
            path = Path(folder) / 'part.dxf'
            document.saveas(path)

            png = render_drawing_png(path, highlight_handles=[line.dxf.handle])

        image = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_COLOR)
        red = ((image[:, :, 2] > 120) & (image[:, :, 2] > image[:, :, 1] * 1.35)
               & (image[:, :, 2] > image[:, :, 0] * 1.2))
        self.assertTrue(red.any())

    def test_pdf_source_bbox_highlights_the_selected_page(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'part.pdf'
            document = pymupdf.open()
            document.new_page(width=200, height=200)
            document.new_page(width=200, height=200)
            document.save(path)
            document.close()

            png = render_drawing_png(path, page_number=2, highlight_bbox=[40, 40, 100, 100])

        image = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_COLOR)
        red = ((image[:, :, 2] > 120) & (image[:, :, 2] > image[:, :, 1] * 1.15)
               & (image[:, :, 2] > image[:, :, 0] * 1.15))
        self.assertTrue(red.any())


if __name__ == "__main__":
    unittest.main()
