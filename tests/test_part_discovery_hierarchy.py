"""Regression cases for equipment identity, complete inventory, and OCR recovery."""

import copy
import json
from pathlib import Path
import tempfile
import threading
import unittest
import tkinter as tk

import pymupdf

from comparison.material_bom import parse_material_rows, compare_rows
from comparison.part_discovery import (
    build_part_tree,
    confirm_equipment_parent,
    device_tags,
    parse_device_callouts,
    parse_nameplate_locations,
    refine_outline_locations,
)
from part_discovery_ui import visible_tree_nodes, PartDiscoveryTab
from test_part_discovery import _inputs, _item


def row(device, description, section=None):
    return {
        "status": "REVIEW",
        "bom": None,
        "material": {
            "device": device,
            "description": description,
            "manufacturer_info": "",
            "source": {"page": 1},
            "equipment_section": {"text": section, "source": {"page": 1}}
            if section
            else None,
        },
    }


def plate(tag, text):
    return {"tag": tag, "text": text, "source": {"page": 12, "bbox": {}}}


class HierarchyTests(unittest.TestCase):

    def test_real_pompano_evidence_recovers_lamps_and_rejects_false_nameplate_matches(
        self,
    ):
        data = json.loads(
            (
                Path(__file__).parent
                / "fixtures"
                / "part_discovery"
                / "pompano_ocr.json"
            ).read_text(encoding="utf-8")
        )
        rows = parse_material_rows(data["material_items"])
        report = {
            "material_list": {"sha256": data["provenance"]["material_sha256"]},
            "actual_bom": {"sha256": data["provenance"]["bom_sha256"]},
            "results": compare_rows(rows, data["bom_rows"]),
        }
        tree = build_part_tree(data["outline"], report)
        self.assertEqual(tree["inventory"]["represented_rows"], 103)
        by_tag = {n["tag"]: n for n in tree["nodes"]}
        self.assertEqual(by_tag["NP7"]["candidates"], [])
        self.assertEqual(by_tag["NP13"]["candidates"], [])
        self.assertEqual(
            [c["material"]["device"] for c in by_tag["NP6"]["candidates"]],
            ["01G1 - 01G2"],
        )
        self.assertEqual(
            [c["material"]["device"] for c in by_tag["NP3"]["candidates"]],
            ["77"],
        )
        for tag, items in [
            ("R2-1", {"134", "136"}),
            ("R1-1", {"134", "136"}),
            ("G1-1", {"134", "135"}),
        ]:
            parts = [n for n in tree["nodes"] if n.get("display_tag") == tag]
            self.assertEqual(len(parts), 2)
            self.assertEqual(
                {n["candidates"][0]["bom"]["item"] for n in parts}, items
            )
            self.assertTrue(
                all(
                    n["parent_tag"] == "NP7"
                    and n["outline_callout"] is not None
                    for n in parts
                )
            )
            self.assertTrue(all(not n["part_link_confirmed"] for n in parts))
        self.assertTrue(
            {"G3", "G4", "G5", "G6", "G7", "G8"}.issubset(
                {n.get("display_tag") for n in tree["nodes"]}
            )
        )

    def test_desktop_tree_places_devices_under_equipment_and_keeps_parent_during_search(
        self,
    ):
        from types import SimpleNamespace

        root = tk.Tk()
        root.withdraw()
        try:
            outline, report, _ = _inputs()
            outline["plates"] = [plate("NP7", "CIRCUIT BREAKER T018P8")]
            report["results"] = [
                row("R2-1", "LED BULB", "CIRCUIT BREAKER (GCB)"),
                row("R2-1", "RED PILOT LIGHT", "CIRCUIT BREAKER (GCB)"),
                row("G7", "GREEN PILOT LIGHT"),
            ]
            tab = PartDiscoveryTab(
                root,
                material_tab=SimpleNamespace(report=report),
                on_compare=lambda *_: None,
            )
            tab.tree_data = build_part_tree(outline, report)
            tab._populate()
            equipment = next(
                i
                for i in tab.tree.get_children()
                if tab.tree.item(i, "text").startswith("NP7:")
            )
            group = next(
                i
                for i in tab.tree.get_children(equipment)
                if tab.tree.item(i, "text").startswith("R2-1")
            )
            self.assertEqual(len(tab.tree.get_children(group)), 2)
            tab.search_text.set("R2-1")
            self.assertEqual(len(tab.tree.get_children()), 1)
            equipment = tab.tree.get_children()[0]
            self.assertTrue(tab.tree.item(equipment, "text").startswith("NP7:"))
            group = tab.tree.get_children(equipment)[0]
            part = tab.tree.get_children(group)[0]
            candidate = tab.tree.get_children(part)[0]
            tab.tree.selection_set(candidate)
            tab._selected(None)
            self.assertIn("Equipment: NP7", tab.details.get("1.0", "end"))
            self.assertIn("3 parts", tab.status.get())
            self.assertEqual(tab.tree_data["inventory"]["represented_rows"], 3)
        finally:
            root.destroy()

    def test_generic_words_do_not_link_incompatible_parts(self):
        outline, report, _ = _inputs()
        outline["plates"] = [
            plate("NP7", "CIRCUIT BREAKER T018P8"),
            plate("NP6", "GROUND SWITCH T02141 CONTROL SWITCH"),
            plate("NP13", "CAPACITOR BANK - 1"),
            plate("NP3", "CIRCUIT BREAKER OPERATIONS (COUNTS ON CLOSE)"),
            plate(
                "NP17", "VERIFY BREAKER T018P8 BEFORE OPERATING GROUND SWITCH"
            ),
            plate("NP15", "INFORMATION TAG 30-T018P8"),
        ]
        report["results"] = [
            row("8-MSM", "2 POLE MINIATURE CIRCUIT BREAKER"),
            row("GFR", "GROUND FAULT OUTLET"),
            row("CAP", "CAPACITOR 4.7 uF 450V"),
            row("77", "CB OPERATIONS COUNTER 125 VDC"),
            row("77X", "CB OPERATION COUNTER LATCHING RELAY"),
            row("01G1", "LOCAL CONTROL SWITCH, GROUND SWITCH <OPEN / CLOSE>"),
            row("30-T018P8", "ANNUNCIATOR"),
        ]
        tree = build_part_tree(outline, report)
        by_tag = {n["tag"]: n for n in tree["nodes"]}
        for tag in ("NP7", "NP13", "NP17", "NP15"):
            self.assertEqual(by_tag[tag]["candidates"], [], tag)
        self.assertEqual(
            [c["material"]["device"] for c in by_tag["NP6"]["candidates"]],
            ["01G1"],
        )
        self.assertEqual(
            [c["material"]["device"] for c in by_tag["NP3"]["candidates"]],
            ["77"],
        )

    def test_inventory_retains_every_row_without_outline_recognition_or_bom(
        self,
    ):
        outline, report, _ = _inputs()
        report["results"] = [
            row("G3-G8", "PILOT LIGHT"),
            row("23", "THERMOSTAT"),
            row("M", "MOTOR"),
            row("49-1 - 49-4", "OVERLOAD"),
            row("", "UNREADABLE DEVICE"),
            row("52CC (YE)", "COIL"),
        ]
        tree = build_part_tree(outline, report)
        parts = [n for n in tree["nodes"] if n["kind"] == "device_part"]
        self.assertEqual(
            {n["candidates"][0]["result_index"] for n in parts}, set(range(6))
        )
        self.assertTrue(
            {
                "G3",
                "G4",
                "G5",
                "G6",
                "G7",
                "G8",
                "23",
                "M",
                "49-2",
                "49-3",
                "52CC",
            }.issubset({n["display_tag"] for n in parts})
        )
        self.assertEqual(tree["inventory"]["represented_rows"], 6)
        self.assertTrue(all(n["status"] == "LOCATION REVIEW" for n in parts))
        self.assertNotIn("YE", {n["display_tag"] for n in parts})

    def test_compatible_candidates_are_not_truncated_at_five(self):
        outline, report, _ = _inputs()
        outline["plates"] = [plate("NP4", "PUMP MOTOR OPERATIONS")]
        report["results"] = [
            row(f"77M{i}", "CB PUMP MOTOR COUNTER 125 VDC") for i in range(8)
        ]
        tree = build_part_tree(outline, report)
        self.assertEqual(len(tree["nodes"][0]["candidates"]), 8)

    def test_section_connects_every_lamp_part_to_unique_breaker(self):
        outline, report, _ = _inputs()
        outline["plates"] = [
            plate("NP7", "CIRCUIT BREAKER T018P8"),
            plate("NP3", "CIRCUIT BREAKER OPERATIONS"),
            plate("NP17", "VERIFY BREAKER T018P8"),
        ]
        report["results"] = [
            row("R1-1,R2-1", "LED BULB", "CIRCUIT BREAKER (GCB)"),
            row("R1-1,R2-1", "RED PILOT LIGHT", "CIRCUIT BREAKER (GCB)"),
            row("G1-1", "GREEN PILOT LIGHT", "CIRCUIT BREAKER (GCB)"),
        ]
        tree = build_part_tree(outline, report)
        parts = [n for n in tree["nodes"] if n["kind"] == "device_part"]
        self.assertEqual(len(parts), 5)
        self.assertTrue(all(n["parent_tag"] == "NP7" for n in parts))
        self.assertTrue(
            all(
                not n["equipment_association"]["verified"]
                and not n["part_link_confirmed"]
                for n in parts
            )
        )
        found = visible_tree_nodes(tree, "R2-1")
        self.assertEqual(
            {n.get("display_tag", n["tag"]) for _, n in found}, {"NP7", "R2-1"}
        )
        self.assertEqual(len(found), 3)
        self.assertEqual(len(visible_tree_nodes(tree, "NP7")), 6)
        self.assertEqual(
            len(visible_tree_nodes(tree, "T018P8")), 7
        )  # Warning text also contains that code.

    def test_multiple_breakers_stay_unassigned_until_review(self):
        outline, report, _ = _inputs()
        outline["plates"] = [
            plate("NP7", "CIRCUIT BREAKER T018P8"),
            plate("NP8", "CIRCUIT BREAKER T018P9"),
        ]
        report["results"] = [
            row("R2-1", "RED PILOT LIGHT", "CIRCUIT BREAKER (GCB)")
        ]
        tree = build_part_tree(outline, report)
        device = tree["nodes"][-1]
        self.assertIsNone(device["parent_tag"])
        self.assertEqual(device["parent_candidates"], ["NP7", "NP8"])
        report["results"][0]["material"]["equipment_section"][
            "text"
        ] += " T018P9"
        self.assertEqual(
            build_part_tree(outline, report)["nodes"][-1]["parent_tag"], "NP8"
        )

    def test_manual_group_correction_updates_assembly_parts_only(self):
        outline, report, _ = _inputs()
        report["results"] = [
            row("R2-1", "BULB"),
            row("R2-1", "PILOT LIGHT"),
            row("G1-1", "PILOT LIGHT"),
        ]
        tree = build_part_tree(outline, report)
        device = tree["nodes"][-3]
        untouched = copy.deepcopy(tree["nodes"][-1])
        with self.assertRaises(ValueError):
            confirm_equipment_parent(tree, device, "NP1", "")
        with self.assertRaises(ValueError):
            confirm_equipment_parent(tree, device, "NP99", "checked")
        device.update(
            part_link_confirmed=True,
            confirmed_pdf={"path": "old.pdf"},
            detail="DETAIL A",
        )
        confirm_equipment_parent(
            tree, device, "NP1", "wiring diagram page 13 checked"
        )
        for n in tree["nodes"][-3:-1]:
            self.assertEqual(n["parent_tag"], "NP1")
            self.assertTrue(n["equipment_association"]["verified"])
            self.assertFalse(n["part_link_confirmed"])
            self.assertIsNone(n["confirmed_pdf"])
        self.assertEqual(tree["nodes"][-1], untouched)

    def test_same_tag_in_different_equipment_sections_is_not_one_assembly(self):
        outline, report, _ = _inputs()
        report["results"] = [
            row("57a", "AUXILIARY CONTACT", "CIRCUIT BREAKER (GCB)"),
            row(
                "57a",
                "AUXILIARY CONTACT",
                "MOTOR OPERATED FAST ACTING GROUND SWITCH (FAGS)",
            ),
        ]
        tree = build_part_tree(outline, report)
        first, second = tree["nodes"][-2:]
        original = copy.deepcopy(second)
        confirm_equipment_parent(tree, first, "NP1", "source checked")
        self.assertEqual(second, original)

    def test_legend_and_embedded_references_are_not_physical_callouts(self):
        plates = [
            dict(
                plate("NP7", "BREAKER"),
                source={
                    "page": 1,
                    "bbox": {"x0": 0, "y0": 0, "x1": 200, "y1": 100},
                },
            )
        ]
        items = [
            _item("B1", 50, 50),
            _item("NP7", 50, 60),
            _item("NP7", 50, 200),
            _item("8-M-S8", 50, 250),
            _item("GROUND SWITCH T02141", 50, 280),
            _item("R1-1 R2-1", 50, 300),
        ]
        calls = parse_device_callouts(items, plates=plates, scale=1)
        self.assertEqual({c["tag"] for c in calls}, {"R1-1", "R2-1"})
        self.assertEqual(
            len(
                parse_nameplate_locations(items, plates, page_number=1, scale=1)
            ),
            1,
        )

    def test_device_ranges_and_numeric_identifiers(self):
        self.assertEqual(device_tags("G3-G6"), ["G3", "G4", "G5", "G6"])
        self.assertEqual(
            device_tags("49-1 THRU 49-3"), ["49-1", "49-2", "49-3"]
        )
        self.assertEqual(device_tags("01D1 - 01D2"), ["01D1", "01D2"])
        self.assertEqual(device_tags("30-T018P8"), ["30-T018P8"])
        self.assertEqual(device_tags("52CC (YE)"), ["52CC"])

    def test_detail_ocr_uses_expected_tags_preserves_coordinates_and_caches_raw_items(
        self,
    ):
        outline, report, _ = _inputs()
        outline["page"] = 1
        outline["callouts"] = parse_device_callouts(
            [_item("R1-1", 200, 200)], scale=1
        )
        report["results"] = [row("R1-1,R2-1", "PILOT LIGHT")]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "outline.pdf"
            doc = pymupdf.open()
            doc.new_page()
            doc.save(path)
            doc.close()
            outline["path"] = str(path)
            expected_box = {"x0": 101.25, "y0": 110, "x1": 117.5, "y1": 113.75}

            def recognize(image):
                return [
                    _item("R2-1", 145, 180),
                    _item("NOTEXPECTED7", 100, 100),
                    _item("NP1", 200, 200),
                ]

            result = refine_outline_locations(
                outline,
                report,
                cache_dir=Path(temp) / "cache",
                recognize=recognize,
            )
            recovered = next(
                c for c in result["callouts"] if c["tag"] == "R2-1"
            )
            self.assertEqual(recovered["source"]["bbox"], expected_box)
            self.assertEqual(
                {c["tag"] for c in result["callouts"]}, {"R1-1", "R2-1"}
            )
            self.assertEqual(result["nameplate_locations"][0]["tag"], "NP1")
            cached = refine_outline_locations(
                outline,
                report,
                cache_dir=Path(temp) / "cache",
                recognize=lambda _: self.fail("cache was ignored"),
            )
            self.assertEqual(result, cached)
            cancel = threading.Event()
            cancel.set()
            self.assertIsNone(
                refine_outline_locations(
                    outline,
                    report,
                    cache_dir=Path(temp) / "cache",
                    cancel_event=cancel,
                )
            )

    def test_equipment_sections_follow_moved_tables_and_separate_columns(self):
        items = []
        for x, y, title, device in [
            (600, 900, "CIRCUIT BREAKER (GCB)", "R2-1"),
            (1800, 1200, "GAS MONITORING SYSTEM", "8-MSM"),
        ]:
            items.extend(
                [
                    _item(title, x + 250, y - 40, 200),
                    _item("DEVICE", x, y),
                    _item("DESCRIPTION", x + 250, y),
                    _item("MANUFACTURER'S REF.", x + 600, y),
                    _item(device, x, y + 30),
                    _item("PILOT LIGHT", x + 100, y + 30, 150),
                    _item("ABB CL-100R", x + 590, y + 30, 150),
                ]
            )
        rows = parse_material_rows(items, scale=1)
        self.assertEqual(
            [r["equipment_section"]["text"] for r in rows],
            ["CIRCUIT BREAKER (GCB)", "GAS MONITORING SYSTEM"],
        )
        self.assertEqual(
            rows[0]["equipment_section"]["source"]["bbox"]["x0"], 850
        )


if __name__ == "__main__":
    unittest.main()
