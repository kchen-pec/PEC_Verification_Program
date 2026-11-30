"""Source-grounded regressions from the September PDF reviews."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

from comparison.assignment_review import restore_assignments
from comparison.component_assignment import compare_assigned_detail
from comparison.detail_part import compare_detail_to_part
from input.pdf_dimensions import extract_pdf_dimensions, file_digest, _ocr_tiles
from input.part import load_part_json
from output.pdf_review import apply_pdf_review
from parsing.pdf_dimensions import declared_units, alternate_units, parse_annotation
import pymupdf


class AccuracyFixTests(unittest.TestCase):

    def test_existing_approved_review_is_not_retroactively_withheld(self):
        original = self.extraction('38 mm')
        review = self.review(value=0.38, unit='inch', category='diameter')
        review.pop('source_confirmation_version')
        reviewed = apply_pdf_review(original, review)
        self.assertEqual(reviewed['measurements'][0]['value'], 0.38)
        self.assertEqual(
            reviewed['measurements'][0]['review_approval'],
            'existing_user_approval_preserved',
        )
        self.assertTrue(reviewed['measurements'][0]['evidence_conflicts'])
        self.assertFalse(reviewed['unresolved_dimensions'])

    def extraction(self, text, unit=None):
        return {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'extraction_id': 'run',
            'source': {'format': 'PDF', 'sha256': 'pdf'},
            'selected_pages': [1],
            'measurements': [],
            'thread_callouts': [],
            'pages': [{'page': 1, 'declared_unit': unit, 'text': []}],
            'unresolved_dimensions': [
                dict(
                    parse_annotation(text, unit),
                    id='p1-t1',
                    source={'page': 1, 'type': 'PDF'},
                    verified=False,
                )
            ],
        }

    def review(self, **edits):
        return {
            'sha256': 'pdf',
            'extraction_id': 'run',
            'selected_pages': [1],
            'source_confirmation_version': 1,
            'decisions': {
                'p1-t1': {
                    'action': 'accept',
                    'feature': 'mounting hole',
                    **edits,
                }
            },
        }

    def test_accepted_numeric_correction_is_matched_but_still_flagged_for_review(
        self,
    ):
        original = self.extraction('1.31in [33.4mm]')
        reviewed = apply_pdf_review(original, self.review(value=1.88))
        self.assertEqual(len(reviewed['measurements']), 1)
        item = reviewed['measurements'][0]
        self.assertTrue(item['requires_source_confirmation'])
        self.assertEqual(item['original_annotation']['value'], 1.31)
        self.assertEqual(item['review_changes']['value']['reviewed'], 1.88)
        self.assertEqual(original['unresolved_dimensions'][0]['value'], 1.31)
        panel = {
            'details': {
                'A': {
                    'measurements': [
                        {'category': 'linear', 'value': 1.88, 'unit': 'inch'}
                    ]
                }
            }
        }
        result = compare_detail_to_part(
            panel, reviewed, 'A', comparison_mode='displayed_values'
        )
        self.assertEqual(result['quality_status'], 'REVIEW')
        self.assertEqual(result['matched']['measurements'][0]['count'], 1)
        self.assertFalse(result['pending_review']['measurements'])
        self.assertTrue(
            any(
                'accepted PDF value is shown as a match' in reason
                for reason in result['review_reasons']
            )
        )

    def test_accepted_cl100_correction_is_matched_with_source_review_flag(self):
        for original_unit in ('mm', None):
            with self.subTest(unit=original_unit):
                original = self.extraction('.88', original_unit)
                reviewed = apply_pdf_review(
                    original, self.review(unit='inch', category='diameter')
                )
                self.assertEqual(len(reviewed['measurements']), 1)
                self.assertTrue(
                    reviewed['measurements'][0]['evidence_conflicts']
                )
                panel = {
                    'details': {
                        'G': {
                            'measurements': [
                                {
                                    'category': 'diameter',
                                    'value': 0.88,
                                    'unit': 'inch',
                                }
                            ]
                        }
                    }
                }
                report = compare_detail_to_part(
                    panel, reviewed, 'G', comparison_mode='displayed_values'
                )
                self.assertEqual(
                    report['matched']['measurements'][0]['count'], 1
                )
                self.assertFalse(report['pending_review']['measurements'])
                self.assertIn(
                    'matching part measurements require review',
                    report['review_reasons'],
                )

    def test_source_confirmed_cutout_correction_is_imported_as_the_reviewed_type(
        self,
    ):
        original = self.extraction('.88', 'mm')
        review = self.review(
            value=0.88,
            unit='inch',
            category='diameter',
            quantity=3,
            feature='Cutout',
            source_verified=True,
            correction_reason='The highlighted callout shows diameter in inches at three locations',
        )
        review['coverage_confirmed'] = True
        reviewed = apply_pdf_review(original, review)
        self.assertEqual(len(reviewed['measurements']), 1)
        corrected = reviewed['measurements'][0]
        self.assertEqual(
            (
                corrected['value'],
                corrected['unit'],
                corrected['category'],
                corrected['quantity'],
            ),
            (0.88, 'inch', 'diameter', 3),
        )
        self.assertTrue(corrected['source_correction_confirmed'])
        self.assertFalse(reviewed['unresolved_dimensions'])

    def test_manually_added_missed_measurement_is_page_scoped_and_audited(self):
        original = self.extraction('.88', 'mm')
        review = self.review(
            value=0.88,
            unit='inch',
            category='diameter',
            quantity=3,
            feature='Cutout',
            source_verified=True,
            correction_reason='Verified the highlighted diameter callout in inches',
        )
        review['selected_pages'] = [1]
        review['coverage_confirmed'] = True
        review['manual_measurements'] = [
            {
                'id': 'manual-1',
                'page': 1,
                'value': 0.09,
                'unit': 'inch',
                'category': 'diameter',
                'quantity': 2,
                'feature': 'Cutout',
                'source_verified': True,
                'correction_reason': 'Read the two-place diameter callout directly on PDF page 1',
            }
        ]
        reviewed = apply_pdf_review(original, review)
        self.assertEqual(
            [(m['value'], m['quantity']) for m in reviewed['measurements']],
            [(0.88, 3), (0.09, 2)],
        )
        manual = reviewed['measurements'][1]
        self.assertTrue(manual['source']['manual_entry'])
        self.assertEqual(manual['source']['page'], 1)
        panel = {
            'details': {
                'G': {
                    'measurements': [
                        {
                            'category': 'diameter',
                            'value': 0.88,
                            'unit': 'inch',
                            'quantity': 3,
                            'verified': True,
                        },
                        {
                            'category': 'diameter',
                            'value': 0.09,
                            'unit': 'inch',
                            'quantity': 2,
                            'verified': True,
                        },
                    ]
                }
            }
        }
        comparison = compare_detail_to_part(
            panel, reviewed, 'G', comparison_mode='displayed_values'
        )
        self.assertEqual(comparison['status'], 'PASS')
        with tempfile.TemporaryDirectory() as directory:
            review_path = Path(directory) / 'P-reviewed.json'
            review_path.write_text(
                json.dumps(dict(review, extraction=original)), encoding='utf-8'
            )
            imported = load_part_json(review_path)
            self.assertEqual(
                [(m['value'], m['quantity']) for m in imported['measurements']],
                [(0.88, 3), (0.09, 2)],
            )
        bad_page = copy.deepcopy(review)
        bad_page['manual_measurements'][0]['page'] = 2
        with self.assertRaisesRegex(ValueError, 'selected PDF page'):
            apply_pdf_review(original, bad_page)
        unverified = copy.deepcopy(review)
        unverified['manual_measurements'][0]['source_verified'] = False
        with self.assertRaisesRegex(ValueError, 'source verification'):
            apply_pdf_review(original, unverified)

    def test_source_confirmed_correction_keeps_audit_trail(self):
        original = self.extraction('38 mm')
        reviewed = apply_pdf_review(
            original,
            self.review(
                value=0.38,
                unit='inch',
                source_verified=True,
                correction_reason='Verified a lost decimal and unit in the highlighted annotation',
            ),
        )
        self.assertEqual(reviewed['measurements'][0]['value'], 0.38)
        self.assertEqual(
            reviewed['measurements'][0]['original_annotation']['value'], 38
        )
        self.assertTrue(
            reviewed['measurements'][0]['source_correction_confirmed']
        )

    def test_blank_or_nontext_explanation_does_not_confirm_correction(self):
        for reason in ('', ' ', None, True):
            reviewed = apply_pdf_review(
                self.extraction('1 inch'),
                self.review(
                    value=2, source_verified=True, correction_reason=reason
                ),
            )
            self.assertEqual(len(reviewed['measurements']), 1)
            self.assertFalse(
                reviewed['measurements'][0]['source_correction_confirmed']
            )
            self.assertTrue(
                reviewed['measurements'][0]['requires_source_confirmation']
            )

    def test_missing_unit_alone_can_be_completed_without_changing_number(self):
        reviewed = apply_pdf_review(
            self.extraction('7.36'), self.review(unit='inch')
        )
        self.assertEqual(reviewed['measurements'][0]['value'], 7.36)
        self.assertIn('unit', reviewed['measurements'][0]['review_changes'])

    def test_handle_parenthesized_units_tolerances_and_unknown_glyph(self):
        legend = 'Dimensions in millimeters (inch) unless otherwise stated'
        primary, alternate = declared_units(legend), alternate_units(legend)
        for text, expected in [
            ('(.38)', 0.38),
            ('(.14)', 0.14),
            ('(.50±.003)', 0.5),
            ('(1.00±.003)', 1),
        ]:
            parsed = parse_annotation(text, primary, alternate)
            self.assertEqual(
                (parsed['value'], parsed['unit']), (expected, 'inch')
            )
        uncertain = parse_annotation('(1.00\ufffd.003)', primary, alternate)
        self.assertEqual(uncertain['value'], 1)
        self.assertEqual(uncertain['unit'], 'inch')
        self.assertTrue(uncertain['parse_incomplete'])
        self.assertIsNone(parse_annotation('(.38)', 'mm')['unit'])
        dual = parse_annotation('25.4 (1.00)', primary, alternate)
        self.assertEqual(dual['alternate'], {'value': 1, 'unit': 'inch'})
        self.assertEqual(parse_annotation('0.44 DIA.')['category'], 'diameter')

    def test_declared_units_allow_ocr_joined_words_but_not_conflicting_legends(
        self,
    ):
        self.assertEqual(declared_units('Alldimensionsareinmm'), 'mm')
        self.assertEqual(declared_units('All dimensions are in mm'), 'mm')
        self.assertIsNone(
            declared_units('Dimensions in mm\nDimensions in inches')
        )

    def test_clockwise_ocr_recovers_legend_with_correct_coordinates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'drawing.pdf'
            with pymupdf.open() as doc:
                doc.new_page(width=100, height=200)
                doc.save(path)
            calls = []

            def recognize(image):
                calls.append(image.shape)
                if len(calls) % 3 == 0:
                    return [
                        {
                            'text': 'All dimensions are in mm',
                            'confidence': 0.99,
                            'bbox': {'x0': 10, 'y0': 20, 'x1': 30, 'y1': 40},
                        }
                    ]
                return []

            result = extract_pdf_dimensions(
                path, 'P', recognize=recognize, dpi=150
            )
            self.assertEqual(result['pages'][0]['declared_unit'], 'mm')
            observation = result['pages'][0]['text'][0]
            self.assertEqual(observation['method'], 'ocr_270')
            self.assertAlmostEqual(observation['bbox'][0], 9.6)
            self.assertGreater(observation['bbox'][1], 180)

    def test_assignment_restore_validates_panel_and_keeps_layout_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'panel.dxf'
            path.write_text('panel version 1')
            part = str(Path(directory) / 'light.json')
            Path(part).write_text('part version 1')
            panel = {
                'details': {
                    'G': {
                        'measurements': [
                            {'source': {'handle': 'H'}, 'value': 0.88},
                            {'source': {'handle': 'S'}, 'value': 2},
                        ]
                    }
                }
            }
            mappings = {
                'G': {'measurements:H': part, 'measurements:S': 'assembly'}
            }
            report = {
                'component_assignments': mappings,
                'panel_sha256': file_digest(path),
                'assignment_part_sha256': {part: file_digest(part)},
            }
            self.assertEqual(
                restore_assignments(report, path, panel, [part]), mappings
            )
            with self.assertRaisesRegex(ValueError, 'Load the assigned part'):
                restore_assignments(report, path, panel, [])
            path.write_text('panel version 2')
            with self.assertRaisesRegex(ValueError, 'exact panel'):
                restore_assignments(report, path, panel, [part])

    def test_same_value_does_not_confirm_part_association(self):
        dim = {
            'category': 'diameter',
            'value': 0.88,
            'unit': 'inch',
            'verified': True,
            'source': {'handle': 'H'},
        }
        panel = {'details': {'G': {'measurements': [dim]}}}
        part = {
            'purpose': 'part_measurements',
            'part_number': 'candidate',
            'measurements': [dim],
        }
        result = compare_detail_to_part(
            panel, part, 'G', comparison_mode='displayed_values'
        )
        self.assertEqual(result['association_status'], 'UNCONFIRMED')
        assigned = compare_assigned_detail(
            panel, 'G', {'light': part}, {'measurements:H': 'light'}
        )
        self.assertEqual(
            assigned['parts']['light']['association_status'], 'CONFIRMED'
        )


if __name__ == '__main__':
    unittest.main()
