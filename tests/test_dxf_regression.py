"""76 DXF-only regression cases, using actual generated and project DXF files.

Run: venv\\Scripts\\python.exe -m unittest discover -s tests -p test_dxf_regression.py -v
No PDF, OCR, network, or GUI dependencies are exercised by this suite.
"""

from io import BytesIO
from pathlib import Path
import tempfile
import unittest

import ezdxf
from PIL import Image

from comparison.detail_part import compare_detail_to_part
from grouping.details import extract_detail_measurements
from input.dxf import extract_dxf, _preview_bounds
from input.part import extract_part
from rendering.drawing import render_drawing_png

ROOT = Path(__file__).resolve().parents[1]


def drawing(path, texts=(), units=1, offset=(0, 0), reference_first=None):
    doc = ezdxf.new('R2010', setup=True)
    doc.units = units
    model = doc.modelspace()
    x, y = offset

    def reference():
        ref = model.add_text(
            'DETAIL A', dxfattribs={'height': 0.6, 'insert': (x + 50, y + 50)}
        )
        model.add_lwpolyline(
            [
                (x + 45, y + 45),
                (x + 75, y + 45),
                (x + 75, y + 100),
                (x + 45, y + 100),
            ],
            close=True,
        )
        return ref.dxf.handle

    ref_handle = reference() if reference_first is True else None
    title = model.add_text(
        'DETAIL A', dxfattribs={'height': 0.9, 'insert': (x, y)}
    )
    bounds = _preview_bounds(title)
    model.add_line(
        (bounds['x0'], bounds['y0'] - 0.05), (bounds['x1'], bounds['y0'] - 0.05)
    )
    cutout = model.add_lwpolyline(
        [(x, y + 3), (x + 8, y + 3), (x + 8, y + 10), (x, y + 10)], close=True
    )
    for index, text in enumerate(texts):
        model.add_text(
            text,
            dxfattribs={'height': 0.3, 'insert': (x + 1, y + 9 - index * 0.55)},
        )
    if reference_first is False:
        ref_handle = reference()
    doc.saveas(path)
    return title.dxf.handle, cutout.dxf.handle, ref_handle


class DxfRegression(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)

    def panel(self, texts, **kwargs):
        path = self.folder / 'panel.dxf'
        drawing(path, texts, **kwargs)
        return extract_detail_measurements(extract_dxf(path))


def register(name, body):
    body.__name__ = 'test_' + name
    setattr(DxfRegression, body.__name__, body)


# 24 spelling, numeric precision, and unsupported-annotation cases.
ANNOTATIONS = [
    ('integer', '5', 'linear', 5),
    ('decimal', '0.47', 'linear', 0.47),
    ('leading_decimal', '.47', 'linear', 0.47),
    ('zero', '0.00', 'linear', 0),
    ('small', '0.0001', 'linear', 0.0001),
    ('trailing_zeros', '2.5000', 'linear', 2.5),
    ('typical', '0.60 TYP.', 'linear', 0.6),
    ('diameter_suffix', '0.136 DIA.', 'diameter', 0.136),
    ('diameter_word', '0.94 DIAMETER', 'diameter', 0.94),
    ('diameter_symbol', '\u23000.44', 'diameter', 0.44),
    ('diameter_empty_set', '\u22050.44', 'diameter', 0.44),
    ('diameter_unicode_escape', r'\U+22050.44', 'diameter', 0.44),
    ('radius_prefix', 'R0.125', 'radius', 0.125),
    ('radius_suffix', '0.125 R', 'radius', 0.125),
    ('lowercase', '0.14 dia.', 'diameter', 0.14),
    ('whitespace', '  0.47  ', 'linear', 0.47),
    ('slot_unresolved', '0.16x0.25', None, None),
    ('chamfer_unresolved', '0.13x45\u00b0', None, None),
    ('tolerance', '0.50 +/-0.01', 'linear', 0.5),
    ('fraction', '1/4', 'linear', 0.25),
    ('range_unresolved', '0.4-0.5', None, None),
    ('note_unresolved', 'USE PART 123', None, None),
    ('negative_unresolved', '-0.47', None, None),
    ('dangling_quantity', '3 HOLES', None, None),
]


