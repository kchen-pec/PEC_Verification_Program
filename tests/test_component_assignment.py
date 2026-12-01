import unittest

from comparison.component_assignment import compare_assigned_detail, requirements, suggest_assignments
from comparison.detail_part import compare_all_details


def dimension(value, handle):
    return {
        'category': 'linear',
        'value': value,
        'unit': 'inch',
        'verified': True,
        'source': {'handle': handle},
    }


def part(name, value):
    return {
        'purpose': 'part_measurements',
        'part_number': name,
        'measurements': [dimension(value, name)],
        'thread_callouts': [],
    }


class ComponentAssignmentTests(unittest.TestCase):

    def test_exact_matches_are_automatically_assigned_across_parts(self):
        panel = {
            'details': {
                'A': {
                    'measurements': [
                        dimension(0.88, 'H1'),
                        dimension(0.125, 'H2'),
                    ]
                }
            }
        }
        parts = {
            'switch.pdf': part('switch', 0.88),
            'nameplate.pdf': part('nameplate', 0.125),
        }
        results = [
            {
                'path': path,
                'part': value,
                'error': None,
                'comparison': compare_all_details(
                    panel, value, comparison_mode='displayed_values'
                ),
            }
            for path, value in parts.items()
        ]
        suggested = suggest_assignments(panel, results)
        self.assertEqual(
            suggested['A'],
            {
                'measurements:H1': 'switch.pdf',
                'measurements:H2': 'nameplate.pdf',
            },
        )
        report = compare_assigned_detail(panel, 'A', parts, suggested['A'])
        self.assertEqual(report['status'], 'PASS')

    def test_automatic_assignment_does_not_reuse_one_source_occurrence(self):
        panel = {
            'details': {
                'A': {
                    'measurements': [
                        dimension(0.88, 'H1'),
                        dimension(0.88, 'H2'),
                    ]
                }
            }
        }
        candidate = part('switch', 0.88)
        results = [
            {
                'path': 'switch.pdf',
                'part': candidate,
                'error': None,
                'comparison': compare_all_details(
                    panel, candidate, comparison_mode='displayed_values'
                ),
            }
        ]
        suggested = suggest_assignments(panel, results)['A']
        self.assertEqual(
            sum(owner == 'switch.pdf' for owner in suggested.values()), 1
        )

    def test_ambiguous_match_stays_unassigned_even_if_another_value_is_unique(
        self,
    ):
        panel = {
            'details': {
                'A': {
                    'measurements': [
                        dimension(0.88, 'H1'),
                        dimension(0.125, 'H2'),
                    ]
                }
            }
        }
        both = part('both', 0.88)
        both['measurements'].append(dimension(0.125, 'B2'))
        parts = {'other.pdf': part('other', 0.88), 'both.pdf': both}
        results = [
            {
                'path': path,
                'part': value,
                'error': None,
                'comparison': compare_all_details(
                    panel, value, comparison_mode='displayed_values'
                ),
            }
            for path, value in parts.items()
        ]
        suggested = suggest_assignments(panel, results)['A']
        self.assertIsNone(suggested['measurements:H1'])
        self.assertEqual(suggested['measurements:H2'], 'both.pdf')

    def test_automatic_assignment_keeps_panel_layout_separate(self):
        hole = dict(dimension(0.88, 'H1'), category='diameter')
        spacing = dimension(3, 'S1')
        panel = {'details': {'A': {'measurements': [hole, spacing]}}}
        light = {
            'purpose': 'part_measurements',
            'part_number': 'light',
            'measurements': [dict(hole, source={'handle': 'P1'})],
        }
        results = [
            {
                'path': 'light.pdf',
                'part': light,
                'error': None,
                'comparison': compare_all_details(
                    panel,
                    light,
                    comparison_mode='displayed_values',
                    comparison_scope='cutout_diameter',
                ),
            }
        ]
        suggested = suggest_assignments(
            panel, results, comparison_scope='cutout_diameter'
        )['A']
        self.assertEqual(
            suggested,
            {'measurements:H1': 'light.pdf', 'measurements:S1': 'assembly'},
        )

    def test_scoped_spacing_match_is_assigned_to_its_part(self):
        hole = dict(dimension(0.88, 'H1'), category='diameter')
        spacing = dict(dimension(1.25, 'S1'), feature='HOLE SPACING')
        panel = {'details': {'A': {'measurements': [hole, spacing]}}}
        switch = {
            'purpose': 'part_measurements',
            'part_number': 'switch',
            'measurements': [
                dict(hole, source={'handle': 'P1'}),
                dict(spacing, feature='hole spacing', source={'handle': 'P2'}),
            ],
        }
        results = [
            {
                'path': 'switch.pdf',
                'part': switch,
                'error': None,
                'comparison': compare_all_details(
                    panel,
                    switch,
                    comparison_mode='displayed_values',
                    comparison_scope='cutout_diameter',
                ),
            }
        ]
        suggested = suggest_assignments(
            panel, results, comparison_scope='cutout_diameter'
        )['A']
        self.assertEqual(
            suggested,
            {'measurements:H1': 'switch.pdf', 'measurements:S1': 'switch.pdf'},
        )

    def test_detail_g_light_hole_and_panel_spacing_have_separate_results(self):
        hole = dict(dimension(0.88, 'H1'), category='diameter')
        spacing = dimension(3, 'S1')
        spacing['verified'] = False
        panel = {
            'details': {
                'DETAIL G': {
                    'measurements': [hole, spacing],
                    'unverified_measurements': [spacing],
                }
            }
        }
        light = {
            'purpose': 'part_measurements',
            'part_number': 'CL100',
            'measurements': [dict(hole, source={'handle': 'P1'})],
        }
        assignments = {
            'measurements:H1': 'light',
            'measurements:S1': 'assembly',
        }
        for mode in ('displayed_values', 'verified'):
            with self.subTest(mode=mode):
                report = compare_assigned_detail(
                    panel,
                    'DETAIL G',
                    {'light': light},
                    assignments,
                    comparison_mode=mode,
                )
                self.assertEqual(report['part_compatibility'], 'PASS')
                self.assertEqual(report['panel_layout']['status'], 'REVIEW')
                self.assertEqual(
                    report['parts']['light']['missing_from_part'][
                        'measurements'
                    ],
                    [],
                )
                self.assertEqual(
                    report['parts']['light']['panel_quality']['unverified'], []
                )
                self.assertFalse(
                    report['panel_layout']['requirements'][0]['verified']
                )
        assignments['measurements:S1'] = None
        report = compare_assigned_detail(
            panel, 'DETAIL G', {'light': light}, assignments
        )
        self.assertEqual(report['part_compatibility'], 'REVIEW')
        self.assertEqual(
            report['parts']['light']['missing_from_part']['measurements'][0][
                'display_key'
            ][1],
            3,
        )

    def test_layout_only_detail_does_not_claim_part_pass(self):
        panel = {'details': {'A': {'measurements': [dimension(2, 'S1')]}}}
        report = compare_assigned_detail(
            panel, 'A', {'one': part('one', 2)}, {'measurements:S1': 'assembly'}
        )
        self.assertEqual(report['part_compatibility'], 'NOT_APPLICABLE')
        self.assertEqual(report['parts']['one']['status'], 'NOT_APPLICABLE')
        self.assertFalse(report['requirements_satisfied'])
        self.assertEqual(report['overall_status'], 'REVIEW')

    def setUp(self):
        self.panel = {
            'details': {
                'DETAIL A': {
                    'measurements': [
                        dimension(5.47, 'A1'),
                        dimension(7.36, 'A2'),
                    ],
                    'thread_callouts': [],
                    'hole_callouts': [],
                    'unresolved_dimensions': [],
                }
            }
        }
        self.parts = {'one': part('one', 5.47), 'two': part('two', 7.36)}

    def test_scopes_one_detail_to_two_parts(self):
        result = compare_assigned_detail(
            self.panel,
            'DETAIL A',
            self.parts,
            {'measurements:A1': 'one', 'measurements:A2': 'two'},
        )
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(
            [r['status'] for r in result['parts'].values()], ['PASS', 'PASS']
        )

    def test_unassigned_stays_in_part_scope_but_layout_is_separate(self):
        for owner in (None, 'assembly'):
            with self.subTest(owner=owner):
                result = compare_assigned_detail(
                    self.panel,
                    'DETAIL A',
                    self.parts,
                    {'measurements:A1': 'one', 'measurements:A2': owner},
                )
                self.assertEqual(
                    result['status'],
                    'PASS' if owner == 'assembly' else 'REVIEW',
                )

    def test_equal_values_have_separate_ids(self):
        self.panel['details']['DETAIL A']['measurements'][1]['value'] = 5.47
        self.assertEqual(
            len(requirements(self.panel['details']['DETAIL A'])), 2
        )

    def test_satisfied_part_and_detail_pass_with_ownership_notes(self):
        self.panel['details']['DETAIL A']['measurements'] = [
            dimension(0.88, 'A1')
        ]
        self.parts = {'one': part('one', 0.88)}
        result = compare_assigned_detail(self.panel, 'DETAIL A', self.parts, {})
        report = result['parts']['one']
        self.assertEqual(report['status'], 'PASS')
        self.assertTrue(report['requirements_satisfied'])
        self.assertEqual(report['quality_status'], 'REVIEW')
        self.assertEqual(report['missing_from_part']['measurements'], [])
        self.assertEqual(result['status'], 'PASS')
        self.assertTrue(result['requirements_satisfied'])
        self.assertEqual(result['quality_status'], 'REVIEW')

    def test_partial_candidates_do_not_combine_into_a_pass(self):
        result = compare_assigned_detail(self.panel, 'DETAIL A', self.parts, {})
        self.assertFalse(result['requirements_satisfied'])
        self.assertEqual(result['status'], 'REVIEW')

    def test_layout_spacing_does_not_need_to_exist_in_part_drawing(self):
        assignments = {'measurements:A1': 'one', 'measurements:A2': 'assembly'}
        result = compare_assigned_detail(
            self.panel, 'DETAIL A', self.parts, assignments
        )
        self.assertTrue(result['requirements_satisfied'])
        self.assertEqual(result['part_compatibility'], 'PASS')
        self.assertEqual(result['panel_layout']['status'], 'REVIEW')
        self.assertEqual(result['overall_status'], 'REVIEW')
        self.assertEqual(
            result['parts']['one']['missing_from_part']['measurements'], []
        )
        self.assertEqual(
            result['panel_layout']['requirements'][0]['value'], 7.36
        )
        self.assertEqual(
            result['panel_layout']['requirements'][0]['source']['handle'], 'A2'
        )

    def test_verified_mode_still_requires_ownership_review(self):
        self.panel['details']['DETAIL A']['measurements'] = [
            dimension(0.88, 'A1')
        ]
        result = compare_assigned_detail(
            self.panel,
            'DETAIL A',
            {'one': part('one', 0.88)},
            {},
            comparison_mode='verified',
        )
        self.assertEqual(result['parts']['one']['status'], 'REVIEW')

    def test_partial_assignment_keeps_unentered_measurement_missing(self):
        for owner in (None,):
            with self.subTest(owner=owner):
                result = compare_assigned_detail(
                    self.panel,
                    'DETAIL A',
                    self.parts,
                    {'measurements:A1': 'one', 'measurements:A2': owner},
                )
                report = result['parts']['one']
                self.assertEqual(report['status'], 'REVIEW')
                self.assertEqual(
                    report['missing_from_part']['measurements'][0][
                        'display_key'
                    ][1],
                    7.36,
                )
                self.assertFalse(report['requirements_satisfied'])

    def test_empty_assignment_keeps_original_missing_values(self):
        result = compare_assigned_detail(self.panel, 'DETAIL A', self.parts, {})
        self.assertEqual(
            result['parts']['one']['missing_from_part']['measurements'][0][
                'display_key'
            ][1],
            7.36,
        )
        self.assertEqual(
            result['parts']['two']['missing_from_part']['measurements'][0][
                'display_key'
            ][1],
            5.47,
        )

    def test_assignment_does_not_supply_missing_measurement(self):
        result = compare_assigned_detail(
            self.panel,
            'DETAIL A',
            self.parts,
            {'measurements:A1': 'one', 'measurements:A2': 'one'},
        )
        report = result['parts']['one']
        self.assertEqual(report['status'], 'REVIEW')
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['display_key'][1],
            7.36,
        )

    def test_reassigning_back_to_unassigned_restores_missing(self):
        compare_assigned_detail(
            self.panel,
            'DETAIL A',
            self.parts,
            {'measurements:A1': 'one', 'measurements:A2': 'two'},
        )
        result = compare_assigned_detail(
            self.panel,
            'DETAIL A',
            self.parts,
            {'measurements:A1': 'one', 'measurements:A2': None},
        )
        self.assertEqual(
            result['parts']['one']['missing_from_part']['measurements'][0][
                'display_key'
            ][1],
            7.36,
        )

    def test_stale_assignment_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Stale'):
            compare_assigned_detail(
                self.panel, 'DETAIL A', self.parts, {'measurements:OLD': 'one'}
            )

    def test_unchecked_hole_callout_blocks_pass(self):
        self.panel['details']['DETAIL A']['hole_callouts'] = [
            {'category': 'hole', 'value': 1, 'source': {'handle': 'H1'}}
        ]
        result = compare_assigned_detail(
            self.panel,
            'DETAIL A',
            self.parts,
            {
                'measurements:A1': 'one',
                'measurements:A2': 'two',
                'hole_callouts:H1': 'one',
            },
        )
        # Matched values alone must not pass while the hole callout is unchecked.
        self.assertNotEqual(result['status'], 'PASS')
        self.assertNotEqual(result['parts']['one']['status'], 'PASS')
        self.assertIn(
            'hole callouts require feature comparison',
            result['parts']['one']['review_reasons'],
        )


if __name__ == '__main__':
    unittest.main()
