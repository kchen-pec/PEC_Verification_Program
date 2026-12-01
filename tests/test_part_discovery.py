"""Evidence links must remain reviewable until a part and PDF are confirmed."""

from pathlib import Path
import tempfile
import unittest

import pymupdf

from comparison.part_discovery import (
    build_part_tree,
    confirm_part_link,
    confirm_part_pdf,
    parse_device_callouts,
    parse_nameplates,
    ready_parts,
    validate_layout_map,
)
from part_discovery_ui import node_matches_query


def _item(text, x, y, width=65):
    return {
        "text": text,
        "confidence": 0.98,
        "bbox": {"x0": x, "y0": y, "x1": x + width, "y1": y + 15},
    }


def _inputs():
    outline = {
        "path": "outline.pdf",
        "sha256": "outline-hash",
        "page": 12,
        "plates": [
            {
                "tag": "NP1",
                "text": "ANNUNCIATOR 30-T018P8",
                "source": {"page": 12, "bbox": {}},
            },
            {
                "tag": "NP2",
                "text": "HMI GAS MONITORING",
                "source": {"page": 12, "bbox": {}},
            },
        ],
    }
    material = {
        "results": [
            {
                "status": "MATCH",
                "material": {
                    "device": "30-T018P8",
                    "description": "ANNUNCIATOR",
                    "manufacturer_info": "SEL-2411A1A3",
                    "source": {"page": 1},
                },
                "bom": {
                    "item": "77",
                    "part_number": "W-100",
                    "manufacturer_info": "SEL - 2411A1A3",
                    "description": "ANNUNCIATOR",
                    "location": "NP1",
                    "page": 1,
                },
            }
        ],
        "material_list": {"sha256": "material-hash"},
        "actual_bom": {"sha256": "bom-hash"},
    }
    layout = {
        "layout_instances": [
            {
                "instance_id": "MK.001/NP1",
                "device_tag": "NP1",
                "detail": "DETAIL A",
                "layout_source": {"page": 12},
            }
        ],
        "bindings": [
            {
                "instance_id": "MK.001/NP1",
                "bom": {"item_number": "30-T018P8"},
                "verified": True,
            }
        ],
    }
    return outline, material, layout


