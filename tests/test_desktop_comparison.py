"""Verify display formatting without opening a desktop window."""

import unittest
import tempfile
import queue
import threading
from pathlib import Path
from unittest.mock import patch, Mock

from desktop_app import PanelPartApp


class Table:

    def __init__(self):
        self.rows = []

    def get_children(self):
        return []

    def insert(self, parent, position, values):
        self.rows.append(values)


class DesktopComparisonTests(unittest.TestCase):

    def test_abort_pdf_extraction_signals_cancel_and_disables_abort_control(
        self,
    ):
        app = object.__new__(PanelPartApp)
        app.pdf_cancel_event = threading.Event()
        app.abort_pdf_button = Mock()
        app.status_label = Mock()

        app.abort_pdf_extraction()

        self.assertTrue(app.pdf_cancel_event.is_set())
        app.abort_pdf_button.configure.assert_called_once_with(state='disabled')
        self.assertIn(
            'Stopping extraction',
            app.status_label.configure.call_args.kwargs['text'],
        )

    def test_failed_assignment_restore_does_not_auto_reclassify_detail(self):
        app = object.__new__(PanelPartApp)
        app.worker_messages = queue.Queue()
        app.worker_messages.put(
            (
                'done',
                {'details': {}},
                {},
                [{'path': 'part.json', 'part': {}, 'error': None}],
            )
        )
        app.component_assignments = {
            'DETAIL D': {'measurements:D1': 'part.json'}
        }
        app.component_reports = {}
        app.panel_path = Path('panel.dxf')
        app.progress = Mock()
        app.compare_button = Mock()
        app.assign_button = Mock()
        app.status_label = Mock()
        app._populate_results = Mock()
        with patch(
            'desktop_app.restore_assignments', side_effect=ValueError('stale')
        ):
            with patch('desktop_app.suggest_assignments') as suggest:
                app._poll_worker()
        suggest.assert_not_called()
        self.assertIn(
            'previous assignments no longer match',
            app.status_label.configure.call_args.kwargs['text'],
        )

    def test_manual_correction_preserves_other_detail_assignments(self):
        from comparison.detail_part import compare_all_details

        switch_hole = {
            'category': 'diameter',
            'value': 0.88,
            'unit': 'inch',
            'verified': True,
            'source': {'handle': 'D1'},
        }
        required = {
            'category': 'diameter',
            'value': 0.125,
            'unit': 'inch',
            'verified': True,
            'source': {'handle': 'G1'},
        }
        candidate = {
            'category': 'diameter',
            'value': 0.12,
            'unit': 'inch',
            'feature': 'nameplate hole',
            'verified': False,
            'source': {'handle': 'P1'},
        }
        panel = {
            'details': {
                'DETAIL D': {'measurements': [switch_hole]},
                'DETAIL G': {'measurements': [required]},
            }
        }
        switch = {
            'purpose': 'part_measurements',
            'part_number': 'SWITCH',
            'measurements': [dict(switch_hole, source={'handle': 'S1'})],
        }
        part = {
            'purpose': 'part_measurements',
            'part_number': 'NAMEPLATE',
            'measurements': [],
            'unresolved_dimensions': [candidate],
        }
        app = object.__new__(PanelPartApp)
        app.panel_data = panel
        app.results = [
            {
                'path': path,
                'part': source,
                'error': None,
                'comparison': compare_all_details(
                    panel, source, comparison_mode='displayed_values'
                ),
            }
            for path, source in [
                ('switch.json', switch),
                ('nameplate.json', part),
            ]
        ]
        app.comparison_mode = 'displayed_values'
        app.comparison_scope = 'all'
        app.component_assignments = {
            'DETAIL D': {'measurements:D1': 'switch.json'},
            'DETAIL G': {'measurements:G1': None},
        }
        app.component_reports = {}
        app.manual_corrections = []
        app._manual_snapshots = {'panel': {}, 'parts': {}}
        app._apply_manual_correction(
            'nameplate.json',
            'DETAIL G',
            'Part',
            'unresolved_dimensions',
            0,
            {
                'value': 0.125,
                'unit': 'inch',
                'category': 'diameter',
                'quantity': 1,
                'feature': 'nameplate hole',
            },
            'Checked source',
            True,
        )
        self.assertEqual(
            app.component_assignments['DETAIL D'],
            {'measurements:D1': 'switch.json'},
        )
        self.assertEqual(app.component_reports['DETAIL D']['status'], 'PASS')
        self.assertEqual(
            app.component_assignments.get('DETAIL G', {}).get(
                'measurements:G1'
            ),
            None,
        )

    def test_layout_table_preserves_units_quantities_and_source_identity(self):
        table = Table()
        PanelPartApp._fill_layout_table(
            table,
            {
                'requirements': [
                    {
                        'category': 'linear',
                        'section': 'measurements',
                        'value': 3.5,
                        'unit': 'inch',
                        'quantity': 2,
                        'requirement_id': 'measurements:S1',
                    }
                ]
            },
        )
        self.assertEqual(
            table.rows, [('linear [measurements:S1]', 3.5, 'inch', 2)]
        )

    def test_selecting_matched_row_highlights_panel_and_part_dxf_sources(self):
        panel_measurement = {
            'category': 'diameter',
            'value': 0.5,
            'unit': 'inch',
            'source': {'handle': 'D1'},
        }
        part_measurement = {
            'category': 'diameter',
            'value': 0.5,
            'unit': 'inch',
            'source': {'handle': 'P1'},
        }
        part_path = Path('part.dxf')
        result = {
            'path': str(part_path),
            'error': None,
            'part': {
                'source': {'cad_file': str(part_path)},
                'measurements': [part_measurement],
            },
        }
        table = Mock()
        table.selection.return_value = ('match-row',)
        app = object.__new__(PanelPartApp)
        app.tables = {'matched': table}
        app._table_rows = {
            'matched': {
                'match-row': {
                    'kind': 'measurements',
                    'item': {
                        'key': ['diameter', 12.7, 'mm'],
                        'part_file': str(part_path),
                    },
                }
            }
        }
        app._preview_context = {'result': result, 'detail_name': 'D'}
        app._base_panel_preview = b'panel-base'
        app._base_part_preview = b'part-base'
        app.panel_path = Path('panel.dxf')
        app.panel_data = {
            'details': {
                'D': {
                    'measurements': [panel_measurement],
                    'region': {'x0': 0, 'y0': 0, 'x1': 10, 'y1': 10},
                    'screenshot_entity_handles': ['D1'],
                    'screenshot_text_handles': [],
                }
            }
        }
        app.results = [result]
        app.panel_image_label = Mock()
        app.part_image_label = Mock()
        app.panel_preview_title = Mock()
        app.part_preview_title = Mock()
        app.status_label = Mock()
        app._show_png = Mock()

        with patch(
            'desktop_app.render_drawing_png', return_value=b'highlighted'
        ) as render:
            app.highlight_selected_source(
                type('Event', (), {'widget': table})()
            )

        self.assertEqual(render.call_count, 2)
        self.assertEqual(render.call_args_list[0].args[0], app.panel_path)
        self.assertEqual(
            render.call_args_list[0].kwargs['highlight_handles'], ['D1']
        )
        self.assertEqual(render.call_args_list[1].args[0], part_path)
        self.assertEqual(
            render.call_args_list[1].kwargs['highlight_handles'], ['P1']
        )

    def test_panel_source_render_error_is_reported_without_crashing_ui(self):
        panel_measurement = {
            'category': 'linear',
            'value': 1,
            'unit': 'inch',
            'source': {'handle': 'D1'},
        }
        part_path = Path('part.json')
        result = {
            'path': str(part_path),
            'error': None,
            'part': {'measurements': []},
        }
        table = Mock()
        table.selection.return_value = ('row',)
        app = object.__new__(PanelPartApp)
        app.tables = {'matched': table}
        app._table_rows = {
            'matched': {
                'row': {
                    'kind': 'measurements',
                    'item': {'key': ('linear', 25.4, 'mm')},
                }
            }
        }
        app._preview_context = {'result': result, 'detail_name': 'A'}
        app.results = [result]
        app.panel_data = {
            'details': {
                'A': {
                    'measurements': [panel_measurement],
                    'region': {'x0': 0, 'y0': 0, 'x1': 10, 'y1': 10},
                }
            }
        }
        app.panel_path = Path('missing-panel.dxf')
        app._base_panel_preview = b'panel'
        app._base_part_preview = b'part'
        app.panel_image_label = Mock()
        app.part_image_label = Mock()
        app.panel_preview_title = Mock()
        app.part_preview_title = Mock()
        app.status_label = Mock()
        app._show_png = Mock()

        with patch(
            'desktop_app.render_drawing_png',
            side_effect=OSError('missing drawing'),
        ):
            app.highlight_selected_source(
                type('Event', (), {'widget': table})()
            )

        self.assertIn(
            'Could not highlight source: missing drawing',
            app.status_label.configure.call_args.kwargs['text'],
        )

    def test_pdf_match_highlight_uses_saved_page_and_evidence_bbox(self):
        part_path = Path('reviewed.json')
        pdf_path = Path('source.pdf')
        measurement = {
            'category': 'diameter',
            'value': 0.5,
            'unit': 'inch',
            'source': {
                'type': 'PDF',
                'pdf_file': str(pdf_path),
                'page': 3,
                'bbox': [10, 20, 60, 35],
            },
        }
        result = {
            'path': str(part_path),
            'error': None,
            'part': {
                'source': {'pdf_file': str(pdf_path)},
                'measurements': [measurement],
            },
        }
        app = object.__new__(PanelPartApp)
        app.results = [result]
        row_data = {
            'kind': 'measurements',
            'item': {
                'key': ['diameter', 12.7, 'mm'],
                'part_file': str(part_path),
            },
        }

        with patch(
            'desktop_app.render_drawing_png', return_value=b'highlighted'
        ) as render:
            image = app._part_source_image(row_data, result)

        self.assertEqual(
            image, (b'highlighted', 'Part drawing — page 3 highlighted')
        )
        self.assertEqual(render.call_args.args[0], pdf_path)
        self.assertEqual(
            render.call_args.kwargs,
            {'page_number': 3, 'highlight_bbox': [10, 20, 60, 35]},
        )

    def test_detail_status_counts_matches_across_all_part_files(self):
        from comparison.detail_part import compare_all_details

        def measurement(value):
            return {
                'category': 'linear',
                'value': value,
                'unit': 'inch',
                'verified': True,
            }

        panel = {
            'details': {
                'A': {'measurements': [measurement(1), measurement(2)]},
                'B': {'measurements': [measurement(3)]},
            }
        }
        app = object.__new__(PanelPartApp)
        app.component_reports = {}

        def result(name, values):
            part = {
                'purpose': 'part_measurements',
                'part_number': name,
                'measurements': [measurement(value) for value in values],
            }
            return {
                'path': name,
                'part': part,
                'error': None,
                'comparison': compare_all_details(
                    panel, part, comparison_mode='displayed_values'
                ),
            }

        app.results = [result('one', [4]), result('two', [5])]
        self.assertEqual(app._detail_statuses()['A'], 'MISSING')
        app.results.append(result('three', [1, 3]))
        self.assertEqual(app._detail_statuses()['A'], 'REVIEW')
        # Part three passes B, so its partial match for A is hidden by the
        # existing part filter. It must still contribute to A's heading.
        app.result_tree = Mock()
        app.result_tree.get_children.return_value = ()
        app.result_lookup = {}
        app.status_label = Mock()
        app.save_button = Mock()
        app._populate_results()
        headings = {
            call.kwargs['text']: call.kwargs['values'][0]
            for call in app.result_tree.insert.call_args_list
            if call.args[0] == ''
        }
        self.assertEqual(headings['A'], 'REVIEW')
        app.results.append(result('four', [1, 2]))
        self.assertEqual(app._detail_statuses()['A'], 'PASS')

    def test_assignment_updates_detail_heading_to_pass_with_review_notes(self):
        from comparison.detail_part import compare_all_details

        item = {
            'category': 'linear',
            'value': 1,
            'unit': 'inch',
            'verified': True,
            'source': {'handle': 'A1'},
        }
        app = object.__new__(PanelPartApp)
        spacing = dict(item, value=2, source={'handle': 'S1'})
        app.panel_data = {'details': {'A': {'measurements': [item, spacing]}}}
        app.comparison_mode = 'displayed_values'
        app.component_assignments = {}
        app.component_reports = {}
        part = {
            'purpose': 'part_measurements',
            'part_number': 'P',
            'measurements': [item],
        }
        app.results = [
            {
                'error': None,
                'path': 'part',
                'part': part,
                'comparison': compare_all_details(
                    app.panel_data, part, comparison_mode='displayed_values'
                ),
            }
        ]
        app._apply_component_assignments(
            {'A': {'measurements:A1': 'part', 'measurements:S1': 'assembly'}}
        )
        app.result_tree = Mock()
        app.result_tree.get_children.return_value = ()
        app.result_lookup = {}
        app.status_label = Mock()
        app.save_button = Mock()
        app._populate_results()
        heading = app.result_tree.insert.call_args_list[0]
        self.assertEqual(heading.kwargs['text'], 'A')
        self.assertEqual(heading.kwargs['values'], ('PASS', 'REVIEW'))
        self.assertEqual(
            app.component_reports['A']['panel_layout']['status'], 'REVIEW'
        )
        # Removing the part assignment hides the heading but retains its review.
        part['measurements'] = []
        app._apply_component_assignments(
            {'A': {'measurements:A1': None, 'measurements:S1': 'assembly'}}
        )
        app.result_tree.insert.reset_mock()
        app._populate_results()
        self.assertEqual(app.results[0]['comparison']['status'], 'MISSING')
        self.assertEqual(app.component_reports['A']['status'], 'MISSING')
        app.result_tree.insert.assert_not_called()
        self.assertIn('A', app.panel_data['details'])

    def test_results_group_only_related_parts_under_detail_labels(self):
        class Tree:

            def __init__(self):
                self.rows = {}

            def selection(self):
                return ()

            def selection_remove(self, _items):
                pass

            def get_children(self):
                return tuple(self.rows)

            def delete(self, item):
                self.rows.pop(item)

            def insert(self, parent, position, **kwargs):
                item = str(len(self.rows))
                self.rows[item] = dict(parent=parent, **kwargs)
                return item

        def result(name, statuses):
            return {
                'error': None,
                'path': name,
                'part': {'part_number': name},
                'comparison': {
                    'results': {
                        label: {'status': status}
                        for label, status in statuses.items()
                    }
                },
            }

        app = object.__new__(PanelPartApp)
        app.result_tree = Tree()
        app.result_lookup = {}
        app.component_reports = {}
        app.status_label = Mock()
        app.save_button = Mock()
        app.results = [
            result('P1', {'DETAIL A': 'PASS', 'DETAIL B': 'FAIL'}),
            result('P2', {'DETAIL A': 'FAIL', 'DETAIL B': 'REVIEW'}),
            result('P3', {'DETAIL A': 'FAIL', 'DETAIL B': 'FAIL'}),
        ]
        app.results[1]['comparison']['results']['DETAIL B']['pending_review'] = {
            'measurements': [{'key': ['diameter', 1, 'mm'], 'count': 1}]
        }
        app._populate_results()
        rows = app.result_tree.rows
        roots = {
            row['text']: key for key, row in rows.items() if row['parent'] == ''
        }
        self.assertEqual(set(roots), {'DETAIL A', 'DETAIL B'})
        self.assertEqual(
            [
                row['text']
                for row in rows.values()
                if row['parent'] == roots['DETAIL A']
            ],
            ['P1'],
        )
        self.assertEqual(
            [
                row['text']
                for row in rows.values()
                if row['parent'] == roots['DETAIL B']
            ],
            ['P2'],
        )
        for label, root in roots.items():
            for key, row in rows.items():
                if row['parent'] == root:
                    record, selected_label = app.result_lookup[key]
                    self.assertEqual(selected_label, label)
                    self.assertEqual(record['part']['part_number'], row['text'])
        app._populate_results()
        self.assertEqual(len(app.result_tree.rows), 4)

    def test_assignment_apply_preserves_untouched_pass_and_repeated_apply(self):
        app = object.__new__(PanelPartApp)
        app.panel_data = {}
        app.comparison_mode = 'displayed_values'
        app.component_assignments = {}
        app.component_reports = {}
        passed = {'status': 'PASS'}
        comparison = {
            'results': {'A': passed, 'B': {'status': 'FAIL'}},
            'matching_details': ['A'],
            'status': 'PASS',
        }
        app.results = [
            {
                'error': None,
                'path': 'part',
                'part': {},
                'comparison': comparison,
            }
        ]
        mapping = {
            'A': {'measurements:1': None},
            'B': {'measurements:2': 'part'},
        }
        report = {'parts': {'part': {'status': 'FAIL'}}}

        def compare_by_detail(_panel, detail_name, *_args, **_kwargs):
            return {
                'parts': {
                    'part': {'status': 'PASS' if detail_name == 'A' else 'FAIL'}
                }
            }

        with patch(
            'desktop_app.compare_assigned_detail', side_effect=compare_by_detail
        ) as compare:
            app._apply_component_assignments(mapping)
            self.assertEqual(compare.call_count, 1)
            self.assertEqual(compare.call_args.args[1], 'B')
            self.assertEqual(comparison['results']['A']['status'], 'PASS')
            self.assertEqual(comparison['matching_details'], ['A'])
            self.assertEqual(comparison['status'], 'PASS')
            app._apply_component_assignments(mapping)
            self.assertEqual(compare.call_count, 1)
            app._apply_component_assignments(mapping, force=True)
            self.assertEqual(compare.call_count, 3)
            app._apply_component_assignments({'B': {'measurements:2': None}})
            self.assertEqual(compare.call_count, 4)
            self.assertEqual(comparison['results']['A']['status'], 'PASS')

    def test_review_status_alone_does_not_associate_a_part(self):
        from comparison.detail_matches import related_to_detail

        result = {
            'path': 'part.pdf',
            'comparison': {'results': {'A': {'status': 'REVIEW'}}},
        }
        self.assertFalse(related_to_detail(result, 'A'))
        self.assertTrue(
            related_to_detail(result, 'A', {'measurements:1': 'part.pdf'})
        )

    def test_partial_match_remains_related_when_part_passes_another_detail(
        self,
    ):
        from comparison.detail_matches import related_to_detail

        result = {
            'path': 'part.pdf',
            'comparison': {
                'results': {
                    'A': {'status': 'PASS'},
                    'B': {
                        'status': 'REVIEW',
                        'matched': {'measurements': [{'count': 1}]},
                    },
                }
            },
        }
        self.assertTrue(related_to_detail(result, 'A'))
        self.assertTrue(related_to_detail(result, 'B'))

    def test_stale_selection_during_tree_rebuild_is_ignored(self):
        class Tree:

            def selection(self):
                return ('I001',)

        app = object.__new__(PanelPartApp)
        app.result_tree = Tree()
        app.result_lookup = {}
        self.assertIsNone(app.show_selected())

    def test_table_uses_source_inches_not_canonical_mm(self):
        table = Table()
        PanelPartApp._fill_table(
            table,
            {
                'measurements': [
                    {
                        'key': ['linear', 25.4, 'mm'],
                        'display_key': ['linear', 1.0, 'inch'],
                        'count': 2,
                    }
                ]
            },
        )
        self.assertEqual(table.rows, [('linear', 1.0, 'inch', 2)])

    def test_older_reports_still_render(self):
        table = Table()
        PanelPartApp._fill_table(
            table,
            {'measurements': [{'key': ['linear', 25.4, 'mm'], 'count': 1}]},
        )
        self.assertEqual(table.rows, [('linear', 25.4, 'mm', 1)])

    def test_review_table_shows_document_reason_without_unrelated_candidates(
        self,
    ):
        table = Table()
        quality = {
            'unresolved': [],
            'document': [
                {
                    'category': 'PDF coverage',
                    'display_value': 'Selected pages',
                    'reason': 'Confirm the reviewed PDF covers this part and its dimensions',
                }
            ],
        }
        PanelPartApp._fill_review_table(table, quality)
        self.assertEqual(len(table.rows), 1)
        self.assertEqual(table.rows[0][0], 'PDF coverage')

    def test_pending_row_is_one_line_and_carries_its_pdf_reasons_once(self):
        table = Table()
        reading = {'value': 5.47, 'unit': 'inch',
                   'reason': 'OCR transcription needs review'}
        pending = {'measurements': [{
            'key': ['linear', 5.47, 'inch'], 'display_value': '5.47\nCUTOUT',
            'count': 1, 'candidates': [reading, dict(reading)],
        }]}
        PanelPartApp._fill_review_table(table, {'unresolved': []}, pending)
        self.assertEqual(table.rows, [(
            'linear', '5.47 CUTOUT', 'inch', 1,
            'Possible PDF match; approval needed; OCR transcription needs review',
        )])

    def test_report_link_comes_from_matched_extraction(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'index.html').write_text('<html></html>', encoding='utf-8')
            part = {
                'review_import': {
                    'extraction_file': str(root / 'extraction.json')
                }
            }
            self.assertEqual(
                PanelPartApp._review_report_path(part), root / 'index.html'
            )
            self.assertIsNone(PanelPartApp._review_report_path({}))
