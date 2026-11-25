"""Focused DETAIL-view output for the panel-to-part verification workflow."""

from __future__ import annotations

import math
import re
from input.annotations import parse_annotations


def _entity_bbox(entity):
    if entity.get("visual_bbox"):
        return entity["visual_bbox"]
    kind = entity.get("entity_type")
    if kind == "LINE":
        points = [entity.get("start"), entity.get("end")]
    elif kind in {"CIRCLE", "ARC"} and entity.get("center"):
        center, radius = entity["center"], entity.get("radius", 0.0)
        return {
            "x0": center["x"] - radius,
            "y0": center["y"] - radius,
            "x1": center["x"] + radius,
            "y1": center["y"] + radius,
        }
    elif kind in {"LWPOLYLINE", "POLYLINE"}:
        points = entity.get("points", [])
    else:
        points = entity.get("vertices", [])
    points = [point for point in points if point]
    if not points:
        return None
    return {
        "x0": min(p["x"] for p in points),
        "y0": min(p["y"] for p in points),
        "x1": max(p["x"] for p in points),
        "y1": max(p["y"] for p in points),
    }


def _bbox_gap(left, right):
    dx = max(left["x0"] - right["x1"], right["x0"] - left["x1"], 0.0)
    dy = max(left["y0"] - right["y1"], right["y0"] - left["y1"], 0.0)
    return math.hypot(dx, dy)


def _merge_bboxes(boxes):
    return {
        "x0": min(b["x0"] for b in boxes),
        "y0": min(b["y0"] for b in boxes),
        "x1": max(b["x1"] for b in boxes),
        "y1": max(b["y1"] for b in boxes),
    }


def _geometry_regions(layout, max_gap=0.75):
    """Connected components built before any label or annotation assignment."""
    entities = [
        (entity, _entity_bbox(entity))
        for entity in layout.get("geometry", [])
        if entity.get("entity_type")
        in {
            "LINE",
            "ARC",
            "CIRCLE",
            "POLYLINE",
            "LWPOLYLINE",
            "SPLINE",
            "ELLIPSE",
        }
    ]
    entities = [(e, b) for e, b in entities if b]
    parents = list(range(len(entities)))

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    # Sweep on x to avoid comparing every pair on sparse sheets.
    active = []
    for i in sorted(range(len(entities)), key=lambda i: entities[i][1]["x0"]):
        box = entities[i][1]
        active = [
            j for j in active if entities[j][1]["x1"] + max_gap >= box["x0"]
        ]
        for j in active:
            if _bbox_gap(box, entities[j][1]) <= max_gap:
                parents[root(i)] = root(j)
        active.append(i)
    groups = {}
    for i, entity in enumerate(entities):
        groups.setdefault(root(i), []).append(entity)
    regions = []
    for members in groups.values():
        box = _merge_bboxes([b for _, b in members])
        # Isolated caption underlines are not view geometry.
        if min(box["x1"] - box["x0"], box["y1"] - box["y0"]) <= 0.2:
            continue
        regions.append({"bbox": box, "members": members, "labels": []})
    return regions


def _point_box(point):
    return {
        "x0": point["x"],
        "x1": point["x"],
        "y0": point["y"],
        "y1": point["y"],
    }


