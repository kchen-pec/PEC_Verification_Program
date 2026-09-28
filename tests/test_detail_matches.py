"""Combined evidence stays scoped to its detail and source drawing."""

from copy import deepcopy
import unittest
from unittest.mock import Mock

from comparison.detail_matches import combine_detail_matches, combine_detail_missing
from comparison.detail_part import compare_all_details
from desktop_app import PanelPartApp


def measurement(value):
    return {'category': 'linear', 'value': value, 'unit': 'inch', 'verified': True}


def result(path, values, *, threads=()):
    panel = {'details': {'A': {'measurements': [measurement(1), measurement(1), measurement(2)],
                               'thread_callouts': [{'thread': 'M6', 'quantity': 2}]},
                         'B': {'measurements': [measurement(9)]}}}
    part = {'purpose': 'part_measurements', 'part_number': 'SAME-NUMBER',
            'measurements': [measurement(value) for value in values], 'thread_callouts': list(threads)}
    return {'path': path, 'part': part, 'error': None,
            'comparison': compare_all_details(panel, part, comparison_mode='displayed_values')}


class DetailMatchesTests(unittest.TestCase):
    def test_detail_missing_values_are_unique_without_pooling_parts(self):
        def record(path, matched, missing):
            return {'path': path, 'part': {'part_number': path}, 'error': None,
                    'comparison': {'results': {'D': {
                        'matched': {'measurements': matched, 'threads': []},
                        'missing_from_part': {'measurements': missing, 'threads': []},
                        'pending_review': {'measurements': [], 'threads': []},
                    }}}}
        results = [
            record('part-a',
                   [{'key': ['diameter', 5.08, 'mm'], 'display_key': ['diameter', .2, 'inch'], 'count': 1},
                    {'key': ['diameter', 17.78, 'mm'], 'display_key': ['diameter', .7, 'inch'], 'count': 1}],
                   [{'key': ['diameter', 5.08, 'mm'], 'display_key': ['diameter', .2, 'inch'], 'count': 1},
                    {'key': ['diameter', 17.78, 'mm'], 'display_key': ['diameter', .7, 'inch'], 'count': 1}]),
            record('part-b',
                   [{'key': ['diameter', 5.08, 'mm'], 'display_key': ['diameter', .2, 'inch'], 'count': 2},
                    {'key': ['diameter', 17.78, 'mm'], 'display_key': ['diameter', .7, 'inch'], 'count': 1}],
                   [{'key': ['diameter', 17.78, 'mm'], 'display_key': ['diameter', .7, 'inch'], 'count': 1}]),
        ]
        missing = combine_detail_missing(results, 'D')
        self.assertEqual([(row['display_key'][1], row['count']) for row in missing['measurements']],
                         [(.7, 1)])
        self.assertEqual(missing['threads'], [])

    def test_selecting_detail_or_part_keeps_all_source_matches(self):
        first, second = result('first.pdf', [1]), result('second.pdf', [2])
        for record in (first, second):
            record['part_image'] = None
        app = object.__new__(PanelPartApp)
        app.results = [first, second]
        app.component_reports = {}
        app.detail_nodes = {'detail'}
        app.result_lookup = {'detail': (first, 'A'), 'part': (second, 'A')}
        app.result_tree = Mock()
        app.panel_images = {'A': b'preview'}
        for name in ('open_pdf_report_button', 'detail_title', 'comparison_note',
                     'panel_image_label', 'part_image_label', 'tabs', '_show_png',
                     '_fill_combined_matches', '_fill_table', '_fill_review_table'):
            setattr(app, name, Mock())
        app.tables = {name: Mock() for name in ('matched', 'pending review', 'missing', 'additional', 'review')}
        for selected, source in [('detail', first), ('part', second)]:
            app.result_tree.selection.return_value = (selected,)
            app.show_selected()
            combined = app._fill_combined_matches.call_args.args[1]
            self.assertEqual({row['part_file'] for row in combined['measurements']}, {'first.pdf', 'second.pdf'})
            if selected == 'detail':
                app._fill_table.assert_any_call(app.tables['missing'], combine_detail_missing(app.results, 'A'))
            else:
                app._fill_table.assert_any_call(app.tables['missing'], source['comparison']['results']['A']['missing_from_part'])
            self.assertIn(source['path'], app.comparison_note.configure.call_args.kwargs['text'])

    def test_combines_sources_without_summing_alternative_counts(self):
        results = [result('folder-one/part.pdf', [1, 1]), result('folder-two/part.pdf', [1, 2, 9]),
                   {'path': 'failed.pdf', 'error': 'unreadable'}]
        original = deepcopy(results)
        combined = combine_detail_matches(results, 'A')
        self.assertEqual([(r['display_key'][1], r['count'], r['part_file'])
                          for r in combined['measurements']],
                         [(1, 2, 'folder-one/part.pdf'), (1, 1, 'folder-two/part.pdf'),
                          (2, 1, 'folder-two/part.pdf')])
        self.assertEqual(results, original)
        self.assertEqual([r['display_key'][1] for r in combine_detail_matches(results, 'B')['measurements']], [9])
        self.assertEqual(combine_detail_matches(results, 'unknown'), {'measurements': [], 'threads': []})

    def test_repeated_file_does_not_repeat_evidence_and_pending_is_excluded(self):
        first = result('part.pdf', [1])
        second = result('pending.pdf', [])
        second['comparison']['results']['A']['pending_review'] = {
            'measurements': [{'key': ['linear', 50.8, 'mm'], 'count': 1}]}
        combined = combine_detail_matches([first, deepcopy(first), second], 'A')
        self.assertEqual(len(combined['measurements']), 1)

    def test_table_displays_original_units_source_counts_and_threads(self):
        class Table:
            def __init__(self):
                self.rows = []
            def get_children(self):
                return []
            def insert(self, parent, position, values):
                self.rows.append(values)
        table = Table()
        combined = combine_detail_matches([result('part.pdf', [1], threads=[{'thread': 'M6', 'quantity': 2}])], 'A')
        PanelPartApp._fill_combined_matches(table, combined)
        self.assertEqual(table.rows[0], ('linear', 1, 'inch', 1, 'SAME-NUMBER — part.pdf [association unconfirmed]'))
        self.assertEqual(table.rows[1], ('thread', 'M6', 'quantity 2', 1, 'SAME-NUMBER — part.pdf [association unconfirmed]'))


if __name__ == '__main__':
    unittest.main()