def annotation_case(text, category, value):
    def test(self):
        detail = self.panel([text])['details']['DETAIL A']
        if category is None:
            self.assertEqual(detail['measurements'], [])
            self.assertTrue(detail['unresolved_dimensions'])
            self.assertEqual(detail['status'], 'REVIEW')
        else:
            self.assertEqual(len(detail['measurements']), 1)
            item = detail['measurements'][0]
            self.assertEqual(
                (item['category'], item['value']), (category, value)
            )
            self.assertEqual(item['unit'], 'inch')
            self.assertFalse(item['verified'])
            self.assertEqual(item['source']['type'], 'DXF')
            self.assertTrue(item['source']['handle'])

    return test


for name, text, category, value in ANNOTATIONS:
    register('annotation_' + name, annotation_case(text, category, value))


# 24 comparisons of separately written DXFs (not hand-built comparison JSON).
COMPARISONS = [
    ('equal', ['0.47'], ['0.47'], 1, 1, 'displayed_values', 'PASS'),
    # Outside the +/-0.01 in fit band; 0.47 vs 0.48 would fit.
    ('changed', ['0.47'], ['0.49'], 1, 1, 'displayed_values', 'MISSING'),
    ('extra', ['0.47'], ['0.47', '2.00'], 1, 1, 'displayed_values', 'PASS'),
    ('missing', ['0.47', '2.00'], ['0.47'], 1, 1, 'displayed_values', 'REVIEW'),
    (
        'duplicates_equal',
        ['0.47', '0.47'],
        ['0.47', '0.47'],
        1,
        1,
        'displayed_values',
        'PASS',
    ),
    (
        'duplicate_missing',
        ['0.47', '0.47'],
        ['0.47'],
        1,
        1,
        'displayed_values',
        'REVIEW',
    ),
    (
        'duplicate_extra',
        ['0.47'],
        ['0.47', '0.47'],
        1,
        1,
        'displayed_values',
        'PASS',
    ),
    (
        'precision_difference',
        ['0.4701'],
        ['0.4702'],
        1,
        1,
        'displayed_values',
        'PASS',  # 0.0001 in is well within the +/-0.01 in fit band
    ),
    ('formatting_equal', ['0.4700'], ['.47'], 1, 1, 'displayed_values', 'PASS'),
    (
        'category_difference',
        ['0.47 DIA.'],
        ['0.47'],
        1,
        1,
        'displayed_values',
        'MISSING',
    ),
    (
        'radius_diameter',
        ['R0.47'],
        ['0.47 DIA.'],
        1,
        1,
        'displayed_values',
        'MISSING',
    ),
    (
        'hole_quantity_equal',
        ['0.14 DIA.', '2 HOLES'],
        ['0.14 DIA.', '2 HOLES'],
        1,
        1,
        'displayed_values',
        'PASS',
    ),
    (
        'hole_quantity_missing',
        ['0.14 DIA.', '3 HOLES'],
        ['0.14 DIA.', '2 HOLES'],
        1,
        1,
        'displayed_values',
        'REVIEW',
    ),
    (
        'thread_equal',
        ['#4-40 UNC-2B', '2 HOLES'],
        ['4-40 UNC-2B', '2 HOLES'],
        1,
        1,
        'displayed_values',
        'PASS',
    ),
    (
        'thread_changed',
        ['4-40 UNC-2B', '2 HOLES'],
        ['6-32 UNC-2B', '2 HOLES'],
        1,
        1,
        'displayed_values',
        'MISSING',
    ),
    (
        'thread_quantity_changed',
        ['4-40 UNC-2B', '2 HOLES'],
        ['4-40 UNC-2B', '3 HOLES'],
        1,
        1,
        'displayed_values',
        'MISSING',
    ),
    (
        'unknown_units_both',
        ['0.47'],
        ['0.47'],
        0,
        0,
        'displayed_values',
        'PASS',
    ),
    (
        'unknown_panel_units',
        ['0.47'],
        ['0.47'],
        0,
        1,
        'displayed_values',
        'MISSING',
    ),
    (
        'known_units_differ',
        ['0.47'],
        ['0.47'],
        1,
        4,
        'displayed_values',
        'MISSING',
    ),
    ('strict_exploded', ['0.47'], ['0.47'], 1, 1, 'verified', 'REVIEW'),
    ('empty_panel', [], ['0.47'], 1, 1, 'displayed_values', 'REVIEW'),
    ('empty_part', ['0.47'], [], 1, 1, 'displayed_values', 'MISSING'),
    (
        'unsupported_panel',
        ['0.47', '0.16x0.25'],
        ['0.47'],
        1,
        1,
        'displayed_values',
        'REVIEW',
    ),
    (
        'unrelated_part_note',
        ['0.47'],
        ['0.47', 'USE PART 123'],
        1,
        1,
        'displayed_values',
        'PASS',
    ),
]