def _select_detail_views(detail_views, layouts):
    result = []
    used_names = set()
    for layout in layouts:
        regions = _geometry_regions(layout)
        records = {r["source"]["handle"]: r for r in layout.get("texts", [])}
        labels = [v for v in detail_views if v["layout"] == layout["name"]]
        unmatched = []
        for label in labels:
            record = records.get(label.get("source", {}).get("handle"), {})
            bounds = record.get("visual_bbox") or _point_box(
                label["label_point"]
            )
            ranked = []
            reach = max(3.0, 6 * (record.get("height") or 0.5))
            for i, region in enumerate(regions):
                gap = min(_bbox_gap(bounds, b) for _, b in region["members"])
                if gap > reach:
                    continue
                box = region["bbox"]
                area = (box["x1"] - box["x0"]) * (box["y1"] - box["y0"])
                # A nearby detached arrow must not outrank a substantial view
                # solely because its tip is slightly closer to the caption.
                score = gap - 0.15 * min(math.sqrt(area), 8.0)
                ranked.append((score, i))
            ranked.sort()
            if not ranked:
                unmatched.append(label)
                continue
            distance, index = ranked[0]
            regions[index]["labels"].append(label)
            if len(ranked) > 1 and abs(ranked[1][0] - distance) < 0.1:
                regions[index]["ambiguous"] = True
        # Preserve every label occurrence, including labels without geometry.
        regions.extend(
            {"bbox": None, "members": [], "labels": [v]} for v in unmatched
        )
        regions.sort(
            key=lambda r: (
                (r["bbox"]["x1"] - r["bbox"]["x0"])
                * (r["bbox"]["y1"] - r["bbox"]["y0"])
            )
            if r["bbox"]
            else float("inf")
        )
        for index, region in enumerate(regions):
            candidates = region["labels"]
            if not candidates:
                continue
            name = (
                candidates[0]["name"]
                if len(candidates) == 1
                else f"REGION {layout['name']} {index + 1}"
            )
            base_name = name
            suffix = 2
            while name in used_names:
                name = f"{base_name} [{suffix}]"
                suffix += 1
            used_names.add(name)
            view = dict(candidates[0], name=name)
            view.update(
                region_id=f"{layout['name']}:{index + 1}",
                candidate_labels=[v["name"] for v in candidates],
                label_sources=[v.get("source") for v in candidates],
                selection_ambiguous=len(candidates) != 1
                or region.get("ambiguous", False),
                annotation_records=[],
                _geometry_boxes=[b for _, b in region["members"]],
                _geometry_handles=[
                    e["source"]["handle"] for e, _ in region["members"]
                ],
                _cluster=region["bbox"],
            )
            label_boxes = [
                records[v["source"]["handle"]].get("visual_bbox")
                for v in candidates
            ]
            view["_label_boxes"] = [b for b in label_boxes if b]
            view["bbox"] = _merge_bboxes(
                ([region["bbox"]] if region["bbox"] else [])
                + view["_label_boxes"]
                or [_point_box(view["label_point"])]
            )
            result.append((view, region["bbox"]))
        local = [
            (v, b) for v, b in result if v["layout"] == layout["name"] and b
        ]
        label_handles = {v["source"]["handle"] for v in labels}
        # Leaders attach by arrow endpoint; their tail can own distant callout text.
        leader_tails = []
        for entity in layout.get("geometry", []):
            vertices = entity.get("vertices", [])
            if entity.get("entity_type") != "LEADER" or not vertices:
                continue
            matches = [
                (v, b)
                for v, b in local
                if _bbox_gap(_point_box(vertices[0]), b) <= 0.75
            ]
            if len(matches) == 1:
                view, _ = matches[0]
                view["_geometry_handles"].append(entity["source"]["handle"])
                bounds = _entity_bbox(entity)
                if bounds:
                    view.setdefault("_leader_boxes", []).append(bounds)
                leader_tails.append((view, _point_box(vertices[-1])))
        for record in layout.get("texts", []):
            bounds = record.get("visual_bbox")
            if not bounds or record["source"]["handle"] in label_handles:
                continue
            matches = []
            for view, box in local:
                gap = min(
                    [_bbox_gap(bounds, box)]
                    + [
                        _bbox_gap(bounds, tail)
                        for owner, tail in leader_tails
                        if owner is view
                    ]
                )
                if gap <= max(1.5, 2 * (record.get("height") or 0.5)):
                    matches.append((gap, view))
            matches.sort(key=lambda pair: pair[0])
            if matches:
                if (
                    len(matches) > 1
                    and abs(matches[0][0] - matches[1][0]) < 0.1
                ):
                    for _, view in matches:
                        view["selection_ambiguous"] = True
                else:
                    matches[0][1]["annotation_records"].append(record)
    return result


def _detail_screenshot_bbox(
    view, dimensions, hole_callouts, thread_callouts, layouts, margin=0.75
):
    cluster = view.get("_cluster") or view["bbox"]
    return _adaptive_cluster_bounds(
        view,
        cluster,
        dimensions,
        hole_callouts + thread_callouts,
        layouts,
        margin,
    )


def _adaptive_cluster_bounds(
    view, cluster, dimensions, callouts, layouts, margin
):
    """Grow from an immutable geometry seed, never from an expanded annotation."""
    boxes = (
        [cluster]
        + view.get("_label_boxes", [])
        + view.get("_leader_boxes", [])
        + [
            record["visual_bbox"]
            for record in view.get("annotation_records", [])
        ]
    )
    records = {
        item["source"]["handle"]: item
        for layout in layouts
        if layout["name"] == view["layout"]
        for item in layout["texts"]
    }
    label_record = records.get(view.get("source", {}).get("handle"), {})
    label = view.get("label_point")
    if label_record.get("visual_bbox"):
        boxes.append(label_record["visual_bbox"])
    elif label:
        boxes.append(
            {
                "x0": label["x"] - 1,
                "x1": label["x"] + 5,
                "y0": label["y"] - 1,
                "y1": label["y"] + 1,
            }
        )
    for item in dimensions:
        definitions = item.get("definition_points", {})
        # Extension-line origins identify the measured feature. A text anchor
        # outside the seed must not prevent inclusion of an attached dimension.
        category = item.get("category")
        keys = (
            ("defpoint", "defpoint4")
            if category in {"diameter", "radius"}
            else ("defpoint2", "defpoint3")
        )
        anchors = [definitions[key] for key in keys if definitions.get(key)]
        if not anchors or not all(
            _bbox_gap(
                cluster,
                {"x0": p["x"], "x1": p["x"], "y0": p["y"], "y1": p["y"]},
            )
            <= 0.75
            for p in anchors
        ):
            continue
        points = list(definitions.values())
        boxes.append(
            {
                "x0": min(p["x"] for p in points),
                "x1": max(p["x"] for p in points),
                "y0": min(p["y"] for p in points),
                "y1": max(p["y"] for p in points),
            }
        )
        if item.get("visual_bbox"):
            boxes.append(item["visual_bbox"])
    for item in callouts:
        record = records.get(item.get("source", {}).get("handle"), {})
        bounds = record.get("visual_bbox")
        if bounds:
            boxes.append(bounds)
    bounds = _merge_bboxes(boxes)
    return {
        "x0": bounds["x0"] - margin,
        "y0": bounds["y0"] - margin,
        "x1": bounds["x1"] + margin,
        "y1": bounds["y1"] + margin,
    }


