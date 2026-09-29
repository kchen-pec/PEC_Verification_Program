"""Assign measurements to drawing-view regions using their CAD geometry."""

from __future__ import annotations

import math


def _inside(point, bbox):
    return (
        bbox["x0"] <= point["x"] <= bbox["x1"]
        and bbox["y0"] <= point["y"] <= bbox["y1"]
    )


def dimension_points(measurement):
    definitions = measurement.get("definition_points", {})
    return [
        definitions[key]
        for key in (
            "defpoint",
            "defpoint2",
            "defpoint3",
            "defpoint4",
            "defpoint5",
            "text_midpoint",
        )
        if definitions.get(key)
    ]


def score_measurement(measurement, region):
    points = dimension_points(measurement)
    if not points or measurement.get("source", {}).get("layout") != region.get(
        "layout"
    ):
        return 0.0
    return sum(_inside(point, region["bbox"]) for point in points) / len(points)


def assign_measurement(
    measurement, regions, minimum_score=0.5, ambiguity_margin=0.15
):
    scores = sorted(
        (
            (score_measurement(measurement, region), region)
            for region in regions
        ),
        key=lambda candidate: candidate[0],
        reverse=True,
    )
    positive = [(score, region) for score, region in scores if score > 0]
    candidates = [region["name"] for _, region in positive[:3]]
    score_map = {region["name"]: round(score, 4) for score, region in positive}
    best_score, best = scores[0] if scores else (0.0, None)
    second_score = scores[1][0] if len(scores) > 1 else 0.0
    ambiguous = (
        second_score > 0 and best_score - second_score < ambiguity_margin
    )
    assigned = (
        best is not None and best_score >= minimum_score and not ambiguous
    )
    result = dict(measurement)
    result.update(
        {
            "part_instance": best.get("part_instance") if assigned else None,
            "view": best["name"] if assigned else None,
            "assignment_status": "ASSIGNED" if assigned else "REVIEW",
            "candidate_views": candidates,
            "assignment": {
                "method": "dimension_geometry",
                "confidence": round(best_score, 4),
                "ambiguous": ambiguous,
                "scores": score_map,
            },
        }
    )
    return result


def assign_measurements(measurements, regions):
    return [
        assign_measurement(measurement, regions) for measurement in measurements
    ]


def _distance(a, b):
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])


def assign_callout(callout, regions, leaders=()):
    anchor = callout.get("anchor")
    connected = (
        [
            leader
            for leader in leaders
            if leader.get("source", {}).get("layout")
            == callout.get("source", {}).get("layout")
            and leader.get("vertices")
            and min(_distance(anchor, vertex) for vertex in leader["vertices"])
            <= 0.25
        ]
        if anchor
        else []
    )
    leader_candidates = []
    for region in regions:
        if region.get("layout") != callout.get("source", {}).get("layout"):
            continue
        # DXF LEADER stores the arrowhead as its first vertex; later vertices
        # route the leader back toward the annotation text.
        if any(
            _inside(leader["vertices"][0], region["bbox"])
            for leader in connected
        ):
            leader_candidates.append(region)
    detail_candidates = [
        region for region in leader_candidates if region.get("kind") == "detail"
    ]
    if len(leader_candidates) == 1 or len(detail_candidates) == 1:
        best = (
            leader_candidates[0]
            if len(leader_candidates) == 1
            else detail_candidates[0]
        )
        confidence = 1.0 if len(leader_candidates) == 1 else 0.9
        result = dict(callout)
        result.update(
            {
                "part_instance": best.get("part_instance"),
                "view": best["name"],
                "assignment_status": "ASSIGNED",
                "candidate_views": [
                    region["name"] for region in leader_candidates
                ],
                "assignment": {
                    "method": "leader_geometry",
                    "confidence": confidence,
                    "ambiguous": False,
                    "leader_handles": [
                        leader["source"].get("handle") for leader in connected
                    ],
                },
            }
        )
        return result
    candidates = [
        region
        for region in regions
        if anchor
        and callout.get("source", {}).get("layout") == region.get("layout")
        and _inside(anchor, region["bbox"])
    ]
    assigned = len(candidates) == 1
    best = candidates[0] if assigned else None
    result = dict(callout)
    result.update(
        {
            "part_instance": best.get("part_instance") if best else None,
            "view": best["name"] if best else None,
            "assignment_status": "ASSIGNED" if assigned else "REVIEW",
            "candidate_views": [region["name"] for region in candidates],
            "assignment": {
                "method": "callout_text_region",
                "confidence": 0.6 if assigned else 0.0,
                "ambiguous": len(candidates) > 1,
            },
        }
    )
    return result


def assign_callouts(callouts, regions, leaders=()):
    return [assign_callout(callout, regions, leaders) for callout in callouts]


def build_part_hierarchy(regions, measurements):
    parts = []
    for region in regions:
        if region["kind"] != "part":
            continue
        parts.append(
            {
                "part_instance": region["part_instance"],
                "views": [
                    {
                        "view": region["name"],
                        "kind": "main",
                        "measurements": [
                            item
                            for item in measurements
                            if item.get("view") == region["name"]
                        ],
                    }
                ],
            }
        )
    return parts
