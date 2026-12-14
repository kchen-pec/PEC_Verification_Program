"""Adversarial requirements and review inputs that must not create false PASS."""

from copy import deepcopy
import unittest

from comparison.detail_part import compare_detail_to_part
from comparison.component_assignment import compare_assigned_detail
from input.annotations import parse_annotations
from output.pdf_review import apply_pdf_review


def measurement(value=1, **extra):
    return dict(
        category='linear', value=value, unit='inch', verified=True, **extra
    )


class WorkflowEdgeCases(unittest.TestCase):

    def compare(self, requirements, evidence, **detail_extra):
        return compare_detail_to_part(
            {'details': {'A': dict(measurements=requirements, **detail_extra)}},
            {
                'purpose': 'part_measurements',
                'part_number': 'P',
                'measurements': evidence,
            },
            'A',
            comparison_mode='displayed_values',
        )

    def test_invalid_required_quantities_cannot_erase_requirements(self):
        for quantity in (0, -1, 1.5, True, 'NaN', float('inf')):
            with self.subTest(quantity=quantity):
                report = self.compare(
                    [measurement(quantity=quantity)], [measurement()]
                )
                self.assertEqual(report['status'], 'REVIEW')
                self.assertFalse(report['requirements_satisfied'])

    def test_invalid_part_quantities_do_not_supply_requirements(self):
        for quantity in (0, -1, 1.5, True, float('inf')):
            with self.subTest(quantity=quantity):
                report = self.compare(
                    [measurement()], [measurement(quantity=quantity)]
                )
                self.assertNotEqual(report['status'], 'PASS')
                self.assertFalse(report['matched']['measurements'])

    def test_negative_and_overflow_values_cannot_match(self):
        for value in (-1, '1e400', float('nan'), float('inf'), True):
            with self.subTest(value=value):
                self.assertEqual(
                    self.compare([measurement(value)], [measurement(value)])[
                        'status'
                    ],
                    'REVIEW',
                )

    def test_unknown_units_and_incompatible_category_unit_need_review(self):
        for category, unit in [
            ('linear', 'furlong?'),
            ('angle', 'inch'),
            ('linear', 'degree'),
        ]:
            with self.subTest(category=category, unit=unit):
                item = dict(measurement(), category=category, unit=unit)
                self.assertEqual(
                    self.compare([item], [item])['status'], 'REVIEW'
                )

    def test_malformed_thread_does_not_crash_or_pass(self):
        for thread in (
            {'thread': 'M6'},
            {'thread': None, 'quantity': 1},
            {'thread': '', 'quantity': 1},
            {'thread': 'M6', 'quantity': 0},
        ):
            with self.subTest(thread=thread):
                self.assertEqual(
                    self.compare(
                        [measurement()],
                        [measurement()],
                        thread_callouts=[thread],
                    )['status'],
                    'REVIEW',
                )

    def test_hole_only_requirements_are_not_automatically_passed(self):
        self.assertEqual(
            self.compare(
                [], [], hole_callouts=[{'value': 0.22, 'quantity': 3}]
            )['status'],
            'REVIEW',
        )

    def test_reviewed_evidence_is_not_blocked_by_unverified_duplicate_extra(
        self,
    ):
        report = self.compare(
            [measurement()],
            [measurement(), dict(measurement(), verified=False)],
        )
        self.assertEqual(report['status'], 'PASS')

    def test_repeated_pdf_evidence_cannot_satisfy_two_measurements(self):
        evidence = measurement(id='p1-t1', source={'type': 'PDF', 'page': 1})
        report = self.compare(
            [measurement(quantity=2)], [evidence, deepcopy(evidence)]
        )
        self.assertNotEqual(report['status'], 'PASS')
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['count'], 1
        )

    def test_distinct_pdf_evidence_can_satisfy_equal_measurements(self):
        report = self.compare(
            [measurement(quantity=2)],
            [measurement(id='p1-t1'), measurement(id='p1-t2')],
        )
        self.assertEqual(report['status'], 'PASS')

    def test_overall_dimension_does_not_replace_explicit_part_cutout(self):
        report = self.compare(
            [measurement(1.46, feature='cutout')],
            [
                measurement(1.46, feature='overall width'),
                measurement(1.40, feature='cutout width'),
            ],
        )
        self.assertNotEqual(report['status'], 'PASS')

    def test_unassociated_cutout_label_remains_reviewable(self):
        def text(value, handle, x, y):
            return {
                'text': value,
                'source': {'handle': handle},
                'height': 0.5,
                'visual_bbox': {'x0': x, 'x1': x + 1, 'y0': y, 'y1': y + 0.5},
            }

        records = [text('1.46 CUTOUT', '1', 0, 10), text('CUTOUT', '2', 20, 10)]
        items, _, unresolved = parse_annotations(records, 'inch')
        self.assertTrue(unresolved)
        report = self.compare(items, items, unresolved_dimensions=unresolved)
        self.assertEqual(report['status'], 'REVIEW')
        self.assertEqual(report['quality_status'], 'REVIEW')
        self.assertTrue(report['panel_quality']['unresolved'])

    def test_unused_part_does_not_block_completed_assignment(self):
        panel = {
            'details': {
                'A': {'measurements': [measurement(source={'handle': 'X'})]}
            }
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'measurements': [measurement()],
        }
        report = compare_assigned_detail(
            panel,
            'A',
            {'used': part, 'unused': part},
            {'measurements:X': 'used'},
        )
        self.assertEqual(report['status'], 'PASS')

    def review_inputs(self):
        candidate = dict(
            measurement(), id='p1-t1', source={'page': 1, 'bbox': [1, 1, 2, 2]}
        )
        raw = {
            'source': {'sha256': 'source'},
            'extraction_id': 'run',
            'selected_pages': [1],
            'measurements': [],
            'thread_callouts': [],
            'unresolved_dimensions': [candidate],
        }
        review = {
            'sha256': 'source',
            'extraction_id': 'run',
            'selected_pages': [1],
            'decisions': {'p1-t1': {'action': 'accept', 'feature': 'cutout'}},
        }
        return raw, review

    def test_duplicate_pdf_candidate_ids_are_rejected(self):
        raw, review = self.review_inputs()
        raw['unresolved_dimensions'].append(
            deepcopy(raw['unresolved_dimensions'][0])
        )
        with self.assertRaises(ValueError):
            apply_pdf_review(raw, review)

    def test_malformed_pdf_decisions_report_validation_error(self):
        for value in (None, [], 'accept', {'action': 'accept', 'feature': 123}):
            with self.subTest(value=value):
                raw, review = self.review_inputs()
                review['decisions']['p1-t1'] = value
                with self.assertRaises(ValueError):
                    apply_pdf_review(raw, review)
