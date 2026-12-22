"""Focused panel-detail to known-part comparison tests."""

import unittest

from comparison.detail_part import compare_all_details, compare_detail_to_part


def measurement(value, handle):
    return {
        'category': 'linear',
        'feature': None,
        'value': value,
        'unit': 'inch',
        'verified': True,
        'source': {'handle': handle},
    }


class DetailPartComparisonTests(unittest.TestCase):

    def test_displayed_pass_keeps_extraction_review_separate(self):
        panel, part = self.inputs()
        detail = panel['details']['DETAIL A']
        detail['measurements'][0]['verified'] = False
        detail['thread_callouts'][0]['status'] = 'REVIEW'
        report = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(report['status'], 'PASS')
        self.assertTrue(report['requirements_satisfied'])
        self.assertEqual(report['quality_status'], 'REVIEW')
        self.assertTrue(report['review_reasons'])
        self.assertFalse(report['geometry_verified'])
        self.assertEqual(
            report['missing_from_part'], {'measurements': [], 'threads': []}
        )
        strict = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='verified'
        )
        self.assertEqual(strict['status'], 'REVIEW')

    def test_displayed_last_required_occurrence_changes_status_to_pass(self):
        panel, part = self.inputs()
        last = part['measurements'].pop()
        panel['details']['DETAIL A']['measurements'][0]['verified'] = False
        before = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(before['status'], 'REVIEW')
        self.assertEqual(before['quality_status'], 'REVIEW')
        self.assertTrue(before['missing_from_part']['measurements'])
        part['measurements'].append(last)
        after = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(after['status'], 'PASS')
        self.assertEqual(after['quality_status'], 'REVIEW')

    def test_displayed_pass_when_requirements_match_despite_document_review(
        self,
    ):
        panel, part = self.inputs()
        part['source'] = {'format': 'PDF'}
        part['coverage_confirmed'] = False
        for thread in part['thread_callouts']:
            thread['status'] = 'RESOLVED'
        # One reading for both equal sizes: two could be a repeated dimension.
        part['measurements'] = [
            dict(measurement(0.47, 'A1'), quantity=2),
            measurement(0.37, 'A3'),
        ]
        part['measurements'].append(measurement(99, 'EXTRA'))
        report = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(report['status'], 'PASS')
        self.assertTrue(report['requirements_satisfied'])
        self.assertEqual(report['quality_status'], 'REVIEW')
        self.assertTrue(report['review_reasons'])
        self.assertFalse(report['geometry_verified'])
        self.assertTrue(report['extra_in_part']['measurements'])

    def test_displayed_pending_pdf_value_is_not_satisfied(self):
        panel = {
            'details': {'DETAIL A': {'measurements': [measurement(5.47, 'A1')]}}
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'source': {'format': 'PDF'},
            'measurements': [],
            'unresolved_dimensions': [measurement(5.47, 'P1')],
        }
        report = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(report['status'], 'MISSING')
        self.assertFalse(report['requirements_satisfied'])
        self.assertTrue(report['pending_review']['measurements'])

    def test_displayed_empty_requirements_do_not_pass(self):
        panel, part = self.inputs()
        panel['details']['DETAIL A'] = {}
        report = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(report['status'], 'REVIEW')
        self.assertFalse(report['requirements_satisfied'])

    def test_displayed_missing_requirement_does_not_pass(self):
        panel, part = self.inputs()
        part['measurements'].pop()
        report = compare_detail_to_part(
            panel, part, 'DETAIL A', comparison_mode='displayed_values'
        )
        self.assertEqual(report['status'], 'REVIEW')
        self.assertFalse(report['requirements_satisfied'])

    def inputs(self):
        detail = {
            'measurements': [
                measurement(0.47, 'A1'),
                measurement(0.47, 'A2'),
                measurement(0.37, 'A3'),
            ],
            'thread_callouts': [{'thread': '4-40 UNC-2B', 'quantity': 2}],
            'unresolved_dimensions': [],
        }
        panel = {'details': {'DETAIL A': detail}}
        part = {
            'purpose': 'part_measurements',
            'part_number': 'ABC-123',
            'measurements': list(detail['measurements']),
            'thread_callouts': [{'thread': '4-40UNC-2B', 'quantity': 2}],
            'unresolved_dimensions': [],
        }
        return panel, part

    def test_equal_multisets_pass(self):
        panel, part = self.inputs()
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'PASS')
        self.assertTrue(report['measurements_match'])
        self.assertTrue(report['threads_match'])
        self.assertEqual(
            sum(item['count'] for item in report['matched']['measurements']), 3
        )
        self.assertEqual(
            sum(item['count'] for item in report['matched']['threads']), 1
        )

    def test_missing_duplicate_fails_and_is_reported(self):
        panel, part = self.inputs()
        part['measurements'].pop()
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'FAIL')
        self.assertFalse(report['measurements_match'])
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['count'], 1
        )

    def test_unresolved_panel_requirement_cannot_pass(self):
        panel, part = self.inputs()
        panel['details']['DETAIL A']['unresolved_dimensions'].append(
            {'display_value': '?'}
        )
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'REVIEW')

    def test_extra_part_measurements_and_unresolved_extras_do_not_fail(self):
        panel, part = self.inputs()
        part['measurements'].extend(
            [measurement(4.0, 'X1'), measurement(7.0, 'X2')]
        )
        part['unresolved_dimensions'].append({'display_value': 'unrelated'})
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'PASS')
        self.assertTrue(report['measurements_match'])
        self.assertEqual(len(report['extra_in_part']['measurements']), 2)

    def test_all_details_reports_matching_detail(self):
        panel, part = self.inputs()
        panel['details']['DETAIL B'] = {
            'measurements': [measurement(9.0, 'B1')],
            'thread_callouts': [],
            'unresolved_dimensions': [],
        }
        report = compare_all_details(panel, part)
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(report['matching_details'], ['DETAIL A'])
        self.assertEqual(report['results']['DETAIL B']['status'], 'FAIL')

    def test_rejects_panel_json_as_part_input(self):
        panel, _ = self.inputs()
        with self.assertRaisesRegex(ValueError, 'part-extract'):
            compare_all_details(panel, panel)

    def test_missing_numeric_value_returns_review_instead_of_crashing(self):
        panel, part = self.inputs()
        part['measurements'] = [
            {'category': 'linear', 'value': None, 'unit': 'inch'}
        ]
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'REVIEW')
        self.assertTrue(report['invalid_measurements']['part'])

    def test_suspicious_panel_measurement_forces_review(self):
        panel, part = self.inputs()
        panel['details']['DETAIL A']['invalid_measurements'] = [
            {
                'category': 'diameter',
                'value': 22050.44,
                'reason': 'outside expected range',
            }
        ]
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'REVIEW')
        self.assertTrue(report['panel_quality']['invalid'])

    def test_empty_detail_cannot_pass(self):
        panel, part = self.inputs()
        panel['details']['DETAIL A'] = {
            'measurements': [],
            'hole_callouts': [],
            'thread_callouts': [],
            'unresolved_dimensions': [],
        }
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'REVIEW')
        self.assertIn('no extracted requirements', report['review_reasons'][0])

    def test_report_keeps_original_inches_while_matching_mm(self):
        panel = {
            'details': {'DETAIL A': {'measurements': [measurement(1.0, 'A1')]}}
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'measurements': [
                dict(measurement(25.4, 'P1'), unit='mm'),
                dict(measurement(50, 'P2'), unit='mm'),
            ],
        }
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'PASS')
        matched = report['matched']['measurements'][0]
        self.assertEqual(matched['key'], ['linear', 25.4, 'mm'])
        self.assertEqual(matched['display_key'], ['linear', 1.0, 'inch'])
        self.assertEqual(
            report['extra_in_part']['measurements'][0]['display_key'],
            ['linear', 50, 'mm'],
        )
        part['measurements'] = []
        missing = compare_detail_to_part(panel, part, 'DETAIL A')[
            'missing_from_part'
        ]['measurements'][0]
        self.assertEqual(missing['display_key'], ['linear', 1.0, 'inch'])

    def test_raw_pdf_candidates_are_pending_not_missing_or_approved(self):
        panel = {
            'details': {
                'DETAIL A': {
                    'measurements': [measurement(1, 'A1'), measurement(1, 'A2')]
                }
            }
        }
        candidate = dict(
            measurement(25.4, 'P1'), unit='mm', verified=False, id='p1-t1'
        )
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'source': {'format': 'PDF'},
            'measurements': [],
            'unresolved_dimensions': [candidate],
        }
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'REVIEW')
        self.assertEqual(report['matched']['measurements'], [])
        self.assertEqual(
            report['pending_review']['measurements'][0]['count'], 1
        )
        self.assertEqual(
            report['pending_review']['measurements'][0]['candidates'][0]['id'],
            'p1-t1',
        )
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['count'], 1
        )
        self.assertFalse(report['measurements_match'])
        self.assertIn('Add Part Drawings', ' '.join(report['review_reasons']))
        self.assertFalse(candidate['verified'])

    def test_source_confirmed_pdf_cutout_value_can_satisfy_diameter_when_symbol_was_lost(
        self,
    ):
        panel = {
            'details': {
                'DETAIL E': {
                    'measurements': [
                        {**measurement(0.14, 'D1'), 'category': 'diameter'}
                    ],
                    'thread_callouts': [],
                    'unresolved_dimensions': [],
                }
            }
        }
        candidate = {
            **measurement(0.14, 'p1-t62'),
            'category': 'linear',
            'feature': 'Cutout',
            'id': 'p1-t62',
            'source': {'type': 'PDF', 'extraction': 'native_text'},
            'verified': True,
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'source': {'format': 'PDF'},
            'coverage_confirmed': False,
            'measurements': [candidate],
            'unresolved_dimensions': [],
            'thread_callouts': [],
            'review_decisions': {'p1-t62': {'source_verified': True}},
        }
        report = compare_detail_to_part(
            panel, part, 'DETAIL E', comparison_mode='displayed_values'
        )
        self.assertEqual(report['missing_from_part']['measurements'], [])
        self.assertEqual(
            report['matched']['measurements'][0]['key'],
            ['diameter', 3.556, 'mm'],
        )
        self.assertEqual(report['extra_in_part']['measurements'], [])
        self.assertTrue(report['requirements_satisfied'])
        self.assertEqual(report['status'], 'PASS')

    def test_unconfirmed_pdf_cutout_linear_value_does_not_satisfy_diameter(
        self,
    ):
        panel = {
            'details': {
                'DETAIL E': {
                    'measurements': [
                        {**measurement(0.14, 'D1'), 'category': 'diameter'}
                    ],
                    'thread_callouts': [],
                    'unresolved_dimensions': [],
                }
            }
        }
        candidate = {
            **measurement(0.14, 'p1-t62'),
            'category': 'linear',
            'feature': 'Cutout',
            'id': 'p1-t62',
            'source': {'type': 'PDF', 'extraction': 'native_text'},
            'verified': True,
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'source': {'format': 'PDF'},
            'measurements': [candidate],
            'unresolved_dimensions': [],
            'thread_callouts': [],
            'review_decisions': {'p1-t62': {'source_verified': False}},
        }
        report = compare_detail_to_part(
            panel, part, 'DETAIL E', comparison_mode='displayed_values'
        )
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['display_key'],
            ['diameter', 0.14, 'inch'],
        )

    def test_pdf_unknown_units_and_balloon_counts_are_not_possible_matches(
        self,
    ):
        panel = {
            'details': {'DETAIL A': {'measurements': [measurement(1, 'A1')]}}
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'source': {'format': 'PDF'},
            'measurements': [],
            'unresolved_dimensions': [
                dict(measurement(1, 'P1'), unit=None),
                dict(measurement(1, 'P2'), bare_integer=True),
            ],
        }
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['pending_review']['measurements'], [])
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['count'], 1
        )

    def test_unit_aliases_do_not_change_length(self):
        from comparison.detail_part import measurement_key

        self.assertEqual(
            measurement_key(dict(measurement(1, 'P'), unit=' Inches ')),
            measurement_key(dict(measurement(25.4, 'P'), unit='millimetres')),
        )

    def test_pdf_precision_difference_is_not_silently_rounded(self):
        panel = {
            'details': {'DETAIL A': {'measurements': [measurement(0.22, 'A1')]}}
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'source': {'format': 'PDF'},
            'coverage_confirmed': True,
            'measurements': [measurement(0.235, 'P1')],
        }
        # Outside the +/-0.01 in fit band; within it (0.221) would fit.
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'FAIL')
        self.assertEqual(
            report['missing_from_part']['measurements'][0]['display_key'][1],
            0.22,
        )

    def test_unrelated_pdf_candidates_do_not_pollute_detail_review(self):
        panel = {
            'details': {
                'DETAIL A': {
                    'measurements': [
                        measurement(5.47, 'A1'),
                        measurement(7.36, 'A2'),
                    ]
                }
            }
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'source': {'format': 'PDF'},
            'coverage_confirmed': False,
            'measurements': [measurement(5.47, 'P1'), measurement(7.36, 'P2')],
            'unresolved_dimensions': [
                dict(measurement(n, f'U{i}'), id=f'p1-t{i}', verified=False)
                for i, n in enumerate((19, 547, 7))
            ],
        }
        report = compare_detail_to_part(panel, part, 'DETAIL A')
        self.assertEqual(report['status'], 'REVIEW')
        self.assertTrue(report['measurements_match'])
        self.assertEqual(report['part_quality']['relevant_unresolved'], [])
        self.assertEqual(report['pending_review']['measurements'], [])
        self.assertEqual(
            report['review_reasons'],
            ['PDF part page coverage and applicability require review'],
        )


