"""Geometry-based DXF view ownership tests."""

import unittest

from grouping.ownership import assign_callout, assign_measurement, build_part_hierarchy


def region(name, x0, y0, x1, y1, *, kind="part"):
    return {
        "name": name,
        "kind": kind,
        "layout": "Model",
        "part_instance": name if kind == "part" else None,
        "bbox": {"x0": x0, "y0": y0, "x1": x1, "y1": y1},
    }


def measurement(points):
    names = (
        "defpoint",
        "defpoint2",
        "defpoint3",
        "defpoint4",
        "defpoint5",
        "text_midpoint",
    )
    return {
        "calculated_value": 1.0,
        "definition_points": {
            name: {"x": x, "y": y} for name, (x, y) in zip(names, points)
        },
        "source": {"layout": "Model", "handle": "A1"},
    }


class OwnershipTests(unittest.TestCase):

    def test_geometry_points_assign_one_view(self):
        regions = [
            region("MK.001", 0, 0, 10, 10),
            region("DETAIL A", 20, 0, 30, 10, kind="detail"),
        ]
        assigned = assign_measurement(
            measurement([(1, 1), (2, 2), (3, 3)]), regions
        )
        self.assertEqual(assigned["view"], "MK.001")
        self.assertEqual(assigned["part_instance"], "MK.001")
        self.assertEqual(assigned["assignment_status"], "ASSIGNED")

    def test_weak_or_ambiguous_ownership_stays_review(self):
        regions = [
            region("MK.001", 0, 0, 10, 10),
            region("DETAIL A", 8, 0, 18, 10, kind="detail"),
        ]
        assigned = assign_measurement(measurement([(9, 1), (9, 2)]), regions)
        self.assertIsNone(assigned["view"])
        self.assertEqual(assigned["assignment_status"], "REVIEW")
        self.assertTrue(assigned["assignment"]["ambiguous"])

    def test_auxiliary_view_is_not_claimed_by_part(self):
        regions = [
            region("MK.001", 0, 0, 10, 10),
            region("DETAIL A", 20, 0, 30, 10, kind="detail"),
        ]
        detail_measurement = assign_measurement(
            measurement([(21, 1), (22, 2)]), regions
        )
        parts = build_part_hierarchy(regions, [detail_measurement])
        self.assertIsNone(detail_measurement["part_instance"])
        self.assertEqual(parts[0]["views"][0]["measurements"], [])

    def test_callout_uses_explicitly_weaker_text_region_method(self):
        regions = [region("DETAIL A", 20, 0, 30, 10, kind="detail")]
        callout = {"anchor": {"x": 21, "y": 2}, "source": {"layout": "Model"}}
        assigned = assign_callout(callout, regions)
        self.assertEqual(assigned["view"], "DETAIL A")
        self.assertEqual(
            assigned["assignment"]["method"], "callout_text_region"
        )
        self.assertLess(assigned["assignment"]["confidence"], 1.0)

    def test_leader_geometry_assigns_callout_to_pointed_view(self):
        regions = [
            region("DETAIL A", 0, 0, 10, 10, kind="detail"),
            region("MACHINING 01", 0, 10, 10, 20, kind="machining"),
        ]
        callout = {"anchor": {"x": 2, "y": 12}, "source": {"layout": "Model"}}
        leader = {
            "vertices": [{"x": 2, "y": 8}, {"x": 2, "y": 12}],
            "source": {"layout": "Model", "handle": "B2"},
        }
        assigned = assign_callout(callout, regions, [leader])
        self.assertEqual(assigned["view"], "DETAIL A")
        self.assertEqual(assigned["assignment"]["method"], "leader_geometry")


if __name__ == "__main__":
    unittest.main()
