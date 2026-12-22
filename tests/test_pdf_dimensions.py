import copy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
import pymupdf
import pytest

from input.pdf_dimensions import (
    PdfExtractionCancelled,
    extract_pdf_dimensions,
    select_pages,
    _merge_observation,
    _native,
    _ocr_tiles,
)
from parsing.pdf_dimensions import parse_annotation, size_pair
from output.pdf_review import apply_pdf_review, write_pdf_review
from input.part import load_part_json, ExtractionRequiredError
from comparison.detail_part import compare_detail_to_part


class PdfDimensionTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pdf = self.root / 'part.pdf'

    def make_pdf(self, pages):
        with pymupdf.open() as doc:
            for lines in pages:
                page = doc.new_page(width=400, height=500)
                for i, text in enumerate(lines):
                    page.insert_text((30, 40 + 22 * i), text)
            doc.save(self.pdf)

    def test_fraction_tolerance_quantity_and_thread(self):
        parsed = parse_annotation('4X \u00d8 1-3/16 inch +/- .005')
        self.assertEqual(
            (parsed['value'], parsed['quantity'], parsed['category']),
            (1.1875, 4, 'diameter'),
        )
        self.assertEqual(parsed['tolerance']['plus'], 0.005)
        parsed = parse_annotation('.125 DIA., 2 HOLES', default_unit='inch')
        self.assertEqual(
            (
                parsed['value'],
                parsed['quantity'],
                parsed['category'],
                parsed['unit'],
            ),
            (0.125, 2, 'diameter', 'inch'),
        )
        self.assertEqual(
            parse_annotation('.50 LETTERING', 'inch')['value'], 0.5
        )
        self.assertEqual(
            parse_annotation('.06 THK SHT.', 'inch')['value'], 0.06
        )
        self.assertEqual(parse_annotation('R .50 mm')['category'], 'radius')
        self.assertEqual(parse_annotation('M6 x 1')['category'], 'thread')
        self.assertEqual(parse_annotation('2X M6 x 1')['quantity'], 2)
        self.assertEqual(parse_annotation('1\u00bd inch')['value'], 1.5)
        self.assertEqual(
            parse_annotation('4-40 UNC - 2B')['category'], 'thread'
        )
        self.assertIsNone(parse_annotation('1/0'))
        self.assertIsNone(parse_annotation('DRAWING 73-454-027'))
        self.assertIsNone(parse_annotation('09/21/2026'))
        self.assertIsNone(parse_annotation('SCALE 1:2'))

    def test_dual_units_and_tolerance_not_separate_requirements(self):
        parsed = parse_annotation('1.00 inch +/- .01 [25.4 mm]')
        self.assertEqual(parsed['value'], 1)
        self.assertEqual(parsed['alternate'], {'value': 25.4, 'unit': 'mm'})
        self.assertEqual(parse_annotation('10 +.2/-.1 mm')['unit'], 'mm')
        self.assertEqual(
            parse_annotation('10 mm +.2/-.1')['tolerance']['minus'], 0.1
        )
        self.assertEqual(parse_annotation('2-1/4\u201d')['value'], 2.25)
        self.assertIsNone(parse_annotation('10 +1/0/-1'))

    def test_common_datasheet_callouts(self):
        def tol(text):
            parsed = parse_annotation(text)
            return parsed['value'], parsed['tolerance']['plus'], parsed['tolerance']['minus']

        # DIN cutouts print a one-sided tolerance with an implied -0.
        self.assertEqual(tol('92+0.8'), (92, 0.8, 0))
        self.assertEqual(tol('Ø22.5 +0.4'), (22.5, 0.4, 0))
        self.assertEqual(tol('45 -0 +0.6'), (45, 0.6, 0))
        self.assertEqual(parse_annotation('Ø 22,3')['value'], 22.3)
        self.assertEqual(parse_annotation('1,250 mm'), None)
        thru = parse_annotation('Ø.17 THRU 4 PL')
        self.assertEqual((thru['value'], thru['quantity']), (0.17, 4))
        self.assertEqual(parse_annotation('3.62" SQ.')['value'], 3.62)
        self.assertEqual(parse_annotation('Ø22.3 MIN')['display_value'], 'Ø22.3 MIN')
        self.assertEqual(parse_annotation('M6 THRU')['category'], 'thread')
        # A size pair is never read as 68 holes of 68.
        self.assertIsNone(parse_annotation('68 x 68'))
        self.assertIsNone(parse_annotation('92 x 45.5'))
        self.assertEqual(parse_annotation('4X .88')['quantity'], 4)
        self.assertEqual(size_pair('92 x 45 mm'), ['92 mm', '45 mm'])
        self.assertIsNone(size_pair('4X .88'))
        # Stacked tolerances whose lower line lost its minus, or in parentheses.
        self.assertEqual(tol('Ø22.3 +0.4 0'), (22.3, 0.4, 0))
        self.assertEqual(tol('Ø22.3 (+0.4/-0)'), (22.3, 0.4, 0))
        self.assertEqual(parse_annotation('.88 DIA THRU')['category'], 'diameter')
        for text in ['4-Ø.20', 'Ø.20 (4x)', 'Ø.20 4X']:
            self.assertEqual(parse_annotation(text)['quantity'], 4, text)

    def test_ocr_diameter_glyph_misread_as_zero_or_o(self):
        for text in ['022.3', 'O22.3', 'O.88']:
            parsed = parse_annotation(text)
            self.assertEqual(
                (parsed['category'], parsed['glyph_inferred']), ('diameter', True)
            )
        for text in ['0.88', '08', '0123']:
            self.assertNotEqual(parse_annotation(text)['category'], 'diameter')

    def test_more_unit_legends(self):
        from parsing.pdf_dimensions import alternate_units, declared_units

        for text in ['Unit: mm', 'Dimensions shown in mm', 'Measurements in mm']:
            self.assertEqual(declared_units(text), 'mm', text)
        self.assertEqual(alternate_units('Dimensions in inches (mm)'), 'mm')
        self.assertEqual(alternate_units('DIMENSIONS ARE IN INCHES [MM]'), 'mm')
        self.assertEqual(alternate_units('Dimensions in mm (inches)'), 'inch')
        # The legend's alternate unit applies to square brackets too.
        self.assertEqual(
            parse_annotation('.88 [22.4]', 'inch', 'mm')['alternate'],
            {'value': 22.4, 'unit': 'mm'},
        )

    def test_all_pages_native_repeat_preservation(self):
        self.make_pdf(
            [
                ['ALL DIMENSIONS IN INCHES', '.47', '.47'],
                ['1-3/16 inch'],
                ['NOTES'],
            ]
        )
        result = extract_pdf_dimensions(self.pdf, 'P1', ocr_mode='never')
        self.assertEqual(result['selected_pages'], [1, 2, 3])
        candidates = result['unresolved_dimensions']
        self.assertEqual([c['value'] for c in candidates], [0.47, 0.47, 1.1875])
        self.assertNotEqual(
            candidates[0]['source']['bbox'], candidates[1]['source']['bbox']
        )
        self.assertEqual(candidates[0]['unit'], 'inch')
        self.assertEqual(candidates[2]['source']['page'], 2)
        self.assertEqual(result['measurements'], [])

    def test_metric_integers_on_dimension_lines_and_size_pairs(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=500)
            page.insert_text((30, 40), 'Dimensions in mm')
            page.insert_text((60, 100), '68')  # above a dimension line
            page.draw_line((40, 104), (140, 104))
            page.insert_text((60, 160), '12')  # table cell: rules both sides
            page.draw_line((40, 150), (140, 150))
            page.draw_line((40, 165), (140, 165))
            page.insert_text((30, 220), '92+0.8 x 45+0.6')
            page.insert_text((370, 480), '317')  # page number
            doc.save(self.pdf)
        result = extract_pdf_dimensions(self.pdf, 'P1', ocr_mode='never')
        found = {
            c['display_value']: c for c in result['unresolved_dimensions']
        }
        self.assertFalse(found['68']['bare_integer'])
        self.assertEqual(found['68']['unit'], 'mm')
        self.assertTrue(found['12']['bare_integer'])
        self.assertTrue(found['317']['bare_integer'])
        self.assertEqual(
            (found['92 +0.8']['value'], found['92 +0.8']['tolerance']['plus']),
            (92, 0.8),
        )
        self.assertFalse(found['45 +0.6']['bare_integer'])
        self.assertEqual(found['45 +0.6']['unit'], 'mm')

    def test_unitless_cutout_prose_and_metric_hint(self):
        self.make_pdf([['PANEL CUTOUT 92 x 45', '35.5', '60']])
        result = extract_pdf_dimensions(self.pdf, 'P1', ocr_mode='never')
        found = {c['display_value']: c for c in result['unresolved_dimensions']}
        self.assertEqual(found['92']['feature'], 'cutout')
        self.assertFalse(found['45']['bare_integer'])
        self.assertIn('look metric', found['35.5']['reason'])

    def test_scanned_integer_on_a_drawn_line_is_a_dimension(self):
        from input.pdf_dimensions import _on_dimension_lines

        image = np.full((300, 400), 255, np.uint8)
        image[148:150, 60:190] = 0  # dimension line under "68"
        image[228:230, 60:190] = 0  # table rules around "12"
        image[250:252, 60:190] = 0
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=300)
            pix = pymupdf.Pixmap(pymupdf.csGRAY, 400, 300, image.tobytes(), False)
            page.insert_image(page.rect, pixmap=pix)
            items = [
                dict(text=t, bbox=b, method='ocr', direction=(1, 0))
                for t, b in [('68', [100, 132, 116, 146]), ('12', [100, 233, 116, 247]),
                             ('317', [360, 20, 380, 34])]
            ]
            found = _on_dimension_lines(page, items, [parse_annotation(i['text']) for i in items])
        self.assertEqual(found, {0})

    def test_page_selection_validated(self):
        self.assertEqual(select_pages('2-4,1,2', 4), [1, 2, 3, 4])
        for value in ['0', '5', '4-2', '1-2-3', []]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                select_pages(value, 4)

    def test_extraction_rejects_invalid_modes_and_noninteger_or_out_of_range_dpi(
        self,
    ):
        for mode, dpi in [
            ('sometimes', 300),
            ('auto', 149),
            ('auto', 601),
            ('auto', True),
            ('auto', 300.5),
            ('auto', '300'),
            ('auto', None),
        ]:
            with self.subTest(mode=mode, dpi=dpi), self.assertRaisesRegex(
                ValueError, 'DPI'
            ):
                extract_pdf_dimensions(self.pdf, 'P', ocr_mode=mode, dpi=dpi)

    def test_password_protected_pdf_is_rejected_without_extraction(self):
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((72, 72), '.47 inch')
            document.save(
                self.pdf,
                encryption=pymupdf.PDF_ENCRYPT_AES_256,
                owner_pw='owner-secret',
                user_pw='user-secret',
            )

        with self.assertRaisesRegex(ValueError, 'requires a password'):
            extract_pdf_dimensions(self.pdf, 'P', ocr_mode='never')

    def test_ocr_failure_preserves_native_and_page_issue(self):
        self.make_pdf([['.47 inch'], ['1.25 inch']])

        def fail(image):
            raise RuntimeError('model unavailable')

        result = extract_pdf_dimensions(self.pdf, 'P1', recognize=fail)
        self.assertEqual(len(result['unresolved_dimensions']), 2)
        self.assertTrue(
            all('model unavailable' in p['issues'] for p in result['pages'])
        )

    def test_sparse_native_triggers_ocr(self):
        self.make_pdf([['TITLE']])

        def recognize(image):
            return [
                {
                    'text': '2.50 mm',
                    'confidence': 0.8,
                    'bbox': {'x0': 40, 'y0': 40, 'x1': 100, 'y1': 60},
                }
            ]

        result = extract_pdf_dimensions(self.pdf, 'P1', recognize=recognize)
        self.assertTrue(result['pages'][0]['ocr_attempted'])
        self.assertTrue(
            any(
                'Low OCR confidence' in c['review_reasons']
                for c in result['unresolved_dimensions']
            )
        )

    def test_tile_rotation_coordinates(self):
        self.make_pdf([[]])

        def recognize(image):
            return [
                {
                    'text': '1.0',
                    'confidence': 0.99,
                    'bbox': dict(x0=10, y0=20, x1=30, y1=40),
                }
            ]

        with pymupdf.open(self.pdf) as doc:
            records = list(_ocr_tiles(doc[0], recognize, 150, tile_pixels=1800))
        self.assertAlmostEqual(records[0]['bbox'][0], 4.8)
        self.assertAlmostEqual(records[1]['bbox'][1], 4.8)
        self.assertGreater(records[1]['bbox'][0], 350)
        self.assertEqual([record['direction'] for record in records[:3]], [[1, 0], [0, 1], [0, -1]])

    def test_overlap_dedup_does_not_remove_repeated_values(self):
        items = [
            {'text': '1.0', 'bbox': [0, 0, 10, 10], 'method': 'native_text'}
        ]
        _merge_observation(
            items, {'text': '1.0', 'bbox': [0, 0, 10, 10], 'method': 'ocr_0'}
        )
        self.assertEqual(len(items), 1)
        _merge_observation(
            items, {'text': '1.0', 'bbox': [30, 0, 40, 10], 'method': 'ocr_0'}
        )
        self.assertEqual(len(items), 2)
        _merge_observation(
            items, {'text': '7.0', 'bbox': [0, 0, 10, 10], 'method': 'ocr_0'}
        )
        self.assertEqual(items[0]['conflicting_text'], ['7.0'])

    def test_review_identity_and_completion(self):
        self.make_pdf([['.47 inch']])
        result = extract_pdf_dimensions(self.pdf, 'P1', ocr_mode='never')
        identifier = result['unresolved_dimensions'][0]['id']
        review = {
            'sha256': result['source']['sha256'],
            'extraction_id': result['extraction_id'],
            'selected_pages': [1],
            'coverage_confirmed': True,
            'decisions': {
                identifier: {'action': 'accept', 'feature': 'mounting hole'}
            },
        }
        reviewed = apply_pdf_review(result, review)
        self.assertTrue(reviewed['measurements'][0]['verified'])
        self.assertEqual(reviewed['status'], 'EXTRACTED')
        self.assertEqual(result['measurements'], [])
        for mutation in [
            {'sha256': 'wrong'},
            {'selected_pages': [2]},
            {'decisions': {}},
            {
                'decisions': {
                    identifier: {
                        'action': 'accept',
                        'feature': 'hole',
                        'value': float('nan'),
                    }
                }
            },
        ]:
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                apply_pdf_review(result, dict(review, **mutation))

    def test_review_decisions_json_resolves_its_original_extraction(self):
        self.make_pdf([['.47 inch']])
        result = extract_pdf_dimensions(self.pdf, 'P1', ocr_mode='never')
        report_dir = self.root / 'Pdf Dim' / 'pdf-review-123'
        report_dir.mkdir(parents=True)
        extraction = report_dir / 'extraction.json'
        extraction.write_text(json.dumps(result), encoding='utf-8')
        decisions_dir = self.root / 'Downloads'
        decisions_dir.mkdir()
        decisions = decisions_dir / 'review-decisions (2).json'
        decisions.write_text(
            json.dumps(
                {
                    'sha256': result['source']['sha256'],
                    'extraction_id': result['extraction_id'],
                    'selected_pages': [1],
                    'coverage_confirmed': False,
                    'decisions': {
                        result['unresolved_dimensions'][0]['id']: {
                            'action': 'accept',
                            'feature': 'hole',
                        }
                    },
                }
            ),
            encoding='utf-8',
        )
        reviewed = load_part_json(decisions, search_root=self.root)
        self.assertEqual(len(reviewed['measurements']), 1)
        self.assertTrue(reviewed['measurements'][0]['verified'])
        self.assertEqual(
            reviewed['review_import']['extraction_file'],
            str(extraction.resolve()),
        )
        self.assertEqual(len(result['measurements']), 0)
        self.assertEqual(load_part_json(extraction), result)
        with self.assertRaises(ExtractionRequiredError):
            load_part_json(decisions, search_root=decisions_dir)

    def test_self_contained_review_decisions_json_loads_without_extraction_picker(
        self,
    ):
        self.make_pdf([['.47 inch']])
        result = extract_pdf_dimensions(self.pdf, 'P1', ocr_mode='never')
        identifier = result['unresolved_dimensions'][0]['id']
        decisions = self.root / 'Downloads' / 'P1-reviewed.json'
        decisions.parent.mkdir()
        decisions.write_text(
            json.dumps(
                {
                    'sha256': result['source']['sha256'],
                    'extraction_id': result['extraction_id'],
                    'selected_pages': [1],
                    'coverage_confirmed': False,
                    'decisions': {
                        identifier: {
                            'action': 'accept',
                            'feature': 'mounting hole',
                        }
                    },
                    'extraction': result,
                }
            ),
            encoding='utf-8',
        )

        reviewed = load_part_json(decisions)

        self.assertEqual(len(reviewed['measurements']), 1)
        self.assertTrue(reviewed['measurements'][0]['verified'])
        self.assertTrue(reviewed['review_import']['embedded_extraction'])

    def test_review_decisions_cannot_bind_to_different_extraction(self):
        self.make_pdf([['.47 inch']])
        result = extract_pdf_dimensions(self.pdf, 'P1', ocr_mode='never')
        original = self.root / 'extraction.json'
        original.write_text(
            json.dumps(dict(result, extraction_id='other')), encoding='utf-8'
        )
        decisions = self.root / 'review-decisions.json'
        decisions.write_text(
            json.dumps(
                {
                    'sha256': result['source']['sha256'],
                    'extraction_id': result['extraction_id'],
                    'selected_pages': [1],
                    'decisions': {},
                }
            ),
            encoding='utf-8',
        )
        with self.assertRaises(ExtractionRequiredError):
            load_part_json(decisions, search_root=self.root)
        with self.assertRaisesRegex(ValueError, 'different extraction'):
            load_part_json(decisions, extraction_path=original)

    def test_report_has_all_pages_and_escaped_document_text(self):
        self.make_pdf([['.47 inch'], ['1.25 inch']])
        result = extract_pdf_dimensions(
            self.pdf, '</script><img>', ocr_mode='never'
        )
        report = write_pdf_review(result, self.root / 'review')
        self.assertTrue(report.exists())
        self.assertTrue((report.parent / 'page-2.png').exists())
        page_html = report.read_text(encoding='utf-8')
        self.assertNotIn('</script><img>', page_html)
        # A second assignment would silently replace the first handler's checks.
        self.assertEqual(page_html.count("$('download').onclick"), 1)
        self.assertIn('Accepted candidates require a unit and feature', page_html)
        with self.assertRaises(ValueError):
            write_pdf_review(result, report.parent)

    def test_pdf_incomplete_cannot_fail_or_pass(self):
        panel = {
            'details': {
                'DETAIL A': {
                    'measurements': [
                        {
                            'category': 'linear',
                            'value': 1,
                            'unit': 'inch',
                            'verified': True,
                        }
                    ]
                }
            }
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'source': {'format': 'PDF'},
            'measurements': [],
        }
        result = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(result['status'], 'REVIEW')
        part['measurements'] = panel['details']['DETAIL A']['measurements']
        self.assertEqual(
            compare_detail_to_part(panel, part, 'DETAIL A')['status'], 'REVIEW'
        )
        part['coverage_confirmed'] = True
        self.assertEqual(
            compare_detail_to_part(panel, part, 'DETAIL A')['status'], 'PASS'
        )

    def test_ocr_numpy_polygons_and_low_confidence_preserved(self):
        from ocr.engine import run_ocr

        class FakeOCR:

            def predict(self, image):
                return [
                    {
                        'rec_texts': ['.47'],
                        'rec_scores': [0.2],
                        'rec_polys': np.array(
                            [[[0, 0], [10, 0], [10, 10], [0, 10]]]
                        ),
                    }
                ]

        output = run_ocr(
            FakeOCR(), np.zeros((20, 20, 3), dtype=np.uint8), min_confidence=0
        )
        self.assertEqual(output[0]['confidence'], 0.2)

    def test_native_rotation_does_not_change_source_coordinates(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=500)
            page.insert_text((80, 200), '1.25 inch', rotate=90)
            page.set_rotation(90)
            doc.save(self.pdf)
        result = extract_pdf_dimensions(self.pdf, 'P', ocr_mode='never')
        self.assertEqual(result['pages'][0]['rotation'], 90)
        self.assertEqual(result['unresolved_dimensions'][0]['value'], 1.25)
        self.assertLess(
            result['unresolved_dimensions'][0]['source']['bbox'][0], 80
        )

    def test_cache_reuses_completed_page(self):
        self.make_pdf(
            [['ALL DIMENSIONS IN INCHES', '.47'] + ['NOTES ' * 8] * 12]
        )
        cache = self.root / 'cache'
        first = extract_pdf_dimensions(
            self.pdf, 'P', ocr_mode='never', cache_dir=cache
        )
        with patch(
            'input.pdf_dimensions._native',
            side_effect=AssertionError('should reuse cache'),
        ):
            second = extract_pdf_dimensions(
                self.pdf, 'P', ocr_mode='never', cache_dir=cache
            )
        self.assertTrue(second['pages'][0]['cache_hit'])
        self.assertEqual(first['extraction_id'], second['extraction_id'])

    def test_corrupt_page_cache_is_recomputed(self):
        self.make_pdf(
            [['ALL DIMENSIONS IN INCHES', '.47'] + ['NOTES ' * 8] * 12]
        )
        cache = self.root / 'cache'
        extract_pdf_dimensions(self.pdf, 'P', ocr_mode='never', cache_dir=cache)
        cache_file = next(cache.glob('*/page-1.json'))
        cache_file.write_text('{ incomplete json', encoding='utf-8')

        with patch('input.pdf_dimensions._native', wraps=_native) as native:
            result = extract_pdf_dimensions(
                self.pdf, 'P', ocr_mode='never', cache_dir=cache
            )

        native.assert_called_once()
        self.assertFalse(result['pages'][0].get('cache_hit', False))
        self.assertEqual(
            [
                candidate['value']
                for candidate in result['unresolved_dimensions']
            ],
            [0.47],
        )

    def test_cancellation_before_first_page_returns_no_partial_result(self):
        self.make_pdf([['.47 inch'], ['1.25 inch']])
        cancel = threading.Event()
        cancel.set()
        progress = []

        with self.assertRaises(PdfExtractionCancelled):
            extract_pdf_dimensions(
                self.pdf,
                'P',
                ocr_mode='never',
                progress=lambda page, total: progress.append((page, total)),
                cache_dir=self.root / 'cache',
                cancel_event=cancel,
            )

        self.assertEqual(progress, [])
        self.assertFalse(list((self.root / 'cache').glob('*/page-*.json')))

    def test_cancellation_requested_by_page_progress_stops_before_processing(
        self,
    ):
        self.make_pdf([['.47 inch'], ['1.25 inch']])
        cancel = threading.Event()
        progress = []

        def cancel_at_page_start(page, total):
            progress.append((page, total))
            cancel.set()

        with self.assertRaises(PdfExtractionCancelled):
            extract_pdf_dimensions(
                self.pdf,
                'P',
                ocr_mode='never',
                progress=cancel_at_page_start,
                cancel_event=cancel,
            )

        self.assertEqual(progress, [(1, 2)])

    def test_cancellation_during_ocr_discards_incomplete_page(self):
        self.make_pdf([[]])
        cancel = threading.Event()
        calls = []

        def recognize(_image):
            calls.append(True)
            cancel.set()
            return [
                {
                    'text': '.47 inch',
                    'confidence': 0.99,
                    'bbox': {'x0': 1, 'y0': 1, 'x1': 30, 'y1': 12},
                }
            ]

        with self.assertRaises(PdfExtractionCancelled):
            extract_pdf_dimensions(
                self.pdf,
                'P',
                ocr_mode='always',
                recognize=recognize,
                cancel_event=cancel,
            )

        self.assertTrue(calls)

    def test_exact_unit_conversion(self):
        from comparison.detail_part import measurement_key

        self.assertEqual(
            measurement_key({'category': 'linear', 'value': 1, 'unit': 'inch'}),
            measurement_key(
                {'category': 'linear', 'value': 25.4, 'unit': 'mm'}
            ),
        )
        self.assertNotEqual(
            measurement_key({'category': 'linear', 'value': 1, 'unit': 'inch'}),
            measurement_key(
                {'category': 'linear', 'value': 25.399, 'unit': 'mm'}
            ),
        )


