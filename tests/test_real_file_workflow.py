"""Regression checks against captured user DXF, PDF, and review files."""

from copy import deepcopy
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import pymupdf

from comparison.component_assignment import compare_assigned_detail, requirements
from comparison.detail_part import compare_all_details, compare_detail_to_part
from desktop_app import PanelPartApp
from grouping.details import extract_detail_measurements
from input.dxf import extract_dxf
from input.part import load_part_json
from input.pdf_dimensions import extract_pdf_dimensions
from output.pdf_review import apply_pdf_review

FIXTURES = Path(__file__).parent / 'fixtures' / 'real_drawings'


class RealFileWorkflowTests(unittest.TestCase):

    def test_detail_c_cutout_does_not_gain_unassigned_point14_hole(self):
        report = compare_detail_to_part(
            self.panel,
            self.parts['trumeter'],
            'DETAIL C',
            comparison_mode='displayed_values',
            comparison_scope='cutout_diameter',
        )
        # The cutout matches, but the reviewed data omits the drawing's
        # 0.138 (2X) holes, so the Ø0.14 panel holes stay unchecked.
        self.assertEqual(report['status'], 'REVIEW')
        self.assertIn(
            'panel holes beside the cutout are not checked against this part',
            report['review_reasons'],
        )
        self.assertEqual(
            [r['display_key'][1] for r in report['matched']['measurements']],
            [1.01, 1.46],
        )
        self.assertFalse(report['missing_from_part']['measurements'])
        self.assertTrue(
            any(
                item.get('value') == 0.14
                for item in report['layout_requirements']
            )
        )
        with_holes = compare_detail_to_part(
            self.panel,
            self.trumeter_with_holes(),
            'DETAIL C',
            comparison_mode='displayed_values',
            comparison_scope='cutout_diameter',
        )
        self.assertEqual(with_holes['status'], 'PASS')

    def trumeter_with_holes(self):
        # Printed on the Trumeter drawing: Ø 0.138 (3.5), 2X.
        part = deepcopy(self.parts['trumeter'])
        part['measurements'].append(
            dict(
                id='holes-0.138',
                category='diameter',
                value=0.138,
                unit='inch',
                quantity=2,
                feature='mounting hole',
                verified=True,
                source=dict(part['measurements'][0]['source'], handle=None),
            )
        )
        return part

    @classmethod
    def setUpClass(cls):
        cls.panel = extract_detail_measurements(
            extract_dxf(FIXTURES / 'swing-panel.dxf')
        )
        cls.parts = {
            name: load_part_json(
                FIXTURES / name / 'decisions.json',
                extraction_path=FIXTURES / name / 'extraction.json',
            )
            for name in ('trumeter', 'sel2411', 'control-switch')
        }

    def compare(self, name, detail):
        return compare_detail_to_part(
            self.panel,
            self.parts[name],
            detail,
            comparison_mode='displayed_values',
        )

    def test_fixture_checksums_and_pdf_review_identity(self):
        manifest = json.loads((FIXTURES / 'manifest.json').read_text())
        for filename, metadata in manifest['files'].items():
            with self.subTest(file=filename):
                self.assertEqual(
                    hashlib.sha256(
                        (FIXTURES / filename).read_bytes()
                    ).hexdigest(),
                    metadata['sha256'],
                )
        for name, part in self.parts.items():
            with self.subTest(part=name):
                self.assertEqual(
                    hashlib.sha256(
                        (FIXTURES / name / 'drawing.pdf').read_bytes()
                    ).hexdigest(),
                    part['source']['sha256'],
                )

    def test_trumeter_cutout_matches_detail_c_only(self):
        report = compare_all_details(
            self.panel,
            self.trumeter_with_holes(),
            comparison_mode='displayed_values',
        )
        self.assertEqual(report['matching_details'], ['DETAIL C'])
        detail = report['results']['DETAIL C']
        self.assertEqual(detail['requirement_scope'], 'cutout')
        self.assertEqual(
            {r['display_key'][1] for r in detail['matched']['measurements']},
            {1.46, 1.01},
        )
        self.assertFalse(detail['missing_from_part']['measurements'])
        self.assertIn(
            0.73,
            [
                m['value']
                for m in detail['context_requirements']['measurements']
            ],
        )

    def test_sel2411_cutout_matches_detail_a_only(self):
        report = compare_all_details(
            self.panel,
            self.parts['sel2411'],
            comparison_mode='displayed_values',
        )
        self.assertEqual(report['matching_details'], ['DETAIL A'])
        self.assertEqual(
            {
                r['display_key'][1]
                for r in report['results']['DETAIL A']['matched'][
                    'measurements'
                ]
            },
            {5.47, 7.36},
        )

    def test_wrong_pdf_does_not_satisfy_other_cutout(self):
        for name, detail in [('trumeter', 'DETAIL A'), ('sel2411', 'DETAIL C')]:
            with self.subTest(part=name, detail=detail):
                report = self.compare(name, detail)
                self.assertNotEqual(report['status'], 'PASS')
                self.assertFalse(report['requirements_satisfied'])

    def test_control_switch_does_not_pass_entire_detail_d(self):
        report = self.compare('control-switch', 'DETAIL D')
        self.assertEqual(report['status'], 'REVIEW')
        self.assertFalse(report['requirements_satisfied'])
        self.assertIn(
            ['diameter', 0.88, 'inch'],
            [r['display_key'] for r in report['matched']['measurements']],
        )
        self.assertIn(
            ['diameter', 0.22, 'inch'],
            [
                r['display_key']
                for r in report['missing_from_part']['measurements']
            ],
        )

    def test_unreviewed_pdf_values_remain_pending(self):
        raw = json.loads(
            (FIXTURES / 'trumeter' / 'extraction.json').read_text()
        )
        report = compare_detail_to_part(
            self.panel, raw, 'DETAIL C', comparison_mode='displayed_values'
        )
        self.assertEqual(report['status'], 'MISSING')
        self.assertFalse(report['requirements_satisfied'])
        self.assertFalse(report['matched']['measurements'])

    def test_decisions_from_different_pdf_are_rejected(self):
        raw = json.loads((FIXTURES / 'sel2411' / 'extraction.json').read_text())
        decisions = json.loads(
            (FIXTURES / 'trumeter' / 'decisions.json').read_text()
        )
        with self.assertRaises(ValueError):
            apply_pdf_review(raw, decisions)

    def test_removed_approved_cutout_value_stays_missing(self):
        part = deepcopy(self.parts['trumeter'])
        part['measurements'] = [
            m for m in part['measurements'] if m['value'] != 1.01
        ]
        report = compare_detail_to_part(
            self.panel, part, 'DETAIL C', comparison_mode='displayed_values'
        )
        self.assertNotEqual(report['status'], 'PASS')
        self.assertIn(
            1.01,
            [
                r['display_key'][1]
                for r in report['missing_from_part']['measurements']
            ],
        )

    def test_metric_equivalents_of_reviewed_cutout_pass(self):
        for name, detail in [('trumeter', 'DETAIL C'), ('sel2411', 'DETAIL A')]:
            with self.subTest(part=name):
                part = (
                    self.trumeter_with_holes()
                    if name == 'trumeter'
                    else deepcopy(self.parts[name])
                )
                for item in part['measurements']:
                    item['value'] = float(
                        Decimal(str(item['value'])) * Decimal('25.4')
                    )
                    item['unit'] = 'mm'
                report = compare_detail_to_part(
                    self.panel, part, detail, comparison_mode='displayed_values'
                )
                self.assertEqual(report['status'], 'PASS')

    def test_assigning_wrong_part_does_not_supply_cutout_dimensions(self):
        detail = self.panel['details']['DETAIL C']
        assignments = {key: 'sel2411' for key in requirements(detail)}
        result = compare_assigned_detail(
            self.panel, 'DETAIL C', self.parts, assignments
        )
        self.assertNotEqual(result['parts']['sel2411']['status'], 'PASS')
        self.assertFalse(result['parts']['sel2411']['requirements_satisfied'])

    def test_assignment_does_not_reset_other_real_pass(self):
        app = object.__new__(PanelPartApp)
        app.panel_data = self.panel
        app.component_assignments = {}
        app.component_reports = {}
        app.comparison_mode = 'displayed_values'
        app.results = [
            {
                'path': name,
                'part': part,
                'error': None,
                'comparison': compare_all_details(
                    self.panel, part, comparison_mode='displayed_values'
                ),
            }
            for name, part in self.parts.items()
        ]
        assignments = {
            key: 'trumeter'
            for key in requirements(self.panel['details']['DETAIL C'])
        }
        app._apply_component_assignments({'DETAIL C': assignments})
        sel = next(r for r in app.results if r['path'] == 'sel2411')
        self.assertEqual(
            sel['comparison']['results']['DETAIL A']['status'], 'PASS'
        )
        app._apply_component_assignments({'DETAIL C': assignments})
        self.assertEqual(
            sel['comparison']['results']['DETAIL A']['status'], 'PASS'
        )

    def test_native_pdf_extraction_across_three_actual_files(self):
        for name in self.parts:
            with self.subTest(file=name):
                raw = extract_pdf_dimensions(
                    FIXTURES / name / 'drawing.pdf', name, ocr_mode='never'
                )
                with pymupdf.open(FIXTURES / name / 'drawing.pdf') as doc:
                    self.assertEqual(
                        raw['selected_pages'], list(range(1, len(doc) + 1))
                    )
                if name == 'control-switch':
                    # This file is raster-only. Native extraction cannot
                    # manufacture measurements; its OCR evidence is captured
                    # separately in extraction.json and replayed above.
                    self.assertFalse(raw['unresolved_dimensions'])
                    self.assertEqual(raw['status'], 'REVIEW')
                else:
                    self.assertTrue(raw['unresolved_dimensions'])
                self.assertEqual(raw['measurements'], [])
                for candidate in raw['unresolved_dimensions']:
                    self.assertIn(
                        candidate['source']['page'], raw['selected_pages']
                    )
                    self.assertEqual(len(candidate['source']['bbox']), 4)

    def test_multipage_pdf_built_from_real_datasheets_visits_every_page(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'combined.pdf'
            with pymupdf.open() as combined:
                for name in self.parts:
                    with pymupdf.open(
                        FIXTURES / name / 'drawing.pdf'
                    ) as source:
                        combined.insert_pdf(source)
                combined.save(path)
            raw = extract_pdf_dimensions(path, 'combined', ocr_mode='never')
            self.assertEqual(raw['selected_pages'], [1, 2, 3])
            self.assertEqual({page['page'] for page in raw['pages']}, {1, 2, 3})
            self.assertEqual(
                {c['source']['page'] for c in raw['unresolved_dimensions']},
                {1, 2},
            )


if __name__ == '__main__':
    unittest.main()
