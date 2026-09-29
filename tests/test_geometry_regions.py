"""Geometry ownership must not depend on caption direction or uniqueness."""

import tempfile
import unittest
from pathlib import Path

import ezdxf

from input.dxf import extract_dxf
from grouping.details import extract_detail_measurements


class GeometryRegionsTests(unittest.TestCase):

    def extract(self, build):
        doc = ezdxf.new()
        build(doc.modelspace())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'regions.dxf'
            doc.saveas(path)
            return extract_detail_measurements(extract_dxf(path))['details']

    def test_caption_on_every_side_and_inside(self):
        for position in [(0, -2), (0, 6), (-4, 2), (6, 2), (1, 2)]:
            with self.subTest(position=position):
                handles = []

                def build(m):
                    handles.append(
                        m.add_lwpolyline(
                            [(0, 0), (5, 0), (5, 5), (0, 5)], close=True
                        ).dxf.handle
                    )
                    m.add_text(
                        'DETAIL A',
                        dxfattribs={'insert': position, 'height': 0.4},
                    )
                    m.add_text(
                        '5.00', dxfattribs={'insert': (2, -0.6), 'height': 0.3}
                    )

                detail = self.extract(build)['DETAIL A']
                self.assertIn(handles[0], detail['screenshot_entity_handles'])
                self.assertEqual(
                    detail['geometry_region'],
                    {'x0': 0, 'y0': 0, 'x1': 5, 'y1': 5},
                )
                self.assertEqual(
                    [m['value'] for m in detail['measurements']], [5.0]
                )

    def test_duplicate_labels_survive(self):
        def build(m):
            for x in [0, 30]:
                m.add_circle((x, 0), 2)
                m.add_text(
                    'DETAIL E', dxfattribs={'insert': (x, -3), 'height': 0.4}
                )

        details = self.extract(build)
        self.assertEqual(len(details), 2)
        self.assertEqual(len({d['region_id'] for d in details.values()}), 2)
        self.assertTrue(
            all(d['candidate_labels'] == ['DETAIL E'] for d in details.values())
        )

    def test_multiple_labels_require_review(self):
        def build(m):
            m.add_circle((0, 0), 5)
            for text, y in [('DETAIL M', 1), ('DETAIL M1', -1)]:
                m.add_text(text, dxfattribs={'insert': (0, y), 'height': 0.4})

        details = list(self.extract(build).values())
        self.assertEqual(len(details), 1)
        self.assertEqual(
            details[0]['candidate_labels'], ['DETAIL M', 'DETAIL M1']
        )
        self.assertEqual(details[0]['status'], 'REVIEW')

    def test_long_text_does_not_bridge_regions(self):
        def build(m):
            for label, x in [('A', 0), ('B', 20)]:
                m.add_circle((x, 0), 2)
                m.add_text(
                    'DETAIL ' + label,
                    dxfattribs={'insert': (x, -3), 'height': 0.4},
                )
            m.add_text(
                'LONG CALLOUT ' * 10,
                dxfattribs={'insert': (0, 0), 'height': 0.4},
            )

        details = self.extract(build)
        self.assertEqual(len(details), 2)
        self.assertLess(
            details['DETAIL A']['geometry_region']['x1'],
            details['DETAIL B']['geometry_region']['x0'],
        )

    def test_spline_has_native_bounds(self):
        def build(m):
            m.add_spline([(0, 0), (2, 3), (4, 0)])
            m.add_text(
                'DETAIL S', dxfattribs={'insert': (0, -1), 'height': 0.4}
            )

        self.assertIsNotNone(self.extract(build)['DETAIL S']['geometry_region'])

    def test_detached_arrow_does_not_replace_view(self):
        def build(m):
            m.add_lwpolyline([(0, 3), (20, 3), (20, 23), (0, 23)], close=True)
            m.add_lwpolyline([(3, 2.8), (4, 4), (3, 5)], close=True)
            m.add_text('DETAIL E', dxfattribs={'insert': (0, 0), 'height': 0.5})

        detail = self.extract(build)['DETAIL E']
        self.assertEqual(detail['geometry_region']['x1'], 20)