if __name__ == '__main__':
    unittest.main()


def test_unit_after_any_tolerance_form():
    from parsing.pdf_dimensions import parse_annotation, size_pair

    for text, plus, minus in [
        ('92 +0.8 mm', 0.8, 0),
        ('10 +0.2/-0.1 mm', 0.2, 0.1),
        ('10 -0 +0.6 mm', 0.6, 0),
    ]:
        parsed = parse_annotation(text)
        assert parsed['unit'] == 'mm'
        assert parsed['tolerance'] == {'plus': plus, 'minus': minus, 'unit': 'mm'}
    assert [parse_annotation(t)['unit'] for t in size_pair('92+0.8 x 45+0.6 mm')] == ['mm', 'mm']


def test_size_pair_shares_unit_both_ways_and_is_not_a_count():
    from parsing.pdf_dimensions import parse_annotation, size_pair

    assert size_pair('92 mm x 45') == ['92 mm', '45 mm']
    assert parse_annotation('92 x 45.5 mm') is None  # a size, not 92 holes
    assert size_pair('4X .88') is None
    assert parse_annotation('4X .88')['quantity'] == 4


def test_size_pair_reads_decimal_commas_but_not_thousands():
    from parsing.pdf_dimensions import size_pair

    assert size_pair('47,6 x 47,6') == ['47.6', '47.6']
    assert size_pair('28,6mm x 28,6mm') == ['28.6 mm', '28.6 mm']
    assert size_pair('1,250 x 2,500') is None


