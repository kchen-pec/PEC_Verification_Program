"""Regression checks for exact comparison and incomplete drawing evidence."""

import copy
import unittest

from comparison.report import build_report


def measurement(value="1", unit="inch", feature="hole_1"):
    return {
        "category": "mounting_hole_diameter",
        "feature": feature,
        "value": value,
        "unit": unit,
        "verified": True,
        "source": {"pdf": "fixture.pdf", "page": 1},
    }


def project():
    return {
        "schema_version": 1,
        "bom_coverage_confirmed": True,
        "bom": [
            {
                "item_number": "1",
                "part_number": "PART-A",
                "quantity": 1,
                "in_scope": True,
                "verified": True,
            }
        ],
        "parts": [
            {
                "part_number": "PART-A",
                "coverage_confirmed": True,
                "measurements": [measurement()],
            }
        ],
        "components": [
            {
                "instance_id": "panel-1/A",
                "item_number": "1",
                "mapping_verified": True,
                "measurements": [measurement("25.4", "mm")],
            }
        ],
    }


class ComparisonTests(unittest.TestCase):

    def test_equivalent_units_pass(self):
        report = build_report(project())
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(
            report["components"][0]["checks"][0]["difference_mm"], "0"
        )

    def test_mixed_fraction_exact(self):
        data = project()
        data["parts"][0]["measurements"][0]["value"] = "1-3/16"
        data["components"][0]["measurements"][0]["value"] = "30.1625"
        self.assertEqual(build_report(data)["status"], "PASS")

    def test_rounded_dual_units_fit(self):
        # Same fit rule as the desktop app: default band of +/-0.254 mm.
        data = project()
        data["parts"][0]["measurements"][0]["value"] = ".88"
        data["components"][0]["measurements"][0]["value"] = "22.3"
        self.assertEqual(build_report(data)["status"], "PASS")

    def test_default_band_edges(self):
        for value, status in (("25.40000000000001", "PASS"), ("25.7", "FAIL")):
            with self.subTest(value=value):
                data = project()
                data["components"][0]["measurements"][0]["value"] = value
                self.assertEqual(build_report(data)["status"], status)

    def test_missing_unknown_unverified_or_ambiguous_is_review(self):
        for change in (
            "missing",
            "unknown_unit",
            "unverified",
            "duplicate",
            "feature",
            "float",
            "zero_denominator",
            "source",
        ):
            with self.subTest(change=change):
                data = project()
                measures = data["components"][0]["measurements"]
                if change == "missing":
                    measures.clear()
                elif change == "unknown_unit":
                    measures[0]["unit"] = None
                elif change == "unverified":
                    measures[0]["verified"] = False
                elif change == "duplicate":
                    measures.append(copy.deepcopy(measures[0]))
                elif change == "feature":
                    measures[0]["feature"] = "different_hole"
                elif change == "float":
                    measures[0]["value"] = 25.4
                elif change == "zero_denominator":
                    measures[0]["value"] = "1/0"
                else:
                    measures[0].pop("source")
                self.assertEqual(build_report(data)["status"], "REVIEW")

    def test_instances_are_compared_individually(self):
        data = project()
        data["bom"][0]["quantity"] = 2
        other = copy.deepcopy(data["components"][0])
        other["instance_id"] = "panel-1/B"
        other["measurements"][0]["value"] = "26"
        data["components"].append(other)
        report = build_report(data)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["summary"], {"PASS": 1, "FAIL": 1, "REVIEW": 0})

    def test_fail_is_not_hidden_by_missing_feature(self):
        data = project()
        data["parts"][0]["measurements"].append(measurement(feature="hole_2"))
        data["components"][0]["measurements"][0]["value"] = "26"
        report = build_report(data)
        self.assertEqual(report["status"], "FAIL")
        self.assertIn(
            "REVIEW", [c["status"] for c in report["components"][0]["checks"]]
        )

    def test_missing_bom_instances_and_coverage_prevent_pass(self):
        for change in (
            "bom",
            "reference",
            "quantity",
            "coverage",
            "mapping",
            "duplicate_instance",
            "duplicate_part",
        ):
            with self.subTest(change=change):
                data = project()
                if change == "bom":
                    data["bom"].clear()
                elif change == "reference":
                    data["parts"].clear()
                elif change == "quantity":
                    data["bom"][0]["quantity"] = 2
                elif change == "coverage":
                    data["parts"][0]["coverage_confirmed"] = False
                elif change == "mapping":
                    data["components"][0]["mapping_verified"] = False
                elif change == "duplicate_instance":
                    data["components"].append(
                        copy.deepcopy(data["components"][0])
                    )
                else:
                    data["parts"].append(copy.deepcopy(data["parts"][0]))
                self.assertEqual(build_report(data)["status"], "REVIEW")

    def test_empty_project_never_passes(self):
        data = dict(
            schema_version=1,
            bom=[],
            parts=[],
            components=[],
            bom_coverage_confirmed=True,
        )
        self.assertEqual(build_report(data)["status"], "REVIEW")


if __name__ == "__main__":
    unittest.main()


def test_huge_measurement_value_is_review_not_a_crash():
    from comparison.report import build_report

    data = project()
    data['components'][0]['measurements'][0]['value'] = '9' * 400
    report = build_report(data)
    assert report['status'] == 'REVIEW'


def test_unresolved_part_tolerance_is_review_with_a_reason():
    from comparison.report import compare_component

    source = {'pdf': 'p.pdf', 'page': 1}

    def item(**extra):
        return dict(category='cutout_dimension', feature='width',
                    value='22.3', unit='mm', verified=True, source=source,
                    **extra)

    reference = {'coverage_confirmed': True,
                 'measurements': [item(tolerance={'unresolved': True})]}
    result = compare_component({'measurements': [item()]}, reference)
    assert result['status'] == 'REVIEW'
    assert result['checks'][0]['reason'] == 'Part tolerance could not be read'
