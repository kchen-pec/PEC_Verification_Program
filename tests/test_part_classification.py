"""Role labels and filters must preserve comparison and confirmation evidence."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace
import tkinter as tk
import unittest

from comparison.part_classification import classify_part, set_part_classification
from comparison.part_discovery import build_part_tree, ready_parts
from comparison.material_bom import compare_rows, parse_material_rows
from material_bom_ui import matching_result_indexes, MaterialBomTab
from part_discovery_ui import PartDiscoveryTab, visible_tree_nodes
from test_part_discovery import _inputs
from test_part_discovery_hierarchy import plate, row


class ClassificationTests(unittest.TestCase):

    def test_parts_are_classified_by_component_identity(self):
        examples = {
            "Electrical": [
                "LED:WHITE 130VAC/DC",
                "LED BULB, FOR CL-100 PILOT LIGHTS",
                "RELAY, HYDRAULIC PUMP MOTOR ALARM",
                "SCREW CONNECTION SOCKET",
                "BREAKER TRIP COIL",
                "FUSE BLOCK",
                "CONTACT BLOCK 1 N.O",
                "HEATER UNIT",
                "ANALOG INPUT MODULE",
            ],
            "Mechanical": [
                "MOUNTING PLATE",
                "CONTACT BLOCK HOLDER",
                "MECHANICAL LATCHING UNIT",
                "RELAY MOUNTING BRACKET",
                "LEGEND PLATE",
                "PANEL GASKET",
                "STAINLESS STEEL SCREW",
            ],
            "Both": [
                "PILOT LIGHT:RED 240VDC",
                "LOCAL CONTROL SWITCH",
                "CB OPERATIONS COUNTER 125 VDC",
                "HYDRAULIC PUMP MOTOR",
                "CIRCUIT BREAKER",
                "HMI DISPLAY",
                "EMERGENCY STOP PULL TO TRIP SWITCH, LEGEND PLATE",
            ],
            "Review": ["", "ABB DB42", "UNKNOWN COMPONENT"],
        }
        for expected, descriptions in examples.items():
            for description in descriptions:
                with self.subTest(description=description):
                    actual = classify_part({"description": description})
                    self.assertEqual(actual["category"], expected)
                    self.assertFalse(actual["verified"])

    def test_equipment_section_and_part_number_do_not_set_role(self):
        material = {
            "description": "MOUNTING PLATE",
            "device": "R2-1",
            "equipment_section": {"text": "CIRCUIT BREAKER"},
        }
        self.assertEqual(
            classify_part(material, {"part_number": "W-654-944"})["category"],
            "Mechanical",
        )
        self.assertEqual(
            classify_part(
                {"description": "", "device": "HMI"}, {"part_number": "W-100"}
            )["category"],
            "Review",
        )

    def test_conflicts_and_low_ocr_confidence_remain_review(self):
        result = classify_part(
            {"description": "MOUNTING PLATE"}, {"description": "RELAY"}
        )
        self.assertEqual(result["category"], "Review")
        self.assertEqual(len(result["evidence"]), 2)
        self.assertEqual(
            classify_part({"description": "LED BULB", "confidence": 0.6})[
                "category"
            ],
            "Review",
        )
        self.assertEqual(
            classify_part({"description": ""}, {"description": "PILOT LIGHT"})[
                "category"
            ],
            "Both",
        )

    def test_filter_and_search_keep_matching_parts_with_equipment_context(self):
        outline, report, _ = _inputs()
        outline["plates"] = [plate("NP7", "CIRCUIT BREAKER T018P8")]
        report["results"] = [
            row("R2-1", "LED BULB", "CIRCUIT BREAKER (GCB)"),
            row("R2-1", "PILOT LIGHT:RED", "CIRCUIT BREAKER (GCB)"),
            row("49", "MOUNTING PLATE", "CIRCUIT BREAKER (GCB)"),
        ]
        tree = build_part_tree(outline, report)
        for category, description in [
            ("Electrical", "LED BULB"),
            ("Mechanical", "MOUNTING PLATE"),
            ("Both", "PILOT LIGHT:RED"),
        ]:
            shown = visible_tree_nodes(tree, "NP7", category)
            parts = [n for _, n in shown if n["kind"] == "device_part"]
            self.assertEqual(
                [n["nameplate"]["text"] for n in parts], [description]
            )
            self.assertEqual(shown[0][1]["tag"], "NP7")
        self.assertEqual(len(visible_tree_nodes(tree, "R2-1", "Electrical")), 2)
        self.assertEqual(visible_tree_nodes(tree, "R2-1", "Mechanical"), [])
        self.assertEqual(len(visible_tree_nodes(tree, "", "All")), 4)

    def test_manual_role_updates_same_material_part_without_changing_confirmation(
        self,
    ):
        outline, report, _ = _inputs()
        report["results"] = [
            row("G1-1,G1-2", "PILOT LIGHT"),
            row("G1-1,G1-2", "LED BULB"),
        ]
        tree = build_part_tree(outline, report)
        part = next(n for n in tree["nodes"] if n.get("display_tag") == "G1-1")
        candidate = part["candidates"][0]
        part.update(
            detail="DETAIL A",
            layout_verified=True,
            part_link_confirmed=True,
            selected_result_index=candidate["result_index"],
            confirmed_pdf={"path": "confirmed.pdf", "part_number": "W-1"},
        )
        ready_before = copy.deepcopy(ready_parts(tree))
        unaffected = copy.deepcopy(
            [
                n
                for n in tree["nodes"]
                if n.get("kind") == "device_part"
                and n["candidates"][0]["result_index"] == 1
            ]
        )
        set_part_classification(
            tree,
            part,
            candidate,
            "Electrical",
            "Reviewed function against catalog",
        )
        corrected = [
            n
            for n in tree["nodes"]
            if n.get("kind") == "device_part"
            and n["candidates"][0]["result_index"] == 0
        ]
        self.assertTrue(
            all(
                n["classification"]["category"] == "Electrical"
                and n["classification"]["verified"]
                for n in corrected
            )
        )
        self.assertEqual(
            candidate["classification"]["previous"]["category"], "Both"
        )
        self.assertEqual(ready_parts(tree), ready_before)
        self.assertEqual(
            [
                n
                for n in tree["nodes"]
                if n.get("kind") == "device_part"
                and n["candidates"][0]["result_index"] == 1
            ],
            unaffected,
        )
        saved = json.loads(json.dumps(tree))
        self.assertTrue(
            any(
                n.get("classification", {}).get("method") == "Manual review"
                for n in saved["nodes"]
            )
        )
        for category, note in [("Guess", "checked"), ("Mechanical", "")]:
            with self.assertRaises(ValueError):
                set_part_classification(tree, part, candidate, category, note)

    def test_material_filter_combines_issue_filter_and_search(self):
        results = [
            dict(row("R2-1", "LED BULB"), status="MATCH"),
            row("R2-1", "PILOT LIGHT"),
            row("49", "MOUNTING PLATE"),
        ]
        self.assertEqual(
            matching_result_indexes(results, "R2-1", part_type="Electrical"),
            [0],
        )
        self.assertEqual(
            matching_result_indexes(
                results, "R2-1", part_type="Electrical", issues_only=True
            ),
            [],
        )
        self.assertEqual(
            matching_result_indexes(results, "", part_type="Mechanical"), [2]
        )
        self.assertEqual(matching_result_indexes(results, "Both"), [1])

    def test_real_pompano_bulb_pilot_and_mounting_plate_stay_distinct(self):
        fixture = json.loads(
            (
                Path(__file__).parent
                / "fixtures"
                / "part_discovery"
                / "pompano_ocr.json"
            ).read_text()
        )
        results = compare_rows(
            parse_material_rows(fixture["material_items"]), fixture["bom_rows"]
        )
        plates = [
            r
            for r in results
            if r["material"]["description"] == "MOUNTING PLATE"
        ]
        self.assertTrue(plates)
        self.assertTrue(
            all(r["classification"]["category"] == "Mechanical" for r in plates)
        )
        for r in results:
            if "R2-1" in r["material"]["device"]:
                expected = (
                    "Electrical"
                    if r["material"]["description"].startswith("LED")
                    else "Both"
                )
                self.assertEqual(r["classification"]["category"], expected)

    def test_both_desktop_views_show_type_and_filter_without_losing_parent(
        self,
    ):
        root = tk.Tk()
        root.withdraw()
        try:
            outline, report, _ = _inputs()
            outline["plates"] = [plate("NP7", "CIRCUIT BREAKER T018P8")]
            report["results"] = [
                dict(
                    row("R2-1", "LED BULB", "CIRCUIT BREAKER (GCB)"),
                    reason="Source review",
                )
            ]
            report["counts"] = {
                "MATCH": 0,
                "DIFFERENCE": 0,
                "NOT FOUND": 0,
                "REVIEW": 1,
            }
            material_tab = MaterialBomTab(root)
            material_tab.report = report
            material_tab._populate()
            item = material_tab.table.get_children()[0]
            self.assertEqual(material_tab.table.set(item, "type"), "Electrical")
            material_tab.part_type_filter.set("Mechanical")
            self.assertFalse(material_tab.table.get_children())
            tab = PartDiscoveryTab(
                root, material_tab=material_tab, on_compare=lambda *_: None
            )
            tab.tree_data = build_part_tree(outline, report)
            tab.part_type_filter.set("Electrical")
            tab.search_text.set("NP7")
            equipment = tab.tree.get_children()[0]
            self.assertEqual(
                tab.tree.item(equipment, "text"), "NP7: CIRCUIT BREAKER T018P8"
            )
            group = tab.tree.get_children(equipment)[0]
            part = tab.tree.get_children(group)[0]
            self.assertEqual(tab.tree.set(part, "type"), "Electrical")
            tab.tree.selection_set(part)
            tab._selected(None)
            self.assertIn(
                "Part type: Electrical", tab.details.get("1.0", "end")
            )
            tab.part_type_filter.set("Mechanical")
            self.assertFalse(tab.tree.get_children())
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()


def test_cancel_button_reaches_the_running_job():
    import threading
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    try:
        tab = MaterialBomTab(root)
        tab.cancel_event = threading.Event()  # what each new run does
        tab.cancel_button.configure(state='normal')
        tab.cancel_button.invoke()
        assert tab.cancel_event.is_set()
    finally:
        root.destroy()