def test_parenthesized_quantity_suffix_without_space():
    from parsing.pdf_dimensions import parse_annotation

    parsed = parse_annotation('0.138(2X)')
    assert (parsed['value'], parsed['quantity']) == (0.138, 2)


def test_part_file_cannot_name_its_own_review_page(tmp_path):
    part = tmp_path / 'part.json'
    part.write_text(json.dumps({
        'purpose': 'part_measurements', 'part_number': 'P1', 'measurements': [],
        'review_import': {'extraction_file': r'\host\share\extraction.json'},
    }), encoding='utf-8')
    assert 'review_import' not in load_part_json(part)


def test_review_with_non_text_thread_is_rejected(tmp_path):
    pdf = tmp_path / 'thread.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), '1/4-20 UNC')
        doc.save(pdf)
    result = extract_pdf_dimensions(pdf, 'P1', ocr_mode='never')
    thread = next(c for c in result['thread_callouts'] + result['unresolved_dimensions']
                  if c.get('category') == 'thread')
    review = {'sha256': result['source']['sha256'], 'extraction_id': result['extraction_id'],
              'selected_pages': [1], 'coverage_confirmed': True,
              'decisions': {thread['id']: {'action': 'accept', 'thread': None}}}
    with pytest.raises(ValueError, match='thread'):
        apply_pdf_review(result, review)


