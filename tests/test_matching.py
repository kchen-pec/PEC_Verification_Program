"""Panel-local BOM joins and explicit layout-to-device reference binding."""

import copy
import unittest

from comparison.linking import link_measurements
from comparison.report import build_report
from test_comparison import measurement, project


class ScopedMatchingTests(unittest.TestCase):

    def two_panels(self):
        data = project()
        data["bom"][0]["panel_mark"] = "MK.001"
        data["components"][0]["instance_id"] = "MK.001/A"
        row = copy.deepcopy(data["bom"][0])
        row["panel_mark"] = "MK.002"
        data["bom"].append(row)
        other = copy.deepcopy(data["components"][0])
        other["instance_id"] = "MK.002/A"
        data["components"].append(other)
        return data

    def test_repeated_numbers_across_panels_are_not_duplicates(self):
        report = build_report(self.two_panels())
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["issues"], [])

    def test_same_panel_duplicate_still_rejected(self):
        data = self.two_panels()
        data["bom"].append(copy.deepcopy(data["bom"][0]))
        self.assertEqual(build_report(data)["status"], "REVIEW")

    def test_no_cross_panel_fallback(self):
        data = self.two_panels()
        data["components"][0]["panel_mark"] = "MK.003"
        report = build_report(data)
        self.assertEqual(report["components"][0]["status"], "REVIEW")
        self.assertTrue(any("MK.001" in issue for issue in report["issues"]))

    def test_null_item_remains_null(self):
        data = project()
        data["components"][0]["item_number"] = None
        self.assertIsNone(build_report(data)["components"][0]["item_number"])

    def test_materials_and_fabrication_numbers_do_not_collide(self):
        data = project()
        row = copy.deepcopy(data["bom"][0])
        row.update(
            bom_scope="materials",
            in_scope=False,
            exclusion_reason="Fixture outside panel",
        )
        data["bom"].append(row)
        self.assertEqual(build_report(data)["status"], "PASS")

    def test_declared_alias_is_used(self):
        data = project()
        data["parts"][0].update(part_number="CANONICAL", aliases=["PART-A"])
        self.assertEqual(build_report(data)["status"], "PASS")

    def test_ambiguous_alias_is_review(self):
        data = project()
        data["parts"].append(
            {"part_number": "OTHER", "aliases": ["PART-A"], "measurements": []}
        )
        self.assertEqual(build_report(data)["status"], "REVIEW")

    def test_hole_quantity_is_compared(self):
        data = project()
        data["parts"][0]["measurements"][0]["quantity"] = 3
        data["components"][0]["measurements"][0]["quantity"] = 2
        self.assertEqual(build_report(data)["status"], "FAIL")


class LinkingTests(unittest.TestCase):

    def inputs(self):
        data = project()
        catalog = {"schema_version": 1, "parts": copy.deepcopy(data["parts"])}
        data["parts"][0]["measurements"] = []
        data["components"][0].update(
            instance_id="MK.001/detail-A",
            item_number=None,
            mapping_verified=False,
        )
        data["bom"][0]["panel_mark"] = "MK.001"
        bindings = {
            "schema_version": 1,
            "bindings": [
                {
                    "instance_id": "MK.001/detail-A",
                    "verified": True,
                    "bom": {"panel_mark": "MK.001", "item_number": "1"},
                    "source": {"pdf": "layout.pdf", "page": 12},
                }
            ],
        }
        return data, catalog, bindings

    def test_binding_and_reference_population_preserve_original(self):
        data, catalog, bindings = self.inputs()
        original = copy.deepcopy(data)
        linked = link_measurements(data, catalog, bindings)
        self.assertEqual(data, original)
        self.assertEqual(build_report(linked)["status"], "PASS")

    def test_empty_bindings_do_not_infer_identity(self):
        data, catalog, bindings = self.inputs()
        bindings["bindings"] = []
        linked = link_measurements(data, catalog, bindings)
        self.assertIsNone(linked["components"][0]["item_number"])
        self.assertEqual(build_report(linked)["status"], "REVIEW")

    def test_unverified_binding_never_fails(self):
        data, catalog, bindings = self.inputs()
        bindings["bindings"][0]["verified"] = False
        data["components"][0]["measurements"][0]["value"] = "999"
        self.assertEqual(
            build_report(link_measurements(data, catalog, bindings))["status"],
            "REVIEW",
        )

    def test_binding_can_resolve_device_even_without_part_pdf(self):
        data, catalog, bindings = self.inputs()
        data["parts"] = []
        catalog["parts"] = []
        linked = link_measurements(data, catalog, bindings)
        self.assertTrue(linked["components"][0]["mapping_verified"])
        self.assertEqual(
            build_report(linked)["components"][0]["part_number"], "PART-A"
        )
        self.assertEqual(build_report(linked)["status"], "REVIEW")

    def test_layout_expands_shared_detail_to_physical_instances(self):
        data, catalog, bindings = self.inputs()
        data["bom"][0]["quantity"] = 2
        bindings["layout_instances"] = [
            {
                "template_instance_id": "MK.001/detail-A",
                "instance_id": f"MK.001/NP{i}",
                "layout_source": {"pdf": "layout.pdf", "page": 12},
            }
            for i in (1, 2)
        ]
        binding = bindings["bindings"][0]
        bindings["bindings"] = [
            dict(binding, instance_id=f"MK.001/NP{i}") for i in (1, 2)
        ]
        linked = link_measurements(data, catalog, bindings)
        self.assertEqual(len(linked["detail_templates"]), 1)
        self.assertEqual(build_report(linked)["summary"]["PASS"], 2)

    def test_invalid_feature_map_is_not_partially_applied(self):
        data, catalog, bindings = self.inputs()
        bindings["bindings"][0]["feature_map"] = [
            {
                "from": {"category": "cutout_dimension", "feature": "missing"},
                "to": {"category": "cutout_dimension", "feature": "shaft"},
            }
        ]
        linked = link_measurements(data, catalog, bindings)
        self.assertFalse(linked["components"][0]["mapping_verified"])
        self.assertIsNone(linked["components"][0]["item_number"])


if __name__ == "__main__":
    unittest.main()
