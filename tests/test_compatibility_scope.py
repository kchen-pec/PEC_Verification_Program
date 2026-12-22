"""Cutout/diameter checks and explicitly labeled reference spacing."""

from copy import deepcopy
import unittest

from comparison.compatibility_scope import panel_layout
from comparison.detail_part import compare_detail_to_part
from comparison.manual_review import correct_measurement
from desktop_app import PanelPartApp


def dimension(value, category='linear', feature=None, handle='H'):
    return {
        'category': category,
        'value': value,
        'unit': 'inch',
        'feature': feature,
        'verified': True,
        'source': {'handle': handle},
    }


class CompatibilityScopeTests(unittest.TestCase):

    def compare(self, panel_items, part_items):
        panel = {'details': {'D': {'measurements': panel_items}}}
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'measurements': part_items,
        }
        return compare_detail_to_part(
            panel,
            part,
            'D',
            comparison_mode='displayed_values',
            comparison_scope='cutout_diameter',
        )

    def test_explicit_cutout_diameter_is_required(self):
        required = [
            dimension(2, feature='cutout width'),
            dimension(0.88, 'diameter', feature='cutout hole', handle='H2'),
        ]
        report = self.compare(
            required, [dimension(2, feature='cutout width', handle='P')]
        )
        self.assertEqual(report['status'], 'REVIEW')
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['display_key'],
            ['diameter', 0.88, 'inch'],
        )

    def test_unassigned_extra_diameter_does_not_expand_labeled_cutout_check(
        self,
    ):
        required = [
            dimension(1.46, feature='cutout width'),
            dimension(1.01, feature='cutout height', handle='C2'),
            dimension(0.14, 'diameter', handle='EXTRA'),
        ]
        report = self.compare(required, required[:2])
        # The cutout matches, but the unassigned hole beside it is unchecked.
        self.assertEqual(report['status'], 'REVIEW')
        self.assertFalse(report['requirements_satisfied'])
        self.assertIn(
            'panel holes beside the cutout are not checked against this part',
            report['review_reasons'],
        )
        self.assertFalse(report['missing_from_part']['measurements'])
        self.assertEqual(report['layout_requirements'][0]['value'], 0.14)
        self.assertIn(
            'outside the labeled cutout',
            report['layout_requirements'][0]['context_reason'],
        )

    def test_assigning_extra_diameter_explicitly_adds_it_to_part_check(self):
        from comparison.component_assignment import compare_assigned_detail

        required = [
            dimension(2, feature='cutout width'),
            dimension(0.14, 'diameter', handle='EXTRA'),
        ]
        panel = {'details': {'C': {'measurements': required}}}
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'measurements': required[:1],
        }
        report = compare_assigned_detail(
            panel,
            'C',
            {'part': part},
            {'measurements:H': 'part', 'measurements:EXTRA': 'part'},
            comparison_scope='cutout_diameter',
        )
        self.assertEqual(report['parts']['part']['status'], 'REVIEW')
        self.assertEqual(
            report['parts']['part']['missing_from_part']['measurements'][0][
                'display_key'
            ][1],
            0.14,
        )
        self.assertNotIn('_part_requirement', required[1])

    def test_panel_designed_spacing_does_not_block_hole_match(self):
        required = [
            dimension(0.88, 'diameter'),
            dimension(2, handle='S'),
            dimension(4, handle='S2'),
        ]
        report = self.compare(
            required, [dimension(0.88, 'diameter', handle='P')]
        )
        # The hole matches, but 2 and 4 could also be an unlabelled opening.
        self.assertTrue(report['requirements_satisfied'])
        self.assertEqual(report['status'], 'REVIEW')
        self.assertEqual(report['missing_from_part']['measurements'], [])
        self.assertEqual(
            [item['value'] for item in report['uncompared_sizes']], [2, 4]
        )
        self.assertIn('2, 4', ' '.join(report['review_reasons']))

    def test_unlabelled_opening_passes_only_when_the_part_has_its_sizes(self):
        required = [
            dimension(5.15),
            dimension(3.42, handle='H2'),
            dimension(0.14, 'diameter', handle='H3'),
        ]
        hole = dimension(0.14, 'diameter', handle='P')
        for sizes, expected in (
            ((9, 7), 'REVIEW'),
            ((5.15, 7), 'REVIEW'),
            ((5.15, 3.42), 'PASS'),
        ):
            report = self.compare(
                required,
                [hole]
                + [dimension(v, handle=f'P{v}') for v in sizes],
            )
            self.assertEqual(report['status'], expected, sizes)

    def test_unread_unlabelled_size_blocks_a_clean_pass(self):
        panel = {'details': {'D': {
            'measurements': [dimension(0.14, 'diameter')],
            'unresolved_dimensions': [dimension(3.42, handle='H2')],
        }}}
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'measurements': [dimension(0.14, 'diameter', handle='P')],
        }
        report = compare_detail_to_part(
            panel, part, 'D', comparison_mode='displayed_values',
            comparison_scope='cutout_diameter',
        )
        self.assertEqual(report['status'], 'REVIEW')
        self.assertIn('3.42', ' '.join(report['review_reasons']))

    def test_equal_numbers_without_spacing_labels_do_not_establish_spacing(
        self,
    ):
        report = self.compare(
            [dimension(2, feature='mounting hole spacing')],
            [dimension(2, handle='P')],
        )
        self.assertEqual(report['status'], 'NOT_APPLICABLE')
        self.assertFalse(report['matched']['measurements'])
        self.assertEqual(len(report['layout_requirements']), 1)

    def test_matching_spacing_labels_compare_values_even_when_unequal(self):
        required = [
            dimension(0.88, 'diameter'),
            dimension(2, feature='Mounting-hole spacing', handle='S'),
        ]
        evidence = [
            dimension(0.88, 'diameter', handle='P'),
            dimension(3, feature='mounting hole spacing', handle='PS'),
        ]
        report = self.compare(required, evidence)
        self.assertEqual(report['status'], 'REVIEW')
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['display_key'][1], 2
        )
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['feature'],
            'mounting hole spacing',
        )
        evidence[1]['value'] = 2
        self.assertEqual(self.compare(required, evidence)['status'], 'PASS')

    def test_different_spacing_features_cannot_cross_match_equal_values(self):
        required = [dimension(2, feature='horizontal spacing')]
        report = self.compare(
            required, [dimension(2, feature='vertical spacing')]
        )
        self.assertFalse(report['matched']['measurements'])
        self.assertEqual(report['status'], 'NOT_APPLICABLE')

    def test_cutout_value_cannot_supply_labeled_spacing(self):
        required = [dimension(2, feature='mounting spacing')]
        evidence = [
            dimension(2, feature='cutout width'),
            dimension(3, feature='mounting spacing', handle='P2'),
        ]
        report = self.compare(required, evidence)
        self.assertEqual(report['status'], 'MISSING')
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['display_key'][1], 2
        )

    def test_manual_layout_assignment_still_excludes_spacing(self):
        detail = {'measurements': [dimension(2, feature='mounting spacing')]}
        refs = [{'measurements': [dimension(2, feature='mounting spacing')]}]
        layout = panel_layout(detail, refs, {'measurements:H': 'assembly'})
        self.assertEqual(layout['requirements'][0]['value'], 2)