def comparison_case(
    panel_text, part_text, panel_unit, part_unit, mode, expected
):
    def test(self):
        panel = self.panel(panel_text, units=panel_unit)
        path = self.folder / 'part.dxf'
        drawing(path, part_text, units=part_unit)
        part = extract_part(path, 'TEST-123')
        report = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode=mode
        )
        self.assertEqual(report['status'], expected, report)
        self.assertEqual(report['comparison_mode'], mode)
        if expected == 'PASS':
            self.assertEqual(
                report['missing_from_part'], {'measurements': [], 'threads': []}
            )
            self.assertTrue(
                report['matched']['measurements']
                or report['matched']['threads']
            )
        if expected in {'FAIL', 'MISSING'}:
            self.assertTrue(
                report['missing_from_part']['measurements']
                or report['missing_from_part']['threads']
            )
        if expected == 'REVIEW':
            self.assertTrue(
                report['review_reasons']
                or (
                    any(report['matched'].values())
                    and any(report['missing_from_part'].values())
                )
            )

    return test


for name, *args in COMPARISONS:
    register('compare_' + name, comparison_case(*args))


# 12 native dimension cases: both ordinate axes, unit declarations and rounding.
NATIVE = [
    ('linear_one', 'linear', 1, 1, '1.00'),
    ('linear_fraction', 'linear', 0.47, 1, '0.47'),
    ('linear_zero', 'linear', 0, 1, '0.00'),
    ('linear_mm', 'linear', 25.4, 4, '25.40'),
    ('ordinate_x', 'x', 7, 1, '7.00'),
    ('ordinate_x_fraction', 'x', 8.76, 1, '8.76'),
    ('ordinate_y', 'y', 3.1875, 1, '3.19'),
    ('ordinate_y_zero', 'y', 0, 1, '0.00'),
    ('ordinate_mm', 'y', 25.4, 4, '25.40'),
    ('round_half', 'linear', 2.125, 1, '2.13'),
    ('wrong_override', 'linear', 2, 1, '9.00'),
    ('unitless', 'linear', 2, 0, '2.00'),
]


def native_case(kind, value, unit, display):
    def test(self):
        doc = ezdxf.new('R2010', setup=True)
        doc.units = unit
        style = doc.dimstyles.get('EZDXF')
        style.dxf.dimdsep = ord('.')
        style.dxf.dimlfac = 1
        model = doc.modelspace()
        if kind == 'linear':
            dim = model.add_linear_dim(
                base=(0, 2), p1=(0, 0), p2=(value, 0), dimstyle='EZDXF'
            )
        else:
            feature = (value, 0) if kind == 'x' else (0, value)
            method = (
                model.add_ordinate_x_dim
                if kind == 'x'
                else model.add_ordinate_y_dim
            )
            dim = method(
                feature_location=feature,
                offset=(1, 1),
                origin=(0, 0),
                dimstyle='EZDXF',
            )
        dim.dimension.dxf.text = display
        dim.render()
        path = self.folder / 'native.dxf'
        doc.saveas(path)
        cad = extract_dxf(path)
        self.assertEqual(len(cad['dimensions']), 1)
        actual = cad['dimensions'][0]
        self.assertAlmostEqual(actual['calculated_value'], value)
        self.assertEqual(actual['display_value'], display)
        self.assertEqual(actual['verified'], unit != 0 and display != '9.00')
        self.assertEqual(
            actual['category'], 'linear' if kind == 'linear' else 'ordinate'
        )
        self.assertEqual(actual['source']['handle'], dim.dimension.dxf.handle)

    return test


