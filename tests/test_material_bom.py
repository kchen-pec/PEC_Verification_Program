"""Material-reference comparison must preserve uncertainty and source context."""

import unittest

from comparison.material_bom import compare_rows, parse_material_rows, read_material_list
from material_bom_ui import matching_result_indexes


def _material(device, manufacturer, description="CONTROL SWITCH"):
    return {
        "device": device,
        "description": description,
        "manufacturer_info": manufacturer,
        "confidence": 0.98,
        "source": {"page": 1, "region": "left", "bbox": {}},
    }


def _bom(item, location, manufacturer, description="CONTROL SWITCH"):
    return {
        "item": item,
        "location": location,
        "manufacturer_info": manufacturer,
        "description": description,
        "quantity": "1",
        "part_number": f"73-000-{item}",
        "page": 1,
    }


class MaterialBomTests(unittest.TestCase):

    def test_letter_and_digit_lookalikes_are_a_misread_not_a_conflict(self):
        for bom_model, drawing, expected in (
            ("VULCAN - OS1408-400B", "VULCAN - 0S1408-400B", "REVIEW"),
            ("HUBBELL - GFSG5262I", "HUBBELL - GFSG52621", "REVIEW"),
            ("VULCAN - OS1408-400B", "VULCAN - 0S1409-400B", "DIFFERENCE"),
        ):
            [result] = compare_rows(
                [_material("CH1", drawing, "STRIP HEATER")],
                [_bom("1", "CH1", bom_model, "STRIP HEATER")],
            )
            with self.subTest(drawing=drawing):
                self.assertEqual(result["status"], expected)

    def test_part_search_checks_both_documents_and_respects_issue_filter(self):
        thermostat = {
            "status": "MATCH",
            "material": _material("23", "STEGO 01170.9-00", "THERMOSTAT"),
            "bom": _bom("37", "23", "STEGO - 01170.9-00", "THERMOSTAT"),
        }
        thermostat["bom"]["part_number"] = "W-667-519"
        relay = {
            "status": "DIFFERENCE",
            "material": _material(
                "52Y", "HITACHI RXMB1 1RMK 000 874-AN", "RELAY"
            ),
            "bom": _bom("59", "52Y", "HITACHI - 1MRK000874-AN", "RELAY"),
        }
        results = [thermostat, relay]
        self.assertEqual(matching_result_indexes(results, "W667519"), [0])
        self.assertEqual(matching_result_indexes(results, "52y 1MRK"), [1])
        self.assertEqual(matching_result_indexes(results, "thermostat"), [0])
        self.assertEqual(
            matching_result_indexes(results, "W-667-519", issues_only=True), []
        )
        self.assertEqual(
            matching_result_indexes(results, "", issues_only=True), [1]
        )

    def test_scanned_rows_retain_device_model_and_box(self):
        def item(text, x, y):
            return {
                "text": text,
                "confidence": 0.99,
                "bbox": {"x0": x, "y0": y, "x1": x + 40, "y1": y + 12},
            }

        items = [
            item("DEVICE", 186, 229),
            item("DESCRIPTION", 542, 229),
            item("MANUFACTURER'S REF.", 977, 229),
            item("DEVICE", 1561, 226),
            item("DESCRIPTION", 1917, 226),
            item("MANUFACTURER'S REF.", 2352, 226),
        ]
        for number in range(10):
            y = 255 + 22 * number
            items.extend(
                (
                    item(f"FU{number + 1}", 200, y),
                    item("FUSE BLOCK", 280, y),
                    item("MERSEN USCC2", 925, y),
                )
            )
        items.extend(
            (
                item("01G3", 1550, 253),
                item("CONTROL SWITCH", 1655, 253),
                item("ELECTROSWITCH 74201E", 2302, 253),
            )
        )

        rows = parse_material_rows(items)

        self.assertEqual(len(rows), 11)
        self.assertEqual(rows[0]["device"], "FU1")
        self.assertEqual(rows[0]["manufacturer_info"], "MERSEN USCC2")
        self.assertEqual(rows[-1]["source"]["page"], 1)
        self.assertEqual(rows[-1]["source"]["region"], "table_2")

    def test_table_is_found_after_moving_it_across_the_page(self):
        def item(text, x, y):
            return {
                "text": text,
                "confidence": 0.99,
                "bbox": {"x0": x, "y0": y, "x1": x + 50, "y1": y + 16},
            }

        rows = parse_material_rows(
            [
                item("DEVICE", 600, 900),
                item("DESCRIPTION", 850, 900),
                item("MANUFACTURER'S REF.", 1200, 900),
                item("K1", 610, 930),
                item("RELAY", 675, 930),
                item("ABB NF22E-12", 1160, 930),
            ]
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["device"], "K1")
        self.assertEqual(rows[0]["manufacturer_info"], "ABB NF22E-12")

    def test_multiline_merged_device_cell_applies_to_each_part_row(self):
        def item(text, x, y, height=14):
            return {
                "text": text,
                "confidence": 0.99,
                "bbox": {"x0": x, "y0": y, "x1": x + 100, "y1": y + height},
            }

        rows = parse_material_rows(
            [
                item("DEVICE", 180, 200, 18),
                item("DESCRIPTION", 480, 200, 18),
                item("MANUFACTURER'S REF.", 950, 200, 18),
                item("R1-1, R1-2", 185, 238),
                item("R2-1, R2-2", 185, 252),
                item("LED:WHITE 130VAC/DC", 280, 235),
                item("ABB BA9S130", 930, 235),
                item("PILOT LIGHT:RED 240VDC", 280, 256),
                item("ABB CL-100R", 930, 256),
                item("52a, 52b", 185, 275),
                item("BREAKER AUXILIARY SWITCH", 280, 275),
                item("HITACHI", 930, 275),
            ]
        )
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            [row["device"] for row in rows[:2]],
            ["R1-1, R1-2; R2-1, R2-2"] * 2,
        )
        self.assertEqual(rows[2]["device"], "52a, 52b")

    def test_adjacent_device_rows_with_a_gap_stay_separate(self):
        def item(text, x, y):
            return {
                "text": text,
                "confidence": 0.99,
                "bbox": {"x0": x, "y0": y, "x1": x + 100, "y1": y + 14},
            }

        rows = parse_material_rows(
            [
                item("DEVICE", 180, 200),
                item("DESCRIPTION", 480, 200),
                item("MANUFACTURER'S REF.", 950, 200),
                item("77", 185, 240),
                item("COUNTER", 280, 240),
                item("TRUMETER P12-491BC", 930, 240),
                item("CAP", 185, 257),
                item("CAPACITOR", 280, 262),
                item("ABB CAP-1", 930, 262),
            ]
        )
        self.assertEqual([row["device"] for row in rows], ["77", "CAP"])

    def test_reader_ocr_scans_full_page(self):
        import tempfile
        from pathlib import Path
        import pymupdf

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "material.pdf"
            document = pymupdf.open()
            document.new_page(width=1000, height=1000)
            document.save(path)
            document.close()
            calls = []

            def recognize(image, region):
                calls.append((image.shape, region))

                def item(text, x):
                    return {
                        "text": text,
                        "confidence": 0.99,
                        "bbox": {"x0": x, "y0": 235, "x1": x + 70, "y1": 255},
                    }

                rows = [
                    item("DEVICE", 300),
                    item("DESCRIPTION", 700),
                    item("MANUFACTURER'S REF.", 1200),
                ]
                for row in rows:
                    row["bbox"]["y0"] = 200
                    row["bbox"]["y1"] = 220
                rows.extend(
                    (
                        item("K1", 310),
                        item("RELAY", 410),
                        item("ABB NF22E-12", 1150),
                    )
                )
                return rows

            result = read_material_list(
                path, cache_dir=Path(temporary) / "cache", recognize=recognize
            )
            self.assertEqual(calls, [((1500, 1500, 3), "page")])
            self.assertEqual(result["rows"][0]["device"], "K1")

    def test_exact_device_and_model_match(self):
        result = compare_rows(
            [_material("23", "STEGO 01170.9-00", "THERMOSTAT")],
            [_bom("37", "23", "STEGO - 01170.9-00", "THERMOSTAT")],
        )[0]
        self.assertEqual(result["status"], "MATCH")
        self.assertEqual(result["bom"]["item"], "37")

    def test_same_device_with_different_model_is_visible_difference(self):
        result = compare_rows(
            [_material("77", "TRUMETER P12-491BC", "COUNTER")],
            [_bom("67", "77, 77M", "TRUMETER - P12-4916", "COUNTER")],
        )[0]
        self.assertEqual(result["status"], "DIFFERENCE")
        self.assertEqual(result["bom"]["item"], "67")

    def test_matching_model_with_different_temperature_range_is_difference(
        self,
    ):
        result = compare_rows(
            [
                _material(
                    "23",
                    "STEGO 01170.9-00",
                    "THERMOSTAT, ADJUSTABLE 0 - 100 DEG. F",
                )
            ],
            [
                _bom(
                    "37",
                    "23",
                    "STEGO - 01170.9-00",
                    "THERMOSTAT, ADJUSTABLE, 120 VAC, +40F to +140F",
                )
            ],
        )[0]
        self.assertEqual(result["status"], "DIFFERENCE")
        self.assertIn("Temperature range", result["reason"])

    def test_temperature_range_survives_ocr_o_for_zero(self):
        result = compare_rows(
            [
                _material(
                    "23",
                    "STEGO 01170.9-00",
                    "THERMOSTAT, ADJUSTABLE 0 - 10O DEG. F",
                )
            ],
            [
                _bom(
                    "37",
                    "23",
                    "STEGO - 01170.9-00",
                    "THERMOSTAT, ADJUSTABLE, 120 VAC, +40F to +140F",
                )
            ],
        )[0]
        self.assertEqual(result["status"], "DIFFERENCE")

    def test_matching_fuse_model_with_different_voltage_is_review(self):
        result = compare_rows(
            [_material("FU7", "MERSEN ATDR3", "FUSE, 3A, 250V")],
            [
                _bom(
                    "124",
                    "FU7",
                    "MERSEN - ATDR3",
                    "FUSE, CLASS CC, 600VAC, 300VDC, 3A",
                )
            ],
        )[0]
        self.assertEqual(result["status"], "REVIEW")
        self.assertIn("voltage", result["reason"])

    def test_hitachi_internals_are_review_not_missing(self):
        result = compare_rows(
            [_material("KF81", "HITACHI", "GROUND SWITCH RELAY")], []
        )[0]
        self.assertEqual(result["status"], "REVIEW")
        self.assertIsNone(result["bom"])

    def test_unmatched_reference_is_not_found(self):
        result = compare_rows(
            [_material("DSW", "ACME 1234", "DOOR SWITCH")], []
        )[0]
        self.assertEqual(result["status"], "NOT FOUND")

    def test_variant_suffix_and_bom_description_reference_need_review(self):
        results = compare_rows(
            [
                _material("L1", "PLT SOLUTIONS PLTS-40084-9W", "LED LIGHT"),
                _material("69", "MCB-10", "PUSHBUTTON CONTACT"),
            ],
            [
                _bom("36", "L1", "PLT - PLTS-40084", "LED LIGHT"),
                _bom(
                    "132",
                    "69",
                    "ABB - 1SFA611610R1001",
                    "PUSHBUTTON, 1 NO CONTACT, TYPE MCB-10",
                ),
            ],
        )
        self.assertEqual(
            [result["status"] for result in results], ["REVIEW", "REVIEW"]
        )
        self.assertEqual(
            [result["bom"]["item"] for result in results], ["36", "132"]
        )

    def test_equally_plausible_bom_rows_remain_unassigned(self):
        result = compare_rows(
            [_material("52Y", "ABB RXZ 2", "CONTACT SOCKET")],
            [
                _bom("60", "52Y", "ABB - 5619 483-A", "CONTACT SOCKET"),
                _bom("61", "52Y", "ABB - 1MRK 002 136-A", "CONTACT SOCKET"),
            ],
        )[0]
        self.assertEqual(result["status"], "REVIEW")
        self.assertIsNone(result["bom"])
        self.assertEqual(set(result["bom_candidates"]), {"60", "61"})


if __name__ == "__main__":
    unittest.main()


def test_location_words_are_not_device_tags():
    from comparison.material_bom import _tags

    assert _tags('FRONT DOOR') == set()
    assert _tags('CS1 TO CS3') == {'CS1', 'CS2', 'CS3'}
    assert _tags('PB2 (PROVIDED BY OTHERS)') == {'PB2'}