class UnresolvedToleranceTests(unittest.TestCase):
    def test_unreadable_tolerance_symbol_never_counts_as_a_fit(self):
        from comparison.detail_part import part_fits_panel

        part = {'category': 'diameter', 'value': 22.3, 'unit': 'mm',
                'tolerance': {'unresolved': '�0.1'}}
        panel = {'category': 'diameter', 'value': 22.5, 'unit': 'mm'}
        self.assertFalse(part_fits_panel(part, panel))


if __name__ == '__main__':
    unittest.main()


def test_unchecked_hole_callout_blocks_displayed_value_pass():
    cutout = dict(category='diameter', value=0.88, unit='inch', verified=True,
                  display_value='%%c0.88', source={'type': 'DXF', 'handle': 'A'})
    holes = dict(category='diameter', value=0.19, unit='inch', quantity=4,
                 display_value='4X %%c0.19 THRU', typical=False,
                 status='RESOLVED', source={'type': 'DXF', 'handle': 'B'})
    panel = {'details': {'D': {'measurements': [cutout], 'hole_callouts': [holes]}}}
    part = {
        'purpose': 'part_measurements', 'part_number': 'P',
        'source': {'format': 'PDF'}, 'coverage_confirmed': True,
        'measurements': [dict(category='diameter', value=22.3, unit='mm',
                              verified=False, display_value='22.3',
                              source={'extraction': 'native_text', 'page': 1})],
    }
    result = compare_all_details(
        panel, part, comparison_mode='displayed_values',
        comparison_scope='cutout_diameter',
    )
    assert result['status'] != 'PASS'
    assert not result['results']['D']['requirements_satisfied']


