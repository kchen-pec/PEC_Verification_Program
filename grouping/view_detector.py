"""Detect labelled DXF drawing views and infer conservative geometry regions."""

from __future__ import annotations

import math
import re

VIEW_LABEL = re.compile(
    r"^(MK\.\s*\d+|MACHINING\s+\S+|DETAIL\s+[A-Z0-9]+)$", re.I
)
PART_LABEL = re.compile(r"^MK\.\s*\d+$", re.I)


def _xy(point):
    return (point["x"], point["y"]) if point else None


def _geometry_points(entity):
    points = []
    for key in ("start", "end", "center", "location"):
        if entity.get(key):
            points.append(_xy(entity[key]))
    points.extend(_xy(point) for point in entity.get("points", []))
    points.extend(_xy(point) for point in entity.get("vertices", []))
    return [point for point in points if point is not None]


def _distance(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _bbox(points, padding):
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return {
        "x0": min(xs) - padding,
        "y0": min(ys) - padding,
        "x1": max(xs) + padding,
        "y1": max(ys) + padding,
    }


def detect_view_regions(layouts):
    """Find MK/MACHINING/DETAIL labels and form regions from nearby CAD geometry.

    Geometry points are seeded to their nearest label only to infer candidate
    region boundaries. Measurement ownership is performed separately from all
    dimension definition points and is never decided from label distance alone.
    """
    regions = []
    for layout in layouts:
        labels = []
        for item in layout["texts"]:
            name = " ".join(item["text"].strip().upper().split())
            if VIEW_LABEL.fullmatch(name) and item.get("insert"):
                labels.append(
                    (name.replace("MK. ", "MK."), _xy(item["insert"]), item)
                )
        if not labels:
            continue
        geometry_points = [
            point
            for entity in layout["geometry"]
            for point in _geometry_points(entity)
        ]
        clouds = {name: [anchor] for name, anchor, _ in labels}
        for point in geometry_points:
            nearest = min(labels, key=lambda label: _distance(point, label[1]))
            clouds[nearest[0]].append(point)
        all_points = geometry_points + [anchor for _, anchor, _ in labels]
        if all_points:
            span = max(
                max(point[0] for point in all_points)
                - min(point[0] for point in all_points),
                max(point[1] for point in all_points)
                - min(point[1] for point in all_points),
            )
            padding = max(span * 0.015, 0.01)
        else:
            padding = 0.01
        for name, anchor, item in labels:
            kind = (
                "part"
                if PART_LABEL.fullmatch(name)
                else ("detail" if name.startswith("DETAIL") else "machining")
            )
            regions.append(
                {
                    "name": name,
                    "kind": kind,
                    "layout": layout["name"],
                    "part_instance": name if kind == "part" else None,
                    "parent_part": None,
                    "bbox": _bbox(clouds[name], padding),
                    "label_point": {"x": anchor[0], "y": anchor[1]},
                    "region_source": "nearest_label_geometry_cluster",
                    "source": item["source"],
                }
            )
    return regions
