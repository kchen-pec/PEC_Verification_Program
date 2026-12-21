"""Native DXF ingestion keeps identity, geometry, and dimension provenance."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf

from input.dxf import _dimension_entity, _first_number, extract_dxf
from grouping.details import extract_detail_measurements


class DxfExtractionTests(unittest.TestCase):

    def test_native_diameter_quantity_survives_detail_and_part_extraction(self):
        from input.part import extract_part

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "three-holes.dxf"
            document = ezdxf.new()
            document.units = 1
            model = document.modelspace()
            dimension = model.add_diameter_dim(
                center=(0, 0), radius=0.11, angle=45, text="<>\\P3 PLC'S"
            )
            dimension.render()
            model.add_circle((0, 0), radius=0.11)
            model.add_text(
                "DETAIL D", dxfattribs={"insert": (0, -1), "height": 0.2}
            )
            document.saveas(path)
            cad = extract_dxf(path)
            self.assertEqual(cad["dimensions"][0]["quantity"], 3)
            details = extract_detail_measurements(cad)
            self.assertEqual(
                details["details"]["DETAIL D"]["measurements"][0]["quantity"], 3
            )
            self.assertEqual(
                extract_part(path, "three-holes")["measurements"][0][
                    "quantity"
                ],
                3,
            )

    def test_display_number_ignores_dxf_diameter_escape_and_quantities(self):
        self.assertEqual(_first_number(r"\U+22050.44"), 0.44)
        self.assertEqual(_first_number("Ø0.44\n4 HOLES"), 0.44)
        self.assertIsNone(_first_number("3 PLC'S"))
        self.assertEqual(_first_number("3X Ø0.22"), 0.22)

    def test_decimal_comma_is_not_dropped_from_dimension_value(self):
        self.assertEqual(_first_number("0,14"), 0.14)
        self.assertEqual(_first_number("1,234.50"), 1234.5)

    def test_engineering_markers_are_not_confused_with_profile_identifiers(self):
        self.assertEqual(_first_number('R0.50'), .5)
        self.assertEqual(_first_number('%%c0.44'), .44)
        self.assertEqual(_first_number('DIA0.44'), .44)
        self.assertEqual(_first_number('P4000\n53.25'), 53.25)
        self.assertIsNone(_first_number('BAR0.50'))

    def test_unreadable_dimension_placeholder_uses_unverified_native_value(
        self,
    ):
        document = ezdxf.new("R2010", setup=True)
        dimension = document.modelspace().add_diameter_dim(
            center=(0, 0),
            mpoint=(0.07, 0),
            radius=0.07,
            location=(1, 1),
            text="<>",
            dimstyle="Standard",
        )
        dimension.render()
        with patch("input.dxf._dimension_display_value", return_value="<>"):
            result = _dimension_entity(dimension.dimension, "Model", "inch")
        self.assertAlmostEqual(result["display_numeric_value"], 0.14)
        self.assertEqual(result["display_value"], "Ø0.14")
        self.assertTrue(result["display_numeric_inferred"])
        self.assertIsNone(result["display_matches_calculated"])
        self.assertFalse(result["verified"])

    def make_drawing(self, directory, *, units=1):
        path = Path(directory) / "panel.dxf"
        document = ezdxf.new("R2010", setup=True)
        document.units = units
        document.dimstyles.get("EZDXF").dxf.dimdsep = ord(".")
        document.dimstyles.get("EZDXF").dxf.dimlfac = 1.0
        document.layers.add("DEVICE")
        block = document.blocks.new("PUSHBUTTON")
        block.add_circle((0, 0), radius=0.44, dxfattribs={"layer": "DEVICE"})
        block.add_attdef("DEVICE_TAG", (0, 1))
        block.add_attdef("PART_NUMBER", (0, 2))
        model = document.modelspace()
        reference = model.add_blockref(
            "PUSHBUTTON", (10, 20), dxfattribs={"layer": "DEVICE"}
        )
        reference.add_auto_attribs(
            {"DEVICE_TAG": "NP10", "PART_NUMBER": "74201E"}
        )
        model.add_circle((10, 20), radius=0.44, dxfattribs={"layer": "CUTOUT"})
        model.add_line((0, 0), (2, 0), dxfattribs={"layer": "DIMENSION"})
        model.add_mtext(
            "DETAIL D", dxfattribs={"insert": (5, 5), "char_height": 0.25}
        )
        model.add_mtext(
            "4-40 UNC - 2B\n2 HOLES",
            dxfattribs={"insert": (5, 6), "char_height": 0.25},
        )
        model.add_mtext(
            "Ø0.253\n3 HOLES TYP",
            dxfattribs={"insert": (5, 7), "char_height": 0.25},
        )
        model.add_linear_dim(
            base=(0, 2), p1=(0, 0), p2=(2, 0), dimstyle="EZDXF"
        ).render()
        scaled = model.add_linear_dim(
            base=(0, 3),
            p1=(0, 0),
            p2=(2, 0),
            dimstyle="EZDXF",
            override={"dimlfac": 0.5},
        )
        scaled.dimension.dxf.text = "1.00"
        scaled.render()
        ordinate_x = model.add_ordinate_x_dim(
            feature_location=(7, 0),
            offset=(0, 1),
            origin=(0, 0),
            dimstyle="EZDXF",
        )
        ordinate_x.dimension.dxf.text = "7.00"
        ordinate_x.render()
        ordinate_y = model.add_ordinate_y_dim(
            feature_location=(0, 3.1875),
            offset=(1, 0),
            origin=(0, 0),
            dimstyle="EZDXF",
        )
        ordinate_y.dimension.dxf.text = "3.19"
        ordinate_y.render()
        document.saveas(path)
        return path

    def test_extracts_native_entities_and_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            result = extract_dxf(self.make_drawing(directory))
        self.assertEqual(result["units"]["name"], "inch")
        self.assertTrue(result["units"]["verified"])
        model = next(
            layout for layout in result["layouts"] if layout["name"] == "Model"
        )
        self.assertEqual(model["dimensions"][0]["measurement"], 2.0)
        self.assertEqual(model["dimensions"][1]["measurement"], 1.0)
        self.assertEqual(
            model["dimensions"][1]["measurement_scale_factor"], 0.5
        )
        self.assertEqual(model["dimensions"][0]["unit"], "inch")
        self.assertFalse(model["dimensions"][0]["verified"])
        self.assertIsNotNone(model["dimensions"][0]["source"]["handle"])
        candidate = result["component_candidates"][0]
        self.assertEqual(candidate["attributes"]["DEVICE_TAG"], "NP10")
        self.assertEqual(candidate["attributes"]["PART_NUMBER"], "74201E")
        definition = next(
            block for block in result["blocks"] if block["name"] == "PUSHBUTTON"
        )
        self.assertEqual(definition["geometry"][0]["radius"], 0.44)
        structured = result["measurements"][0]
        self.assertEqual(structured["value"], 2.0)
        self.assertIsNone(structured["category"])
        self.assertFalse(structured["verified"])
        self.assertEqual(structured["source"]["type"], "DXF")
        ordinates = [
            item
            for item in result["dimensions"]
            if item["category"] == "ordinate"
        ]
        self.assertEqual(
            [item["ordinate_axis"] for item in ordinates], ["x", "y"]
        )
        self.assertEqual(
            [item["calculated_value"] for item in ordinates], [7.0, 3.1875]
        )
        self.assertEqual(
            [item["display_value"] for item in ordinates], ["7.00", "3.19"]
        )
        self.assertTrue(
            all(item["display_matches_calculated"] for item in ordinates)
        )
        self.assertTrue(all(item["verified"] for item in ordinates))
        self.assertEqual(result["unresolved_dimensions"], [])
        self.assertEqual(result["thread_callouts"][0]["thread"], "4-40 UNC-2B")
        self.assertEqual(result["thread_callouts"][0]["quantity"], 2)
        self.assertEqual(result["hole_callouts"][0]["display_value"], "0.253")
        self.assertEqual(result["hole_callouts"][0]["value"], 0.253)
        self.assertEqual(result["hole_callouts"][0]["unit"], "inch")
        self.assertTrue(result["hole_callouts"][0]["verified"])
        self.assertEqual(result["hole_callouts"][0]["quantity"], 3)
        self.assertTrue(result["hole_callouts"][0]["typical"])

    def test_handle_map_creates_detailed_verified_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_drawing(directory)
            initial = extract_dxf(path)
            model = next(
                layout
                for layout in initial["layouts"]
                if layout["name"] == "Model"
            )
            dimension_handle = model["dimensions"][0]["source"]["handle"]
            circle_handle = next(
                item
                for item in model["geometry"]
                if item["entity_type"] == "CIRCLE"
            )["source"]["handle"]
            mapping = {
                "schema_version": 1,
                "measurements": [
                    {
                        "handle": dimension_handle,
                        "value_from": "measurement",
                        "category": "hole_spacing",
                        "feature": "hole_1_to_hole_2",
                        "quantity": 1,
                        "detail": "DETAIL A",
                        "verified": True,
                    },
                    {
                        "handle": circle_handle,
                        "value_from": "diameter",
                        "category": "mounting_hole_diameter",
                        "feature": "mounting_holes",
                        "quantity": 3,
                        "detail": "DETAIL A",
                        "verified": True,
                    },
                ],
            }
            result = extract_dxf(path, measurement_map=mapping)
        by_feature = {item["feature"]: item for item in result["measurements"]}
        self.assertEqual(by_feature["hole_1_to_hole_2"]["value"], 2.0)
        holes = by_feature["mounting_holes"]
        self.assertEqual(holes["value"], 0.88)
        self.assertEqual(holes["quantity"], 3)
        self.assertEqual(holes["detail"], "DETAIL A")
        self.assertTrue(holes["verified"])
        self.assertEqual(holes["source"]["handle"], circle_handle)

    def test_mapping_rejects_unknown_handle_and_unverified_units(self):
        base = {
            "schema_version": 1,
            "measurements": [
                {
                    "handle": "NOT-THERE",
                    "value_from": "diameter",
                    "category": "mounting_hole_diameter",
                    "feature": "holes",
                    "quantity": 1,
                    "detail": "DETAIL A",
                    "verified": True,
                }
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "missing or ambiguous"):
                extract_dxf(self.make_drawing(directory), measurement_map=base)
        with tempfile.TemporaryDirectory() as directory:
            path = self.make_drawing(directory, units=0)
            initial = extract_dxf(path)
            handle = next(
                layout
                for layout in initial["layouts"]
                if layout["name"] == "Model"
            )["dimensions"][0]["source"]["handle"]
            base["measurements"][0].update(
                handle=handle, value_from="measurement"
            )
            with self.assertRaisesRegex(ValueError, "units are set"):
                extract_dxf(path, measurement_map=base)

    def test_unitless_drawing_requires_review(self):
        with tempfile.TemporaryDirectory() as directory:
            result = extract_dxf(self.make_drawing(directory, units=0))
        self.assertFalse(result["units"]["verified"])
        self.assertIsNone(
            next(
                layout
                for layout in result["layouts"]
                if layout["name"] == "Model"
            )["dimensions"][0]["unit"]
        )
        self.assertTrue(any("unitless" in issue for issue in result["issues"]))

    def test_focused_output_contains_only_detail_views(self):
        with tempfile.TemporaryDirectory() as directory:
            focused = extract_detail_measurements(
                extract_dxf(self.make_drawing(directory))
            )
        self.assertEqual(list(focused["details"]), ["DETAIL D"])
        self.assertEqual(focused["purpose"], "panel_detail_measurements")
        self.assertNotIn("layouts", focused)
        detail = focused["details"]["DETAIL D"]
        self.assertIn("extraction_region", detail)
        self.assertIn("screenshot_region", detail)
        self.assertNotEqual(
            detail["screenshot_region"], detail["extraction_region"]
        )
        screenshot = detail["screenshot_region"]
        self.assertLess(screenshot["x0"], screenshot["x1"])
        self.assertLess(screenshot["y0"], screenshot["y1"])
        self.assertLessEqual(screenshot["y0"], detail["label_point"]["y"])
        measurements = focused["details"]["DETAIL D"]["measurements"]
        self.assertTrue(
            all(
                "feature" in item and item["feature"] is None
                for item in measurements
            )
        )

    def test_focused_output_preserves_repeated_measurements(self):
        cad_result = {
            "source": {"cad_file": "panel.dxf", "format": "DXF"},
            "units": {"name": "inch", "verified": True},
            "drawing_views": [
                {
                    "name": "DETAIL A",
                    "kind": "detail",
                    "bbox": {},
                    "layout": "Model",
                    "label_point": {"x": 0, "y": 0},
                    "source": {"handle": "TITLE"},
                }
            ],
            "layouts": [
                {
                    "name": "Model",
                    "geometry": [],
                    "texts": [
                        {
                            "source": {"handle": "TITLE"},
                            "visual_bbox": {"x0": 0, "y0": 0, "x1": 2, "y1": 1},
                        }
                    ],
                }
            ],
            "dimensions": [
                {
                    "category": "linear",
                    "display_numeric_value": 0.47,
                    "display_value": "0.47",
                    "calculated_value": 0.4724,
                    "display_matches_calculated": True,
                    "unit": "inch",
                    "verified": True,
                    "view": "DETAIL A",
                    "source": {"handle": handle},
                }
                for handle in ("A1", "A2")
            ],
            "unresolved_dimensions": [],
            "hole_callouts": [],
            "thread_callouts": [],
        }
        focused = extract_detail_measurements(cad_result)
        measurements = focused["details"]["DETAIL A"]["measurements"]
        self.assertEqual([item["value"] for item in measurements], [0.47, 0.47])
        self.assertEqual(
            [item["source"]["handle"] for item in measurements], ["A1", "A2"]
        )

    def test_rejects_dwg_and_other_files(self):
        with self.assertRaisesRegex(ValueError, "convert it to DXF"):
            extract_dxf("drawing.dwg")
        with self.assertRaisesRegex(ValueError, "requires a .dxf"):
            extract_dxf("drawing.pdf")


if __name__ == "__main__":
    unittest.main()


class DxfFractionTextTests(unittest.TestCase):
    def test_fractional_dimension_text_reads_its_real_value(self):
        from input.dxf import _display_matches, normalize_dxf_text

        doc = ezdxf.new()
        stacked = doc.modelspace().add_mtext(normalize_dxf_text(r"2\S1/4;"))
        self.assertEqual(_first_number(stacked.plain_text()), 2.25)
        self.assertEqual(_first_number("1/2"), 0.5)
        self.assertEqual(_first_number("2-1/4"), 2.25)
        self.assertEqual(_first_number("4X 1/4"), 0.25)
        self.assertIsNone(_first_number("1/0"))
        self.assertTrue(_display_matches("1/2", 0.5, 0.5))
        self.assertFalse(_display_matches("1/2", 0.5, 1.0))


class LegacyParsingTests(unittest.TestCase):
    def test_zero_denominator_and_size_decimals_are_not_values(self):
        from parsing.dimensions import extract_quantity, extract_value

        self.assertIsNone(extract_value("3/0"))
        self.assertEqual(extract_quantity("1.25 X 2.00"), 1)
        self.assertEqual(extract_quantity("M6X1.0"), 1)
        self.assertEqual(extract_quantity("4X Ø.88"), 4)
        self.assertEqual(extract_quantity("Ø1/4 X .50 DP"), 1)
        self.assertEqual(extract_quantity("3/8 X 1/2 SLOT"), 1)
        # OCR spacing and the U+2044 fraction slash are still fractions.
        self.assertEqual(extract_quantity("1 / 4 X .50 DP"), 1)
        self.assertEqual(extract_quantity("Ø1/ 4 X .50 DP"), 1)
        self.assertEqual(extract_quantity("Ø1⁄4 X .50 DP"), 1)
        self.assertEqual(extract_value("Ø1⁄4 X .50 DP"), 0.25)
        self.assertEqual(extract_quantity("4 X Ø.88"), 4)
        # Thread sizes: the pitch after the dash is not a count.
        self.assertEqual(extract_quantity("10-32 X 3/8 DP"), 1)
        self.assertEqual(extract_quantity("1/4-20 X 4 PL"), 4)
        self.assertEqual(extract_quantity("#10-32 4X"), 4)
        self.assertEqual(extract_quantity("Ø.25 THRU-4 PL"), 4)
        # A chamfer is a size at 45°, not a count; "4X 90°" still counts.
        self.assertEqual(extract_quantity("2 X 45°"), 1)
        self.assertEqual(extract_quantity("1 X 45 DEG CHAMFER"), 1)
        self.assertEqual(extract_quantity("4X 90°"), 4)

    def test_mixed_fractions_and_stated_units(self):
        from parsing.dimensions import extract_value, stated_unit
        from pipeline.processor import extract_dimensions_from_ocr

        cases = {
            '1 1/2"': (1.5, "inch"),
            "Ø 1/2": (0.5, None),
            "Ø1 1/2": (1.5, None),
            "Ø12.5mm": (12.5, "mm"),
            "1-3/16": (1.1875, None),
            "Ø.88": (0.88, None),
        }
        for text, (value, unit) in cases.items():
            with self.subTest(text=text):
                self.assertAlmostEqual(extract_value(text), value)
                self.assertEqual(stated_unit(text), unit)
        [measurement] = extract_dimensions_from_ocr(
            [{"text": "Ø12.5mm", "confidence": 0.9, "bbox": None}]
        )
        self.assertEqual((measurement["value"], measurement["unit"]), (12.5, "mm"))


class InchCalloutRegressionTests(unittest.TestCase):
    """Audit fixes: wrong inch callouts must never come out as verified."""

    def _callouts(self, text, mtext=False):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "callout.dxf"
            document = ezdxf.new()
            document.units = 1
            model = document.modelspace()
            if mtext:
                model.add_mtext(text, dxfattribs={"insert": (0, 0)})
            else:
                model.add_text(text, dxfattribs={"insert": (0, 0), "height": 0.1})
            document.saveas(path)
            return extract_dxf(path)["hole_callouts"]

    def test_leading_dot_display_keeps_its_decimal_precision(self):
        from input.dxf import _display_matches

        self.assertFalse(_display_matches(".188", 0.188, 0.5))
        self.assertFalse(_display_matches("2X Ø.250", 0.25, 0.7))
        self.assertTrue(_display_matches(".188", 0.188, 0.1884))

    def test_space_separated_mixed_fractions_read_whole_value(self):
        hole = self._callouts(r"4X %%C2\S1/4; THRU", mtext=True)[0]
        self.assertEqual((hole["value"], hole["quantity"]), (2.25, 4))
        radius = self._callouts("R1 1/2")[0]
        self.assertEqual(radius["value"], 1.5)

    def test_zero_denominator_callout_is_skipped_not_fatal(self):
        self.assertEqual(self._callouts("%%C1/0"), [])

    def test_autocad_diameter_code_keeps_quantity(self):
        hole = self._callouts("4X %%C.25 THRU")[0]
        self.assertEqual((hole["value"], hole["quantity"]), (0.25, 4))
        self.assertFalse(hole["quantity_unresolved"])


def test_leading_count_before_value_is_not_the_value():
    from input.dxf import _first_number

    cases = {'2X%%C.188': 0.188, '4XR.25': 0.25, '4X.88': 0.88,
             '6X6': 6.0, 'M6X1.0': None, 'P4000': None}
    assert {text: _first_number(text) for text in cases} == cases


import pytest as _pytest


@_pytest.mark.parametrize("text,count", [
    ("4 PL", 4), ("(4X)", 4), ("4X", 4), ("4 PLCS", 4), ("2 PLACES", 2),
    ("4X Ø.25", 4), ("Ø.25", 1), ("4 HOLES", 4),
])
def test_count_after_the_value_is_read(text, count):
    from input.dxf import _quantity_from_callout
    assert _quantity_from_callout("Ø.250 " + text if "Ø" not in text else text) == count


@_pytest.mark.parametrize("text", ["Ø.250 TYP", "Ø.250 TYPICAL", "Ø.250 HOLES"])
def test_typ_without_a_count_is_unresolved(text):
    from input.dxf import _quantity_from_callout
    assert _quantity_from_callout(text) is None


def test_dimlfac_inch_print_on_mm_drawing_reports_inches():
    from input.dxf import _printed_unit
    assert _printed_unit("mm", 1 / 25.4) == "inch"
    assert _printed_unit("inch", 25.4) == "mm"
    assert _printed_unit("mm", 1.0) == "mm"
    assert _printed_unit("inch", 0.5) == "inch"
    assert _printed_unit("unitless", 1.0) is None