class PartDiscoveryTests(unittest.TestCase):

    def test_bom_report_is_not_accepted_as_a_layout_map(self):
        outline, material, _ = _inputs()
        with self.assertRaisesRegex(ValueError, "comparison report"):
            validate_layout_map(material)
        with self.assertRaisesRegex(ValueError, "comparison report"):
            build_part_tree(outline, material, layout_map=material)

    def test_layout_map_must_match_the_selected_outline_and_panel(self):
        outline, _, layout = _inputs()
        layout["layout_instances"][0]["panel_mark"] = "MK.001"
        self.assertIs(validate_layout_map(layout, outline=outline), layout)
        with self.assertRaisesRegex(ValueError, "No NP labels"):
            validate_layout_map(layout, outline={"plates": [{"tag": "NP99"}]})
        with self.assertRaisesRegex(ValueError, "No DXF details"):
            validate_layout_map(layout, valid_details={"DETAIL Z": {}})
        with self.assertRaisesRegex(ValueError, "MK.001.*MK.003"):
            validate_layout_map(layout, panel_marks={"MK.003"})

    def test_mixed_panel_map_uses_only_the_selected_panel(self):
        outline, material, layout = _inputs()
        layout["layout_instances"][0]["panel_mark"] = "MK.001"
        layout["layout_instances"].append(
            {
                "instance_id": "MK.003/NP1",
                "device_tag": "NP1",
                "detail": "DETAIL B",
                "panel_mark": "MK.003",
            }
        )
        layout["bindings"].append(
            {
                "instance_id": "MK.003/NP1",
                "bom": {"item_number": "30-T018P8"},
                "verified": True,
            }
        )
        tree = build_part_tree(
            outline, material, layout_map=layout, panel_marks={"MK.001"}
        )
        self.assertEqual(tree["nodes"][0]["detail"], "DETAIL A")

    def test_nameplate_legend_reading_uses_labels_not_page_rectangles(self):
        items = [
            _item("SWING PANEL DEVICE NAMEPLATES", 350, 90, 230),
            _item("ANNUNCIATOR", 220, 210),
            _item("30-T018P8", 230, 230),
            _item("NP1", 255, 265, 27),
            _item("HMI GAS MONITORING", 200, 315, 130),
            _item("NP2", 255, 354, 27),
            _item("NP2", 510, 950, 27),
        ]
        plates = parse_nameplates(items, page_number=12)
        self.assertEqual([plate["tag"] for plate in plates], ["NP1", "NP2"])
        self.assertEqual(plates[0]["text"], "ANNUNCIATOR 30-T018P8")
        self.assertEqual(plates[1]["text"], "HMI GAS MONITORING")
        self.assertEqual(plates[0]["source"]["page"], 12)

    def test_grouped_material_devices_include_unreadable_sibling_tags(self):
        outline, material, _ = _inputs()
        callouts = parse_device_callouts(
            [
                _item("G1-1", 100, 200),
                _item("R1-1", 130, 200),
                _item("G1-2 R1-2 R2-2", 160, 200),
                _item("NP7", 190, 200),
            ],
            page_number=12,
        )
        outline["callouts"] = callouts
        self.assertNotIn("NP7", {item["tag"] for item in callouts})
        for description, item in (
            ("LED:WHITE 130VAC/DC", "134"),
            ("PILOT LIGHT:RED 240VDC", "136"),
        ):
            material["results"].append(
                {
                    "status": "MATCH",
                    "material": {
                        "device": "R1-1, R1-2; R2-1, R2-2",
                        "description": description,
                        "manufacturer_info": "ABB CL-100R",
                        "source": {"page": 1},
                    },
                    "bom": {
                        "item": item,
                        "part_number": f"W-{item}",
                        "manufacturer_info": "ABB - CL-100R",
                    },
                }
            )
        material["results"].append(
            {
                "status": "MATCH",
                "material": {
                    "device": "G1-1, G1-2",
                    "description": "PILOT LIGHT:GREEN 240VDC",
                    "manufacturer_info": "ABB CL-100G",
                    "source": {"page": 1},
                },
                "bom": {
                    "item": "135",
                    "part_number": "W-135",
                    "manufacturer_info": "ABB - CL-100G",
                },
            }
        )
        tree = build_part_tree(outline, material)
        parts = [
            node
            for node in tree["nodes"]
            if node.get("kind") == "device_part"
            and node["display_tag"] != "30-T018P8"
        ]
        self.assertEqual(
            {node["display_tag"] for node in parts},
            {"G1-1", "G1-2", "R1-1", "R1-2", "R2-1", "R2-2"},
        )
        self.assertEqual(
            {node["candidates"][0]["bom"]["item"] for node in parts},
            {"134", "135", "136"},
        )
        self.assertEqual(
            {node["status"] for node in parts if node["display_tag"] == "R2-1"},
            {"LOCATION REVIEW"},
        )
        for node in parts:
            node["candidates"][0]["bom"]["location"] = "G1-1, R1-1, R2-1"
        matched = [node for node in parts if node_matches_query(node, "R2-1")]
        self.assertEqual(len(matched), 2)
        self.assertEqual({node["display_tag"] for node in matched}, {"R2-1"})

    def test_reviewed_binding_suggests_part_but_does_not_auto_approve(self):
        outline, material, layout = _inputs()
        tree = build_part_tree(outline, material, layout_map=layout)
        first, second = tree["nodes"][:2]
        self.assertEqual(first["detail"], "DETAIL A")
        self.assertEqual(
            first["candidates"][0]["material"]["device"], "30-T018P8"
        )
        self.assertFalse(first["part_link_confirmed"])
        self.assertEqual(second["status"], "PLACEMENT REVIEW")
        self.assertEqual(ready_parts(tree), [])

    def test_blank_manufacturer_does_not_create_unrelated_candidates(self):
        outline, material, _ = _inputs()
        material["results"][0]["material"].update(
            device="UNRELATED", description="ENCLOSURE", manufacturer_info=""
        )
        tree = build_part_tree(outline, material)
        self.assertEqual(tree["nodes"][0]["candidates"], [])

    def test_longer_device_variant_does_not_get_exact_code_score(self):
        outline, material, _ = _inputs()
        outline["plates"][0]["text"] = "DEVICE 30-T018P80"
        material["results"][0]["material"].update(
            description="ANNUNCIATOR", manufacturer_info=""
        )
        tree = build_part_tree(outline, material)
        self.assertEqual(tree["nodes"][0]["candidates"], [])

    def test_part_and_pdf_require_explicit_review_before_comparison(self):
        outline, material, layout = _inputs()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "SEL-2411A1A3.pdf"
            document = pymupdf.open()
            document.new_page()
            document.save(path)
            document.close()
            tree = build_part_tree(
                outline, material, layout_map=layout, pdf_paths=[path]
            )
            node = tree["nodes"][0]
            candidate = node["candidates"][0]
            self.assertTrue(candidate["pdf_candidates"])
            with self.assertRaises(ValueError):
                confirm_part_pdf(node, candidate, str(path), "1", "model shown")
            confirm_part_link(
                node,
                candidate,
                "DETAIL A",
                "NP1 legend and front elevation",
                valid_details=["DETAIL A"],
            )
            self.assertEqual(ready_parts(tree), [])
            confirm_part_pdf(
                node, candidate, str(path), "1", "SEL model on page 1"
            )
            self.assertEqual(node["status"], "READY TO COMPARE")
            self.assertEqual(
                ready_parts(tree)[0]["pdf"]["part_number"], "W-100"
            )

    def test_wrong_detail_and_unlisted_pdf_are_rejected(self):
        outline, material, layout = _inputs()
        tree = build_part_tree(outline, material, layout_map=layout)
        node = tree["nodes"][0]
        candidate = node["candidates"][0]
        with self.assertRaises(ValueError):
            confirm_part_link(
                node,
                candidate,
                "DETAIL X",
                "looks plausible",
                valid_details=["DETAIL A"],
            )
        confirm_part_link(node, candidate, "DETAIL A", "source page checked")
        with self.assertRaises(ValueError):
            confirm_part_pdf(
                node, candidate, "another.pdf", "1", "source page checked"
            )

if __name__ == "__main__":
    unittest.main()


class ZeroPaddedTagRangeTest(unittest.TestCase):
    def test_ranges_keep_zero_padding_like_location_tags(self):
        from comparison.material_bom import _tags
        from comparison.part_discovery import device_tags

        self.assertEqual(device_tags("CS01-CS03"), ["CS01", "CS02", "CS03"])
        self.assertIn("CS02", _tags("CS01-CS03"))
        self.assertIn("CS2", _tags("CS1-CS3"))


def test_device_tag_ranges_written_with_to():
    from comparison.part_discovery import device_tags

    assert device_tags("CS1 TO CS3") == ["CS1", "CS2", "CS3"]
    assert device_tags("N/A") == []