@pytest.mark.parametrize('order', [1, -1])
def test_pass_that_drops_the_decimal_point_is_not_a_conflict(order):
    from input.pdf_dimensions import _merge_observation

    def read(text, confidence):
        return dict(
            text=text,
            confidence=confidence,
            bbox=[10, 10, 30, 20],
            method='ocr_0',
        )

    items = []
    for item in [read('5.47', 1.0), read('547', 0.95)][::order]:
        _merge_observation(items, item)
    assert [i['text'] for i in items] == ['5.47']
    assert 'conflicting_text' not in items[0]
    # A stronger whole number, or different digits, still conflicts.
    for first, second in (('5.47', '547'), ('5.47', '541')):
        items = []
        _merge_observation(items, read(first, 0.9))
        _merge_observation(items, read(second, 0.99))
        assert len(items) == 2 and items[0]['conflicting_text'] == [second]


def test_ocr_reread_of_printed_text_does_not_cast_doubt_on_it(tmp_path):
    # Trumeter 4916: OCR read the printed 1.46 again as "146" and "5.46".
    import pymupdf

    def extract(render_mode=0, cover=False, read='146', height=12):
        path = tmp_path / f'{render_mode}{cover}{len(read)}{height}.pdf'
        with pymupdf.open() as document:
            page = document.new_page(width=200, height=200)
            page.insert_text((50, 60), '1.46', render_mode=render_mode)
            if cover:
                pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 9, 9))
                page.insert_image(page.rect, pixmap=pixmap)
            box = page.get_text('words')[0][:4]
            document.save(path)
        scale = 300 / 72
        x0, y0, x1, y1 = (v * scale for v in box)
        reads = iter([[dict(text=read, confidence=0.99, bbox=dict(
            x0=x0, y0=y0, x1=x0 + (x1 - x0) * height / 12, y1=y1))]])
        result = extract_pdf_dimensions(
            path, 'P', ocr_mode='always', recognize=lambda _: next(reads, []))
        return [(c['value'], c['conflicting_text'])
                for c in result['unresolved_dimensions']]

    for read in ('146', '5.46'):
        assert extract(read=read) == [(1.46, [])]
    # A hidden scan layer or text under an image is not printed text.
    assert extract(render_mode=3)[0] == (1.46, ['146'])
    assert extract(cover=True)[0] == (1.46, ['146'])
    # A symbol the text lacks, or a longer line around it, is new information.
    assert extract(read='Ø1.46')[0] == (1.46, ['Ø1.46'])
    assert extract(read='1.46 x 92', height=40)[0][1]