class ManualCorrectionTests(unittest.TestCase):

    def test_confirmation_and_reason_required(self):
        original = {'measurements': [dimension(0.87, 'diameter')]}
        for confirmed, reason in [(False, 'checked'), (True, ''), (True, None)]:
            with self.assertRaises(ValueError):
                correct_measurement(
                    original,
                    'measurements',
                    0,
                    {'value': 0.88, 'feature': 'mounting hole'},
                    reason=reason,
                    confirmed=confirmed,
                )

    def test_override_preserves_original_and_recalculates(self):
        original = {'measurements': [dimension(0.87, 'diameter')]}
        snapshot = deepcopy(original)
        corrected = correct_measurement(
            original,
            'measurements',
            0,
            {'value': 0.88, 'feature': 'mounting hole'},
            reason='Confirmed .88 on the source drawing',
            confirmed=True,
        )
        self.assertEqual(original, snapshot)
        self.assertEqual(corrected['measurements'][0]['value'], 0.88)
        self.assertEqual(
            corrected['measurements'][0]['original_annotation']['value'], 0.87
        )
        self.assertEqual(
            corrected['manual_corrections'][0]['before']['value'], 0.87
        )
        app = object.__new__(PanelPartApp)
        app.panel_data = {
            'details': {'D': {'measurements': [dimension(0.88, 'diameter')]}}
        }
        app.results = [
            {
                'path': 'part',
                'error': None,
                'part': dict(
                    original, purpose='part_measurements', part_number='P'
                ),
            }
        ]
        app.component_assignments = {}
        app.component_reports = {}
        app.manual_corrections = []
        app.comparison_mode = 'displayed_values'
        app.comparison_scope = 'cutout_diameter'
        app._apply_manual_correction(
            'part',
            'D',
            'Part',
            'measurements',
            0,
            {'value': 0.88, 'feature': 'mounting hole'},
            'Checked drawing',
            True,
        )
        self.assertEqual(
            app.results[0]['comparison']['results']['D']['status'], 'PASS'
        )
        self.assertEqual(app.manual_corrections[0]['before']['value'], 0.87)

    def test_pending_source_conflict_can_be_overridden_explicitly(self):
        candidate = dict(
            dimension(0.88, 'diameter'),
            requires_source_confirmation=True,
            verified=False,
        )
        corrected = correct_measurement(
            {'unresolved_dimensions': [candidate]},
            'unresolved_dimensions',
            0,
            {'feature': 'mounting hole'},
            reason='Verified matching source crop',
            confirmed=True,
        )
        self.assertFalse(corrected['unresolved_dimensions'])
        self.assertFalse(
            corrected['measurements'][0]['requires_source_confirmation']
        )
        self.assertTrue(
            corrected['measurements'][0]['source_correction_confirmed']
        )

    def test_invalid_override_cannot_change_comparison_inputs(self):
        original = {'measurements': [dimension(1)]}
        with self.assertRaises(ValueError):
            correct_measurement(
                original,
                'measurements',
                0,
                {'value': float('nan'), 'feature': 'cutout'},
                reason='test',
                confirmed=True,
            )
        self.assertEqual(original['measurements'][0]['value'], 1)


if __name__ == '__main__':
    unittest.main()
