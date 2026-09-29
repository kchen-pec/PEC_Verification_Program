"""Regression coverage for detail captions versus full-panel references."""

from pathlib import Path
import tempfile
import unittest

import ezdxf

from input.dxf import extract_dxf, _preview_bounds
from grouping.details import extract_detail_measurements
from comparison.detail_part import compare_all_details


class DetailViewTests(unittest.TestCase):

    def test_underlined_caption_wins_over_large_panel_reference_in_either_order(
        self,
    ):
        for reference_first in (True, False):
            with self.subTest(
                reference_first=reference_first
            ), tempfile.TemporaryDirectory() as folder:
                doc = ezdxf.new()
                doc.units = 1
                model = doc.modelspace()

                def reference():
                    model.add_text(
                        'DETAIL A',
                        dxfattribs={'height': 0.6, 'insert': (50, 50)},
                    )
                    model.add_lwpolyline(
                        [(45, 45), (70, 45), (70, 100), (45, 100)], close=True
                    )

                if reference_first:
                    reference()
                title = model.add_text(
                    'DETAIL A', dxfattribs={'height': 0.9, 'insert': (0, 0)}
                )
                bounds = _preview_bounds(title)
                model.add_line(
                    (bounds['x0'], bounds['y0'] - 0.05),
                    (bounds['x1'], bounds['y0'] - 0.05),
                )
                cutout = model.add_lwpolyline(
                    [(0, 3), (5, 3), (5, 7), (0, 7)], close=True
                )
                annotation = model.add_text(
                    '5.00', dxfattribs={'height': 0.4, 'insert': (2, 7.4)}
                )
                if not reference_first:
                    reference()
                path = Path(folder) / 'drawing.dxf'
                doc.saveas(path)
                result = extract_detail_measurements(extract_dxf(path))
                detail = result['details']['DETAIL A']
                self.assertEqual(
                    detail['label_source']['handle'], title.dxf.handle
                )
                self.assertIn(
                    cutout.dxf.handle, detail['screenshot_entity_handles']
                )
                self.assertIn(
                    annotation.dxf.handle, detail['screenshot_entity_handles']
                )
                self.assertLess(detail['screenshot_region']['y1'], 12)
                self.assertTrue(
                    any(x['value'] == 5.0 for x in detail['measurements'])
                )
                self.assertFalse(detail['measurements'][0]['verified'])
                part = {
                    'purpose': 'part_measurements',
                    'part_number': 'test',
                    'measurements': [],
                }
                self.assertEqual(
                    compare_all_details(result, part)['status'], 'REVIEW'
                )


if __name__ == '__main__':
    unittest.main()