def _measurement(item):
    return {
        "category": item["category"],
        "feature": "cutout"
        if re.search(
            r"\bCUTOUT\b",
            str(item.get("display_value", ""))
            + " "
            + str(item.get("text_override", "")),
            re.I,
        )
        else None,
        "value": item.get("display_numeric_value"),
        "quantity": item.get("quantity", 1),
        "quantity_unresolved": item.get("quantity_unresolved", False),
        "display_value": item["display_value"],
        "calculated_value": item["calculated_value"],
        "display_matches_calculated": item["display_matches_calculated"],
        "unit": item["unit"],
        "verified": item["verified"],
        "source": {"type": "DXF", "handle": item["source"]["handle"]},
    }


def _invalid_reason(item, view=None):
    if item.get('quantity_unresolved'):
        return 'hole/place quantity is missing or unreadable'
    value = item.get("display_numeric_value")
    if value is None:
        return "displayed numeric value could not be resolved"
    if value < 0:
        return "negative measurement"
    # The limit is 20 inch; unknown units keep the old inch assumption.
    mm_per_unit = {"inch": 25.4, "foot": 304.8, "mm": 1, "cm": 10, "m": 1000}
    size_mm = value * mm_per_unit.get(item.get("unit"), 25.4)
    if item.get("category") in {"diameter", "radius"} and size_mm > 508:
        return "diameter/radius exceeds expected detail range"
    return None


def _flagged_measurement(item, reason):
    result = _measurement(item)
    result["reason"] = reason
    return result


def _hole_callout(item):
    return {
        "category": item["category"],
        "value": item["value"],
        "display_value": item["display_value"],
        "unit": item["unit"],
        "quantity": item["quantity"],
        "quantity_unresolved": item.get('quantity_unresolved', False),
        "typical": item["typical"],
        "status": "RESOLVED" if item["verified"] else "REVIEW",
        "source": {"type": "DXF", "handle": item["source"]["handle"]},
    }


def _thread_callout(item):
    return {
        "thread": item["thread"],
        "quantity": item["quantity"],
        "quantity_unresolved": item.get('quantity_unresolved', False),
        "status": "RESOLVED" if item["verified"] else "REVIEW",
        "source": {"type": "DXF", "handle": item["source"]["handle"]},
    }