for name, *args in NATIVE:
    register('native_' + name, native_case(*args))


# 8 placement/order regressions: captions must beat giant full-panel references.
def caption_case(offset, first):
    def test(self):
        path = self.folder / 'caption.dxf'
        title, cutout, ref = drawing(
            path, ['5.00'], offset=offset, reference_first=first
        )
        detail = extract_detail_measurements(extract_dxf(path))['details'][
            'DETAIL A'
        ]
        self.assertEqual(detail['label_source']['handle'], title)
        self.assertIn(cutout, detail['screenshot_entity_handles'])
        self.assertNotIn(ref, detail['screenshot_entity_handles'])
        self.assertLess(detail['screenshot_region']['y1'], offset[1] + 15)
        self.assertEqual([m['value'] for m in detail['measurements']], [5.0])

    return test


for label, offset in [
    ('origin', (0, 0)),
    ('positive', (100, 200)),
    ('negative', (-100, -100)),
    ('mixed', (500, -50)),
]:
    for first in (True, False):
        register(
            f'caption_{label}_reference_{"first" if first else "last"}',
            caption_case(offset, first),
        )


# 5 project drawings: kept in the repository, no dependency on Downloads.
REAL_DRAWINGS = [
    ('73-454-168-02 Mimic Panels.dxf', 2),
    ('73-454-699-01-03 Swing Panels.dxf', 7),
    ('73-454-699-02-03 Swing Panels.dxf', 7),
    ('73-454-703-01-02 Mimic Panel.dxf', 2),
    ('73-454-712 CAMERA PORT PLATE.dxf', 1),
]


def real_case(filename, count):
    def test(self):
        path = ROOT / 'cad' / filename
        self.assertTrue(
            path.is_file(), f'Required regression drawing missing: {path}'
        )
        cad = extract_dxf(path)
        details = extract_detail_measurements(cad)['details']
        # Connected geometry with several titles is now one REVIEW region.
        labels = [
            label
            for detail in details.values()
            for label in detail['candidate_labels']
        ]
        self.assertEqual(len(set(labels)), count)
        self.assertCountEqual(
            labels,
            [v['name'] for v in cad['drawing_views'] if v['kind'] == 'detail'],
        )
        for detail in details.values():
            if len(detail['candidate_labels']) > 1:
                self.assertEqual(detail['status'], 'REVIEW')
        for detail in details.values():
            box = detail['screenshot_region']
            self.assertLess(box['x0'], box['x1'])
            self.assertLess(box['y0'], box['y1'])
            self.assertTrue(
                all(source['handle'] for source in detail['label_sources'])
            )
        if 'Swing' in filename:
            values = [m['value'] for m in details['DETAIL B']['measurements']]
            self.assertCountEqual(values, [5.15, 3.42])
        if 'CAMERA' in filename:
            values = [m['value'] for m in details['DETAIL A']['measurements']]
            self.assertGreaterEqual(values.count(0.47), 2)
            self.assertIn(0.94, values)

    return test


for index, args in enumerate(REAL_DRAWINGS, 1):
    register(f'project_drawing_{index}', real_case(*args))


# 3 complete image renders, including negative drawing coordinates.
def render_case(offset):
    def test(self):
        path = self.folder / 'preview.dxf'
        drawing(
            path,
            ['5.00', '0.14 DIA.', '2 HOLES'],
            offset=offset,
            reference_first=False,
        )
        detail = extract_detail_measurements(extract_dxf(path))['details'][
            'DETAIL A'
        ]
        png = render_drawing_png(
            path,
            detail['screenshot_region'],
            entity_handles=detail['screenshot_entity_handles'],
        )
        image = Image.open(BytesIO(png)).convert('L')
        self.assertGreater(min(image.size), 100)
        self.assertGreater(max(image.size), 300)
        dark_pixels = sum(
            n for shade, n in enumerate(image.histogram()) if shade < 180
        )
        self.assertGreater(dark_pixels, 1000)
        self.assertLess(dark_pixels, image.width * image.height / 2)

    return test


for index, offset in enumerate([(0, 0), (100, 200), (-100, -100)], 1):
    register(f'render_{index}', render_case(offset))


if __name__ == '__main__':
    unittest.main(verbosity=2)
