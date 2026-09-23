"""Verify display formatting without opening a desktop window."""
import unittest
import tempfile
import queue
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
    def test_failed_assignment_restore_does_not_auto_reclassify_detail(self):
        app = object.__new__(PanelPartApp)
        app.worker_messages = queue.Queue()
        app.worker_messages.put(('done', {'details': {}}, {}, [
            {'path': 'part.json', 'part': {}, 'error': None}]))
        app.component_assignments = {'DETAIL D': {'measurements:D1': 'part.json'}}
        app.component_reports = {}
        app.panel_path = Path('panel.dxf')
        app.progress = Mock()
        app.compare_button = Mock()
        app.assign_button = Mock()
        app.status_label = Mock()
        app._populate_results = Mock()
        with patch('desktop_app.restore_assignments', side_effect=ValueError('stale')):
            with patch('desktop_app.suggest_assignments') as suggest:
                app._poll_worker()
        suggest.assert_not_called()
        self.assertIn('previous assignments no longer match',
                      app.status_label.configure.call_args.kwargs['text'])

    def test_manual_correction_preserves_other_detail_assignments(self):
        from comparison.detail_part import compare_all_details
        switch_hole = {'category': 'diameter', 'value': .88, 'unit': 'inch',
                       'verified': True, 'source': {'handle': 'D1'}}
        required = {'category': 'diameter', 'value': .125, 'unit': 'inch',
                    'verified': True, 'source': {'handle': 'G1'}}
        candidate = {'category': 'diameter', 'value': .12, 'unit': 'inch',
                     'feature': 'nameplate hole', 'verified': False,
                     'source': {'handle': 'P1'}}
        panel = {'details': {'DETAIL D': {'measurements': [switch_hole]},
                             'DETAIL G': {'measurements': [required]}}}
        switch = {'purpose': 'part_measurements', 'part_number': 'SWITCH',
                  'measurements': [dict(switch_hole, source={'handle': 'S1'})]}
        part = {'purpose': 'part_measurements', 'part_number': 'NAMEPLATE',
                'measurements': [], 'unresolved_dimensions': [candidate]}
        app = object.__new__(PanelPartApp)
        app.panel_data = panel
        app.results = [
            {'path': path, 'part': source, 'error': None,
             'comparison': compare_all_details(panel, source, comparison_mode='displayed_values')}
            for path, source in [('switch.json', switch), ('nameplate.json', part)]]
        app.comparison_mode = 'displayed_values'
        app.comparison_scope = 'all'
        app.component_assignments = {'DETAIL D': {'measurements:D1': 'switch.json'},
                                     'DETAIL G': {'measurements:G1': None}}
        app.component_reports = {}
        app.manual_corrections = []
        app._manual_snapshots = {'panel': {}, 'parts': {}}
        app._apply_manual_correction(
            'nameplate.json', 'DETAIL G', 'Part', 'unresolved_dimensions', 0,
            {'value': .125, 'unit': 'inch', 'category': 'diameter',
             'quantity': 1, 'feature': 'nameplate hole'},
            'Checked source', True)
        self.assertEqual(app.component_assignments['DETAIL D'],
                         {'measurements:D1': 'switch.json'})
        self.assertEqual(app.component_reports['DETAIL D']['status'], 'PASS')
        self.assertEqual(app.component_assignments.get('DETAIL G', {}).get('measurements:G1'), None)

    def test_layout_table_preserves_units_quantities_and_source_identity(self):
        table = Table()
        PanelPartApp._fill_layout_table(table, {'requirements': [
            {'category': 'linear', 'section': 'measurements', 'value': 3.5,
             'unit': 'inch', 'quantity': 2, 'requirement_id': 'measurements:S1'}]})
        self.assertEqual(table.rows, [('linear [measurements:S1]', 3.5, 'inch', 2)])

    def test_detail_status_counts_matches_across_all_part_files(self):
        from comparison.detail_part import compare_all_details
        def measurement(value):
            return {'category': 'linear', 'value': value, 'unit': 'inch', 'verified': True}
        panel = {'details': {'A': {'measurements': [measurement(1), measurement(2)]},
                             'B': {'measurements': [measurement(3)]}}}
        app = object.__new__(PanelPartApp)
        app.component_reports = {}
        def result(name, values):
            part = {'purpose': 'part_measurements', 'part_number': name,
                    'measurements': [measurement(value) for value in values]}
            return {'path': name, 'part': part, 'error': None,
                    'comparison': compare_all_details(panel, part, comparison_mode='displayed_values')}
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
        headings = {call.kwargs['text']: call.kwargs['values'][0]
                    for call in app.result_tree.insert.call_args_list if call.args[0] == ''}
        self.assertEqual(headings['A'], 'REVIEW')
        app.results.append(result('four', [1, 2]))
        self.assertEqual(app._detail_statuses()['A'], 'PASS')

    def test_assignment_updates_detail_heading_to_pass_with_review_notes(self):
        from comparison.detail_part import compare_all_details
        item = {'category': 'linear', 'value': 1, 'unit': 'inch',
                'verified': True, 'source': {'handle': 'A1'}}
        app = object.__new__(PanelPartApp)
        spacing = dict(item, value=2, source={'handle': 'S1'})
        app.panel_data = {'details': {'A': {'measurements': [item, spacing]}}}
        app.comparison_mode = 'displayed_values'
        app.component_assignments = {}
        app.component_reports = {}
        part = {'purpose': 'part_measurements', 'part_number': 'P', 'measurements': [item]}
        app.results = [{'error': None, 'path': 'part', 'part': part,
                        'comparison': compare_all_details(app.panel_data, part,
                                                         comparison_mode='displayed_values')}]
        app._apply_component_assignments({'A': {'measurements:A1': 'part', 'measurements:S1': 'assembly'}})
        app.result_tree = Mock()
        app.result_tree.get_children.return_value = ()
        app.result_lookup = {}
        app.status_label = Mock()
        app.save_button = Mock()
        app._populate_results()
        heading = app.result_tree.insert.call_args_list[0]
        self.assertEqual(heading.kwargs['text'], 'A')
        self.assertEqual(heading.kwargs['values'], ('PASS', 'REVIEW'))
        self.assertEqual(app.component_reports['A']['panel_layout']['status'], 'REVIEW')
        # Removing the matching evidence must update both the part result and
        # the detail heading, even while the assembly review note remains.
        part['measurements'] = []
        app._apply_component_assignments({'A': {'measurements:A1': None, 'measurements:S1': 'assembly'}})
        app.result_tree.insert.reset_mock()
        app._populate_results()
        self.assertEqual(app.results[0]['comparison']['status'], 'MISSING')
        self.assertEqual(app.component_reports['A']['status'], 'MISSING')
        self.assertEqual(app.result_tree.insert.call_args_list[0].kwargs['values'], ('MISSING', 'REVIEW'))

    def test_results_group_parts_under_detail_labels_and_preserve_filters(self):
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
            return {'error': None, 'path': name, 'part': {'part_number': name},
                    'comparison': {'results': {label: {'status': status}
                                              for label, status in statuses.items()}}}
        app = object.__new__(PanelPartApp)
        app.result_tree = Tree()
        app.result_lookup = {}
        app.component_reports = {}
        app.status_label = Mock()
        app.save_button = Mock()
        app.results = [result('P1', {'DETAIL A': 'PASS', 'DETAIL B': 'FAIL'}),
                       result('P2', {'DETAIL A': 'FAIL', 'DETAIL B': 'REVIEW'}),
                       result('P3', {'DETAIL A': 'FAIL', 'DETAIL B': 'FAIL'})]
        app._populate_results()
        rows = app.result_tree.rows
        roots = {row['text']: key for key, row in rows.items() if row['parent'] == ''}
        self.assertEqual(set(roots), {'DETAIL A', 'DETAIL B'})
        self.assertEqual([row['text'] for row in rows.values() if row['parent'] == roots['DETAIL A']], ['P1'])
        self.assertEqual([row['text'] for row in rows.values() if row['parent'] == roots['DETAIL B']], ['P2', 'P3'])
        for label, root in roots.items():
            for key, row in rows.items():
                if row['parent'] == root:
                    record, selected_label = app.result_lookup[key]
                    self.assertEqual(selected_label, label)
                    self.assertEqual(record['part']['part_number'], row['text'])
        app._populate_results()
        self.assertEqual(len(app.result_tree.rows), 5)

    def test_assignment_apply_preserves_untouched_pass_and_repeated_apply(self):
        app = object.__new__(PanelPartApp)
        app.panel_data = {}
        app.comparison_mode = 'displayed_values'
        app.component_assignments = {}
        app.component_reports = {}
        passed = {'status': 'PASS'}
        comparison = {'results': {'A': passed, 'B': {'status': 'FAIL'}},
                      'matching_details': ['A'], 'status': 'PASS'}
        app.results = [{'error': None, 'path': 'part', 'part': {}, 'comparison': comparison}]
        mapping = {'A': {'measurements:1': None}, 'B': {'measurements:2': 'part'}}
        report = {'parts': {'part': {'status': 'FAIL'}}}
        def compare_by_detail(_panel, detail_name, *_args, **_kwargs):
            return {'parts': {'part': {'status': 'PASS' if detail_name == 'A' else 'FAIL'}}}
        with patch('desktop_app.compare_assigned_detail', side_effect=compare_by_detail) as compare:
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

    def test_completed_details_hidden_from_other_parts(self):
        comparison = {'results': {'A': {'status': 'FAIL'}, 'B': {'status': 'REVIEW'}}}
        self.assertEqual(PanelPartApp._visible_detail_names(comparison, {'A'}), ['B'])
        self.assertEqual(PanelPartApp._visible_detail_names(comparison, {'A', 'B'}), [])

    def test_passing_results_remain_visible_in_multiple_parts(self):
        comparison = {'results': {'A': {'status': 'PASS'}, 'B': {'status': 'REVIEW'}}}
        self.assertEqual(PanelPartApp._visible_detail_names(comparison, {'A'}), ['A'])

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
        PanelPartApp._fill_table(table, {'measurements': [
            {'key': ['linear', 25.4, 'mm'], 'display_key': ['linear', 1.0, 'inch'], 'count': 2}]})
        self.assertEqual(table.rows, [('linear', 1.0, 'inch', 2)])

    def test_older_reports_still_render(self):
        table = Table()
        PanelPartApp._fill_table(table, {'measurements': [
            {'key': ['linear', 25.4, 'mm'], 'count': 1}]})
        self.assertEqual(table.rows, [('linear', 25.4, 'mm', 1)])

    def test_review_table_shows_document_reason_without_unrelated_candidates(self):
        table = Table()
        quality = {'unresolved': [], 'document': [
            {'category': 'PDF coverage', 'display_value': 'Selected pages',
             'reason': 'Confirm the reviewed PDF covers this part and its dimensions'}]}
        PanelPartApp._fill_review_table(table, quality)
        self.assertEqual(len(table.rows), 1)
        self.assertEqual(table.rows[0][0], 'PDF coverage')

    def test_report_link_comes_from_matched_extraction(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'index.html').write_text('<html></html>', encoding='utf-8')
            part = {'review_import': {'extraction_file': str(root / 'extraction.json')}}
            self.assertEqual(PanelPartApp._review_report_path(part), root / 'index.html')
            self.assertIsNone(PanelPartApp._review_report_path({}))