def extract_detail_measurements(cad_result):
    """Reduce full CAD evidence to independently reviewable DETAIL groups."""
    all_detail_views = [
        view
        for view in cad_result.get("drawing_views", [])
        if view["kind"] == "detail"
    ]
    selected = _select_detail_views(
        all_detail_views, cad_result.get("layouts", [])
    )
    detail_views = [view for view, _ in selected]
    details = {}
    clusters = {view["name"]: cluster for view, cluster in selected}
    owned = {view["name"]: [] for view in detail_views}
    for item in cad_result.get("dimensions", []):
        definitions = item.get("definition_points", {})
        keys = (
            ("defpoint", "defpoint4")
            if item.get("category") in {"diameter", "radius"}
            else ("defpoint2", "defpoint3")
        )
        anchors = [definitions[k] for k in keys if definitions.get(k)]
        matches = []
        for view in detail_views:
            cluster = clusters[view["name"]]
            if (
                not cluster
                or not anchors
                or item.get("source", {}).get("layout") != view.get("layout")
            ):
                continue
            if all(
                _bbox_gap(
                    cluster,
                    {"x0": p["x"], "x1": p["x"], "y0": p["y"], "y1": p["y"]},
                )
                <= 0.75
                for p in anchors
            ):
                matches.append(view["name"])
        if len(matches) == 1:
            owned[matches[0]].append(item)
        elif item.get("view") in owned and not clusters[item["view"]]:
            owned[item["view"]].append(item)
        elif len(matches) > 1:
            for view in detail_views:
                if view["name"] in matches:
                    view["selection_ambiguous"] = True
    for view in detail_views:
        name = view["name"]
        candidates = owned[name]
        annotation_handles = {
            record["source"]["handle"]
            for record in view.get("annotation_records", [])
        }

        def belongs(item):
            if clusters[name] is not None:
                return (
                    item.get("source", {}).get("handle") in annotation_handles
                )
            return item.get("view") == name

        raw_hole_callouts = [
            item
            for item in cad_result.get("hole_callouts", [])
            if belongs(item)
        ]
        raw_thread_callouts = [
            item
            for item in cad_result.get("thread_callouts", [])
            if belongs(item)
        ]
        dimensions = []
        invalid = []
        unverified = []
        for item in candidates:
            reason = _invalid_reason(item, view)
            if reason:
                invalid.append(_flagged_measurement(item, reason))
            elif not item.get("verified", False):
                unverified.append(
                    _flagged_measurement(
                        item, "display and calculated values are not verified"
                    )
                )
            else:
                dimensions.append(_measurement(item))
        unresolved = [
            item
            for item in cad_result.get("unresolved_dimensions", [])
            if item.get("view") == name
        ]
        if clusters[name] is None:
            unresolved.append(
                {
                    "category": "detail_selection",
                    "reason": "No nearby geometry region",
                    "verified": False,
                }
            )
        if view.get("selection_ambiguous"):
            unresolved.append(
                {
                    "category": "detail_selection",
                    "display_value": name,
                    "reason": "Multiple candidate labels or regions; geometry ownership requires review",
                    "verified": False,
                }
            )
        annotation_threads = []
        if not any(
            item.get("source", {}).get("layout") == view.get("layout")
            for item in cad_result.get("dimensions", [])
            + cad_result.get("unresolved_dimensions", [])
        ):
            unit = cad_result.get("units", {}).get("name")
            if unit == "unitless":
                unit = None
            parsed, annotation_threads, remaining = parse_annotations(
                view.get("annotation_records", []), unit
            )
            dimensions.extend(parsed)
            unverified.extend(parsed)
            unresolved.extend(remaining)
        hole_callouts = [_hole_callout(item) for item in raw_hole_callouts]
        thread_callouts = [
            _thread_callout(item) for item in raw_thread_callouts
        ]
        # The detail parser can associate a separate quantity text entity;
        # prefer that evidence over the single-line parser's default of one.
        parsed_thread_handles = {
            item["source"]["handle"] for item in annotation_threads
        }
        thread_callouts = [
            item
            for item in thread_callouts
            if item["source"]["handle"] not in parsed_thread_handles
        ]
        thread_callouts.extend(annotation_threads)
        screenshot_region = _detail_screenshot_bbox(
            view,
            candidates,
            raw_hole_callouts,
            raw_thread_callouts,
            cad_result.get("layouts", []),
        )
        has_requirements = bool(dimensions or hole_callouts or thread_callouts)
        details[name] = {
            "region_id": view["region_id"],
            "candidate_labels": view["candidate_labels"],
            "label_sources": view["label_sources"],
            "geometry_region": clusters[name],
            "label_point": view.get("label_point"),
            "region": view["bbox"],
            "extraction_region": view["bbox"],
            "screenshot_region": screenshot_region,
            "screenshot_text_handles": [
                source["handle"] for source in view["label_sources"]
            ]
            + [
                record["source"]["handle"]
                for record in view.get("annotation_records", [])
            ],
            "screenshot_entity_handles": list(
                dict.fromkeys(
                    view.get("_geometry_handles", [])
                    + [s["handle"] for s in view["label_sources"]]
                    + [
                        record["source"]["handle"]
                        for record in view.get("annotation_records", [])
                    ]
                    + [
                        item["source"]["handle"]
                        for item in candidates
                        + raw_hole_callouts
                        + raw_thread_callouts
                    ]
                )
            ),
            "label_source": view.get("source")
            if len(view["candidate_labels"]) == 1
            else None,
            "measurements": dimensions,
            "hole_callouts": hole_callouts,
            "thread_callouts": thread_callouts,
            "unresolved_dimensions": unresolved,
            "invalid_measurements": invalid,
            "unverified_measurements": unverified,
            "status": "REVIEW"
            if unresolved or invalid or unverified or not has_requirements
            else "EXTRACTED",
        }
    return {
        "schema_version": 1,
        "purpose": "panel_detail_measurements",
        "source": cad_result["source"],
        "units": cad_result["units"],
        "status": "REVIEW"
        if not details or any(d["status"] == "REVIEW" for d in details.values())
        else "EXTRACTED",
        "details": details,
        "notes": [
            "Only DETAIL views are included; MK and MACHINING views are excluded.",
            "Measurement feature names still require review before part comparison.",
        ],
    }