def _displayed_part(measurements=(), threads=()):
    return {
        'purpose': 'part_measurements', 'part_number': 'P',
        'source': {'format': 'DXF'}, 'measurements': list(measurements),
        'thread_callouts': list(threads),
    }


def test_callouts_beside_a_cutout_still_block_pass():
    def cut(value, handle):
        return dict(measurement(value, handle), feature='cutout',
                    display_value=f'{value} CUTOUT')
    detail = {
        'measurements': [cut(3.0, 'A'), cut(2.0, 'B')],
        'thread_callouts': [{'thread': '10-32 UNC-2B', 'quantity': 4,
                             'status': 'RESOLVED', 'source': {'handle': 'T'}}],
        'hole_callouts': [dict(category='mounting_hole_diameter', value=0.2,
                               unit='inch', quantity=4, status='RESOLVED',
                               display_value='4X .200', source={'handle': 'H'})],
    }
    part = _displayed_part([measurement(3.0, 'p1'), measurement(2.0, 'p2')])
    result = compare_detail_to_part(
        {'details': {'D': detail}}, part, 'D',
        comparison_mode='displayed_values',
    )
    assert result['status'] != 'PASS'
    assert not result['requirements_satisfied']


def test_thread_callout_with_unreadable_count_blocks_displayed_pass():
    thread = {'thread': '#6-32', 'quantity': 1, 'quantity_unresolved': True,
              'status': 'REVIEW', 'source': {'handle': 'T1'}}
    part = _displayed_part(threads=[{'thread': '#6-32', 'quantity': 1,
                                     'status': 'RESOLVED'}])
    result = compare_detail_to_part(
        {'details': {'D': {'measurements': [], 'thread_callouts': [thread]}}},
        part, 'D', comparison_mode='displayed_values',
    )
    assert result['status'] == 'REVIEW'
    assert not result['requirements_satisfied']


def test_string_tolerance_is_read_not_replaced_by_the_default_band():
    from comparison.detail_part import part_range_mm

    def item(plus, minus):
        return {'value': 1.0, 'unit': 'inch',
                'tolerance': {'plus': plus, 'minus': minus}}

    low, high = part_range_mm(item('0.001', '1/1000'))
    assert round(high - 25.4, 4) == round(0.0254, 4)
    assert round(25.4 - low, 4) == round(0.0254, 4)
    assert part_range_mm(item(0.001, 0.001)) == part_range_mm(item('0.001', '0.001'))
    # An unreadable printed tolerance is unknown, not the default band.
    assert part_range_mm(item('abc', '0.001')) is None
    assert part_range_mm(item('1/0', '0.001')) is None