def test_mm_and_inch_printed_side_by_side():
    # ABB CL-100 catalogue p. 105, legend "Dimensions (mm,inches)".
    from parsing.pdf_dimensions import parse_annotation

    hole = parse_annotation('Ø  30 1.18"', 'mm', 'inch')
    assert (hole['category'], hole['value'], hole['unit']) == ('diameter', 30, 'mm')
    assert hole['alternate'] == {'value': 1.18, 'unit': 'inch'}
    assert not parse_annotation('13 0.51"', 'mm', 'inch')['bare_integer']
    assert parse_annotation('Ø 30 1.28"', 'mm', 'inch') is None  # disagree
    assert parse_annotation('Ø 30 1.18"') is None  # no legend


def test_cutout_pair_with_the_unit_before_its_tolerance(tmp_path):
    # B&R Power Panel T30 (HMI): the cutout is only given in this sentence.
    import pymupdf
    from comparison.bom_measurement_checks import numeric_part

    path = tmp_path / 'hmi.pdf'
    with pymupdf.open() as document:
        document.new_page().insert_text(
            (50, 60), 'Cutout dimensions: 130.8 mm ±1 x 86.8 mm ±1')
        document.save(path)
    part, _ = numeric_part(extract_pdf_dimensions(path, 'HMI', ocr_mode='never'))
    assert [
        (m['value'], m['unit'], m['tolerance']['plus'], m['tolerance']['minus'], m['feature'])
        for m in part['measurements']
    ] == [(130.8, 'mm', 1, 1, 'cutout'), (86.8, 'mm', 1, 1, 'cutout')]
