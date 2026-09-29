import unittest

from input.annotations import parse_annotations
from comparison.detail_part import compare_detail_to_part


def record(text, handle, y):
    return {
        'text': text,
        'height': 0.6,
        'source': {'handle': handle},
        'visual_bbox': {'x0': 0, 'x1': 5, 'y0': y, 'y1': y + 0.6},
    }


class AnnotationComparisonTests(unittest.TestCase):

    def test_cutout_dimensions_are_required_without_offsets_and_hole_spacing(
        self,
    ):
        records = [
            record('1.46', '1', 12),
            record('CUTOUT', '2', 11.3),
            record('1.01', '3', 8),
            record('CUTOUT', '4', 7.3),
            record('0.73', '5', 4),
            record('1.40', '6', 2),
        ]
        measurements, _, _ = parse_annotations(records, 'inch')
        self.assertEqual(
            [m['value'] for m in measurements if m['feature'] == 'cutout'],
            [1.46, 1.01],
        )
        panel = {
            'details': {
                'DETAIL C': {
                    'measurements': measurements,
                    'unverified_measurements': measurements,
                }
            }
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'measurements': measurements[:2],
        }
        report = compare_detail_to_part(
            panel, part, 'DETAIL C', comparison_mode='displayed_values'
        )
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(report['requirement_scope'], 'cutout')
        self.assertEqual(len(report['context_requirements']['measurements']), 2)
        part['measurements'] = measurements[:1]
        report = compare_detail_to_part(
            panel, part, 'DETAIL C', comparison_mode='displayed_values'
        )
        self.assertEqual(report['status'], 'REVIEW')
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['display_key'][1],
            1.01,
        )

    def test_inline_cutout_and_ambiguous_separate_label(self):
        measurements, _, _ = parse_annotations(
            [record('1.46 CUTOUT', '1', 12)], 'inch'
        )
        self.assertEqual(measurements[0]['feature'], 'cutout')
        measurements, _, _ = parse_annotations(
            [
                record('1.46', '1', 12),
                record('1.01', '2', 12),
                record('CUTOUT', '3', 11.3),
            ],
            'inch',
        )
        self.assertTrue(all(m['feature'] is None for m in measurements))

    def test_displayed_requirements_compare_and_preserve_quantities(self):
        records = [
            record('0.47', '1', 12),
            record('0.47', '2', 10),
            record('0.136 DIA.', '3', 8),
            record('2 HOLES', '4', 7.2),
            record('#4-40 UNC-2B', '5', 5),
            record('2 HOLES', '6', 4.2),
            record('0.16x0.25', '7', 2),
        ]
        measurements, threads, unresolved = parse_annotations(records, None)
        self.assertEqual(len(measurements), 3)
        self.assertEqual(measurements[-1]['quantity'], 2)
        self.assertEqual(threads[0]['thread'], '4-40UNC-2B')
        self.assertEqual(threads[0]['quantity'], 2)
        self.assertEqual(len(unresolved), 1)
        panel = {
            'details': {
                'DETAIL A': {
                    'measurements': measurements,
                    'thread_callouts': threads,
                }
            }
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'test',
            'measurements': measurements.copy(),
            'thread_callouts': threads,
        }
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(
            sum(x['count'] for x in report['matched']['measurements']), 4
        )
        self.assertTrue(report['threads_match'])
        self.assertEqual(report['status'], 'REVIEW')
        displayed = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(displayed['status'], 'PASS')
        self.assertFalse(displayed['geometry_verified'])
        self.assertTrue(displayed['notes'])
        part['measurements'].pop(0)
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertFalse(report['measurements_match'])
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['count'], 1
        )
        displayed = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(displayed['status'], 'REVIEW')
        panel['details']['DETAIL A']['unresolved_dimensions'] = unresolved
        displayed = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(displayed['status'], 'REVIEW')

    def test_display_mode_matches_native_values_and_retains_verification_note(
        self,
    ):
        item = {
            'category': 'linear',
            'value': 1,
            'unit': 'inch',
            'verified': False,
            'source': {'type': 'DXF', 'handle': '1'},
        }
        panel = {'details': {'DETAIL A': {'measurements': [item]}}}
        part = {
            'purpose': 'part_measurements',
            'part_number': 'x',
            'measurements': [item],
        }
        report = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(report['quality_status'], 'REVIEW')
        self.assertTrue(report['review_reasons'])
        self.assertFalse(report['geometry_verified'])
