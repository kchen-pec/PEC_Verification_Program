"""Display-only image crop tests."""

import unittest

import cv2
import numpy as np

from rendering.drawing import _tighten_to_visible_ink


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


if __name__ == "__main__":
    unittest.main()
