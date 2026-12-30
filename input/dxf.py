"""Native DXF extraction with source-preserving JSON output.

DXF entities are exported as evidence. They are not automatically treated as
verified part measurements or component identities.
"""

from __future__ import annotations

from collections import Counter
import math
from pathlib import Path
import re
from typing import Any

from grouping.ownership import assign_callouts, assign_measurements, build_part_hierarchy
from grouping.view_detector import detect_view_regions
from parsing.pdf_dimensions import numeric, parse_annotation

UNIT_NAMES = {
    0: "unitless",
    1: "inch",
    2: "foot",
    4: "mm",
    5: "cm",
    6: "m",
}

MEASUREMENT_CATEGORIES = {
    "mounting_hole_diameter",
    "hole_spacing",
    "cutout_dimension",
    "part_dimension",
}


DXF_TEXT_REPLACEMENTS = {
    r"\U+2205": "∅",
    r"\U+00B0": "°",
    r"\U+00B1": "±",
    # AutoCAD control codes; plain TEXT and DIMENSION overrides keep them raw.
    "%%C": "Ø",
    "%%D": "°",
    "%%P": "±",
}


def normalize_dxf_text(text):
    if not text:
        return text
    normalized = str(text)
    for encoded, decoded in DXF_TEXT_REPLACEMENTS.items():
        normalized = re.sub(
            re.escape(encoded), decoded, normalized, flags=re.IGNORECASE
        )
    # MTEXT stacked fractions (2\S1/4;) would otherwise flatten to "21/4".
    return re.sub(r"\\S(\d+)[/#](\d+);", r" \1/\2", normalized)


def _point(value: Any):
    if value is None:
        return None
    coordinates = list(value)
    while len(coordinates) < 3:
        coordinates.append(0.0)
    return {
        "x": float(coordinates[0]),
        "y": float(coordinates[1]),
        "z": float(coordinates[2]),
    }


def _dxf(entity, name, default=None):
    return entity.dxf.get(name, default)


def _source(entity, layout_name):
    return {
        "layout": layout_name,
        "handle": _dxf(entity, "handle"),
        "owner_handle": _dxf(entity, "owner"),
        "layer": _dxf(entity, "layer", "0"),
    }


def _preview_bounds(entity):
    from ezdxf import bbox

    try:
        if entity.dxftype() == 'LINE' and not _dxf(entity, 'thickness', 0):
            start, end = entity.dxf.start, entity.dxf.end
            if all(math.isfinite(value) for value in (start.x, start.y, end.x, end.y)):
                return {'x0': min(start.x, end.x), 'y0': min(start.y, end.y),
                        'x1': max(start.x, end.x), 'y1': max(start.y, end.y)}
        bounds = bbox.extents([entity])
        if bounds.has_data:
            return {
                "x0": bounds.extmin.x,
                "y0": bounds.extmin.y,
                "x1": bounds.extmax.x,
                "y1": bounds.extmax.y,
            }
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def _text_entity(entity, layout_name):
    kind = entity.dxftype()
    if kind == "TEXT":
        text = _dxf(entity, "text", "")
        insert = _point(_dxf(entity, "insert"))
        height = _dxf(entity, "height")
        rotation = _dxf(entity, "rotation", 0.0)
    else:
        normalized_entity = entity.copy()
        normalized_entity.dxf.text = normalize_dxf_text(entity.dxf.text)
        text = normalized_entity.plain_text()
        insert = _point(_dxf(entity, "insert"))
        height = _dxf(entity, "char_height")
        try:
            rotation = float(entity.get_rotation())
        except (AttributeError, TypeError, ValueError):
            rotation = _dxf(entity, "rotation", 0.0)
    return {
        "entity_type": kind,
        "text": normalize_dxf_text(text),
        "visual_bbox": _preview_bounds(entity),
        "insert": insert,
        "height": float(height) if height is not None else None,
        "rotation_degrees": float(rotation or 0.0),
        "source": _source(entity, layout_name),
    }


def _insert_entity(entity, layout_name):
    attributes = []
    for attribute in entity.attribs:
        attributes.append(
            {
                "tag": _dxf(attribute, "tag", ""),
                "value": _dxf(attribute, "text", ""),
                "insert": _point(_dxf(attribute, "insert")),
                "handle": _dxf(attribute, "handle"),
            }
        )
    return {
        "entity_type": "INSERT",
        "block_name": _dxf(entity, "name", ""),
        "insert": _point(_dxf(entity, "insert")),
        "scale": {
            "x": float(_dxf(entity, "xscale", 1.0)),
            "y": float(_dxf(entity, "yscale", 1.0)),
            "z": float(_dxf(entity, "zscale", 1.0)),
        },
        "rotation_degrees": float(_dxf(entity, "rotation", 0.0)),
        "attributes": attributes,
        "source": _source(entity, layout_name),
    }


def _printed_unit(unit, scale_factor):
    """Unit of the printed value: DIMLFAC of 25.4 or 1/25.4 converts it."""
    if unit == "unitless":
        return None
    if unit == "mm" and abs(scale_factor * 25.4 - 1) < 1e-6:
        return "inch"
    if unit == "inch" and abs(scale_factor - 25.4) < 1e-6:
        return "mm"
    return unit  # Other factors, such as 0.5, are drawing scale.


def _dimension_entity(entity, layout_name, unit):
    raw_dimtype = int(_dxf(entity, "dimtype", 0))
    base_dimtype = raw_dimtype & 15
    try:
        measurement_scale_factor = float(entity.override().get("dimlfac", 1.0))
    except (AttributeError, TypeError, ValueError):
        measurement_scale_factor = 1.0
    try:
        native_measurement = entity.get_measurement()
    except (AttributeError, TypeError, ValueError, ZeroDivisionError):
        native_measurement = None
    points = {}
    for name in (
        "defpoint",
        "defpoint2",
        "defpoint3",
        "defpoint4",
        "defpoint5",
        "text_midpoint",
    ):
        value = _dxf(entity, name)
        if value is not None:
            points[name] = _point(value)
    ordinate_axis = None
    calculated = None
    if base_dimtype == 6:
        # DXF group-code 70 bit 64 identifies an X ordinate. Without the bit,
        # the dimension is a Y ordinate. defpoint is the origin and defpoint2
        # is the measured feature location.
        ordinate_axis = "x" if raw_dimtype & 64 else "y"
        origin = points.get("defpoint")
        feature = points.get("defpoint2")
        if origin is not None and feature is not None:
            calculated = (
                abs(feature[ordinate_axis] - origin[ordinate_axis])
                * measurement_scale_factor
            )
    elif isinstance(native_measurement, (int, float)):
        calculated = float(native_measurement)
        if base_dimtype in {0, 1, 3, 4}:
            calculated *= measurement_scale_factor
    display_value = _dimension_display_value(entity)
    display_number = _first_number(display_value)
    display_number_inferred = False
    # Some CAD exporters keep the actual dimension number in the DIMENSION
    # entity while writing only the <> placeholder (or no text at all) into
    # the generated geometry block. If the rendered annotation has no number,
    # use the native calculated value as a comparison candidate, while keeping
    # the measurement unverified because the printed display could not be read.
    if (
        display_number is None
        and isinstance(calculated, (int, float))
        and (display_value is None or "<>" in display_value)
    ):
        display_number = calculated
        display_number_inferred = True
        if display_value is None or "<>" in display_value:
            prefix = (
                "Ø" if base_dimtype == 3 else "R" if base_dimtype == 4 else ""
            )
            display_value = f"{prefix}{calculated:.12g}"
    display_matches = (
        None
        if display_number_inferred
        else _display_matches(display_value, display_number, calculated)
    )
    if isinstance(native_measurement, (int, float)):
        serialized_native = float(native_measurement)
    elif native_measurement is None:
        serialized_native = None
    else:
        try:
            serialized_native = [float(value) for value in native_measurement]
        except (TypeError, ValueError):
            serialized_native = str(native_measurement)
    return {
        "entity_type": "DIMENSION",
        "dimension_type": base_dimtype,
        "dimension_flags": raw_dimtype,
        "ordinate_axis": ordinate_axis,
        "native_measurement": serialized_native,
        "measurement_scale_factor": measurement_scale_factor,
        "measurement": calculated,
        "display_value": display_value,
        "display_numeric_value": display_number,
        "quantity": _quantity_from_callout(display_value or "") or 1,
        "quantity_unresolved": _quantity_from_callout(display_value or "") is None,
        "display_numeric_inferred": display_number_inferred,
        "display_matches_calculated": display_matches,
        "unit": _printed_unit(unit, measurement_scale_factor),
        "text_override": _dxf(entity, "text", ""),
        "definition_points": points,
        "visual_bbox": _preview_bounds(entity),
        "verified": False,
        "status": "REVIEW",
        "source": _source(entity, layout_name),
    }


def _dimension_display_value(entity):
    try:
        block = entity.get_geometry_block()
    except (AttributeError, TypeError, ValueError):
        block = None
    if block is None:  # A dimension inside a block carries its own drawing.
        block = entity.virtual_entities()
    if block is not None:
        for item in block:
            if item.dxftype() == "MTEXT":
                item = item.copy()
                item.dxf.text = normalize_dxf_text(item.dxf.text)
                text = item.plain_text().strip()
            elif item.dxftype() == "TEXT":
                text = _dxf(item, "text", "").strip()
            else:
                continue
            if text:
                return normalize_dxf_text(text)
    override = str(_dxf(entity, "text", "")).strip()
    return None if override in {"", "<>"} else normalize_dxf_text(override)


def _first_number(text):
    if not text:
        return None
    normalized = normalize_dxf_text(text)
    # DXF dimension styles can render decimal commas. A lone comma followed
    # by one or two digits is decimal punctuation; other commas are grouping.
    if "," in normalized and "." not in normalized:
        normalized = re.sub(
            r"(?<=\d),(?=\d{1,2}(?:\D|$))", ".", normalized, count=1
        )
        normalized = normalized.replace(",", "")
    else:
        normalized = normalized.replace(",", "")
    for match in re.finditer(
        r"[-+]?(?:\d+[- ]\d+/\d+|\d+/\d+|\d+(?:\.\d*)?|\.\d+)", normalized
    ):
        # A leading count ("4XR.25", "4X.88") also introduces the value.
        marker = re.search(r'(?:(?:^|[^A-Z0-9_])(?:R|DIA(?:METER)?\.?|%%C)|(?:^|[^A-Z0-9_])\d+X(?:R|DIA(?:METER)?\.?|%%C)?)$',
                           normalized[:match.start()], re.I)
        if (match.start() and normalized[match.start() - 1].isascii()
                and normalized[match.start() - 1].isalnum() and not marker):
            continue  # Profile identifiers such as P4000 are not dimensions.
        suffix = normalized[match.end() :]
        # Counts such as "3 PLC'S", "4 HOLES", and "2X" are quantities,
        # not the displayed dimensional value.
        # "2X%%C.188" and "4XR.25" are counts too; only "6X6" (a size) is not.
        if not any(c in match.group() for c in './,') and re.match(
            r"\s*(?:PLC'?S?|PLACES?|HOLES?|X(?!\d))", suffix, re.IGNORECASE
        ):
            continue
        if "/" in match.group():
            try:
                return numeric(match.group())
            except (ZeroDivisionError, OverflowError):
                continue
        return float(match.group())
    return None


def _display_matches(text, displayed, calculated):
    if displayed is None or calculated is None:
        return None
    fraction = re.search(r"\d+/(\d+)", normalize_dxf_text(text) or "")
    if fraction and int(fraction.group(1)):
        # Fractional display is exact to half of its smallest step.
        return abs(calculated - displayed) <= 0.5 / int(fraction.group(1)) + 1e-10
    match = re.search(r"[.,](\d+)", text or "")  # Inch drawings print ".188".
    decimals = len(match.group(1)) if match else 0
    # CAD display precision permits a half-last-digit difference; binary
    # rounding of 2.125 must not reject an explicitly displayed 2.13.
    return abs(calculated - displayed) <= 0.5 * 10 ** (-decimals) + 1e-10


def _geometry_entity(entity, layout_name):
    kind = entity.dxftype()
    record = {
        "entity_type": kind,
        "source": _source(entity, layout_name),
        "visual_bbox": _preview_bounds(entity),
    }
    if kind == "LINE":
        record.update(
            start=_point(_dxf(entity, "start")), end=_point(_dxf(entity, "end"))
        )
    elif kind in {"CIRCLE", "ARC"}:
        record.update(
            center=_point(_dxf(entity, "center")),
            radius=float(_dxf(entity, "radius", 0.0)),
        )
        if kind == "ARC":
            record.update(
                start_angle_degrees=float(_dxf(entity, "start_angle", 0.0)),
                end_angle_degrees=float(_dxf(entity, "end_angle", 0.0)),
            )
    elif kind == "LWPOLYLINE":
        record.update(
            closed=bool(entity.closed),
            points=[
                {
                    "x": float(x),
                    "y": float(y),
                    "start_width": float(start),
                    "end_width": float(end),
                    "bulge": float(bulge),
                }
                for x, y, start, end, bulge in entity.get_points("xyseb")
            ],
        )
    elif kind == "POLYLINE":
        record.update(
            closed=bool(entity.is_closed),
            points=[_point(vertex.dxf.location) for vertex in entity.vertices],
        )
    elif kind == "POINT":
        record["location"] = _point(_dxf(entity, "location"))
    elif kind == "LEADER":
        record["vertices"] = [_point(vertex) for vertex in entity.vertices]
    return record


def _shown_notes(entity, inside=()):
    from ezdxf.entities import Leader

    if entity.dxf.get("invisible", 0):
        return  # Dynamic blocks hide their unused variants this way.
    kind = entity.dxftype()
    if kind in {"TEXT", "MTEXT", "DIMENSION", "LEADER"}:
        yield entity
    elif kind in {"MULTILEADER", "MLEADER"}:
        content = [
            part
            for part in entity.virtual_entities()
            if part.dxftype() in {"MTEXT", "INSERT"}
        ]
        for part in content:
            yield from _shown_notes(part, inside)
        for leader in entity.context.leaders if content else ():
            for line in leader.lines:
                if line.vertices:
                    # Ending at the note keeps the arrow tied to its own text.
                    pointer = Leader.new(
                        dxfattribs={"layer": _dxf(entity, "layer", "0")},
                        doc=entity.doc,
                    )
                    pointer.set_vertices(
                        [*line.vertices, content[0].dxf.insert]
                    )
                    yield pointer
    elif kind == "INSERT":
        name = _dxf(entity, "name", "").lower()
        if name in inside or entity.block() is None:
            return  # A damaged file can hold a block that contains itself.
        for insert in entity.multi_insert() if entity.mcount > 1 else [entity]:
            skipped = []
            for part in insert.virtual_entities(
                skipped_entity_callback=lambda item, _: skipped.append(item)
            ):
                yield from _shown_notes(part, (*inside, name))
            # ezdxf cannot stretch a multileader unevenly, only its parts.
            for part in skipped:
                if part.dxftype() in {"MULTILEADER", "MLEADER"}:
                    for note in _shown_notes(part, (*inside, name)):
                        note.transform(insert.matrix44())
                        yield note


def placed_notes(entity):
    """Yield the notes a multileader or inserted block shows on the sheet.

    They have no handle of their own, so each gets "<parent handle>/<number>".
    """
    if entity.dxftype() not in {"INSERT", "MULTILEADER", "MLEADER"}:
        return
    for number, note in enumerate(_shown_notes(entity), 1):
        note.dxf.handle = f"{_dxf(entity, 'handle')}/{number}"
        yield note


def _extract_space(space, layout_name, unit):
    records = {
        "texts": [],
        "block_references": [],
        "dimensions": [],
        "geometry": [],
        "other_entities": [],
    }
    counts = Counter()
    for entity in space:
        kind = entity.dxftype()
        counts[kind] += 1
        if kind in {"TEXT", "MTEXT"}:
            records["texts"].append(_text_entity(entity, layout_name))
        elif kind == "INSERT":
            records["block_references"].append(
                _insert_entity(entity, layout_name)
            )
        elif kind == "DIMENSION":
            records["dimensions"].append(
                _dimension_entity(entity, layout_name, unit)
            )
        elif kind in {
            "LINE",
            "CIRCLE",
            "ARC",
            "LWPOLYLINE",
            "POLYLINE",
            "SPLINE",
            "ELLIPSE",
            "POINT",
            "LEADER",
        }:
            records["geometry"].append(_geometry_entity(entity, layout_name))
        else:
            records["other_entities"].append(
                {"entity_type": kind, "source": _source(entity, layout_name)}
            )
        # A block definition is not a placement; only expand what is placed.
        for note in placed_notes(entity) if space.is_any_layout else ():
            if note.dxftype() == "DIMENSION":
                records["dimensions"].append(
                    _dimension_entity(note, layout_name, unit)
                )
            elif note.dxftype() == "LEADER":
                records["geometry"].append(_geometry_entity(note, layout_name))
            else:
                records["texts"].append(_text_entity(note, layout_name))
    return {
        "name": layout_name,
        "entity_counts": dict(sorted(counts.items())),
        **records,
    }


def _component_candidates(layouts):
    candidates = []
    for layout in layouts:
        for insert in layout["block_references"]:
            attributes = {
                attribute["tag"]: attribute["value"]
                for attribute in insert["attributes"]
            }
            candidates.append(
                {
                    "block_name": insert["block_name"],
                    "attributes": attributes,
                    "insert": insert["insert"],
                    "rotation_degrees": insert["rotation_degrees"],
                    "status": "REVIEW",
                    "identity_verified": False,
                    "source": insert["source"],
                }
            )
    return candidates


def _measurement_source(path, record):
    source = record["source"]
    return {
        "type": "DXF",
        "file": str(path),
        "layout": source["layout"],
        "handle": source["handle"],
        "layer": source["layer"],
        "entity_type": record["entity_type"],
    }


def _unmapped_dimension(path, dimension):
    value = dimension["measurement"]
    if not isinstance(value, (int, float)):
        value = None
    return {
        "category": None,
        "feature": None,
        "value": value,
        "unit": dimension["unit"],
        "quantity": 1,
        "detail": None,
        "verified": False,
        "source": _measurement_source(path, dimension),
    }


def _entity_index(layouts, blocks):
    index = {}
    for space in [*layouts, *blocks]:
        for record in [*space["dimensions"], *space["geometry"]]:
            handle = record["source"].get("handle")
            if handle:
                index.setdefault(handle.upper(), []).append(record)
    return index


def _mapped_value(record, value_from):
    kind = record["entity_type"]
    if kind == "DIMENSION" and value_from in (None, "measurement"):
        value = record["measurement"]
    elif kind == "CIRCLE" and value_from == "diameter":
        value = record["radius"] * 2
    elif kind == "CIRCLE" and value_from == "radius":
        value = record["radius"]
    else:
        raise ValueError(
            f"Unsupported value_from {value_from!r} for DXF entity {kind}; "
            "use measurement for DIMENSION or diameter/radius for CIRCLE"
        )
    if not isinstance(value, (int, float)):
        raise ValueError(
            "Mapped DXF entity does not contain one numeric measurement"
        )
    return value


def _structured_measurements(path, unit, layouts, blocks, measurement_map):
    measurements = [
        _unmapped_dimension(path, dimension)
        for layout in layouts
        for dimension in layout["dimensions"]
    ]
    if measurement_map is None:
        return measurements
    if measurement_map.get("schema_version") != 1:
        raise ValueError("DXF measurement map must have schema_version 1")
    mappings = measurement_map.get("measurements")
    if not isinstance(mappings, list) or not all(
        isinstance(item, dict) for item in mappings
    ):
        raise ValueError("DXF measurement map must contain a measurements list")
    index = _entity_index(layouts, blocks)
    mapped_handles = set()
    mapped = []
    for item in mappings:
        handle = str(item.get("handle", "")).strip().upper()
        if not handle or handle in mapped_handles:
            raise ValueError(
                "Every DXF measurement mapping needs a unique entity handle"
            )
        mapped_handles.add(handle)
        records = index.get(handle, [])
        if len(records) != 1:
            raise ValueError(f"DXF handle {handle} is missing or ambiguous")
        category = item.get("category")
        feature = item.get("feature")
        detail = item.get("detail")
        quantity = item.get("quantity", 1)
        verified = item.get("verified", False)
        if category not in MEASUREMENT_CATEGORIES:
            raise ValueError(
                f"Unsupported measurement category for DXF handle {handle}"
            )
        if not isinstance(feature, str) or not feature.strip():
            raise ValueError(f"DXF handle {handle} needs a feature name")
        if detail is not None and (
            not isinstance(detail, str) or not detail.strip()
        ):
            raise ValueError(
                f"DXF handle {handle} detail must be a nonempty string or null"
            )
        if type(quantity) is not int or quantity < 1:
            raise ValueError(
                f"DXF handle {handle} quantity must be a positive integer"
            )
        if type(verified) is not bool:
            raise ValueError(
                f"DXF handle {handle} verified must be true or false"
            )
        if verified and unit == "unitless":
            raise ValueError(
                f"DXF handle {handle} cannot be verified until drawing units are set"
            )
        record = records[0]
        mapped.append(
            {
                "category": category,
                "feature": feature.strip(),
                "value": _mapped_value(record, item.get("value_from")),
                "unit": None if unit == "unitless" else unit,
                "quantity": quantity,
                "detail": detail.strip() if detail else None,
                "verified": verified,
                "source": _measurement_source(path, record),
            }
        )
    # Mapped DIMENSION entities replace their unassigned candidates. Mapped
    # CIRCLE entities add measurements because circles are otherwise geometry.
    measurements = [
        item
        for item in measurements
        if str(item["source"].get("handle", "")).upper() not in mapped_handles
    ]
    return measurements + mapped


def _dimension_requirements(path, layouts):
    resolved = []
    unresolved = []
    names = {
        0: "linear",
        1: "aligned",
        2: "angular",
        3: "diameter",
        4: "radius",
        5: "angular_3_point",
        6: "ordinate",
    }
    for layout in layouts:
        for dimension in layout["dimensions"]:
            calculated = dimension["measurement"]
            requirement = {
                "category": names.get(dimension["dimension_type"], "dimension"),
                "display_value": dimension["display_value"],
                "quantity": dimension.get("quantity", 1),
                "quantity_unresolved": dimension.get("quantity_unresolved", False),
                "measurement_scale_factor": dimension.get("measurement_scale_factor", 1),
                "display_numeric_value": dimension["display_numeric_value"],
                "display_numeric_inferred": dimension[
                    "display_numeric_inferred"
                ],
                "calculated_value": calculated,
                "unit": dimension["unit"],
                "ordinate_axis": dimension["ordinate_axis"],
                "display_matches_calculated": dimension[
                    "display_matches_calculated"
                ],
                "definition_points": dimension["definition_points"],
                "visual_bbox": dimension.get("visual_bbox"),
                "status": "RESOLVED"
                if calculated is not None
                else "UNRESOLVED",
                "verified": bool(
                    calculated is not None
                    and not dimension["display_numeric_inferred"]
                    and dimension["unit"] is not None
                    and dimension["display_matches_calculated"] is True
                    and not dimension.get("quantity_unresolved")
                ),
                "source": _measurement_source(path, dimension),
            }
            (resolved if calculated is not None else unresolved).append(
                requirement
            )
    return resolved, unresolved


def _quantity_from_callout(text):
    counts = {int(m[1]) for m in re.finditer(
        r"(?<![\w.,/+-])([0-9]+)\s*(?:HOLES?|PL(?:C['\u2019]?S?)?|PLACES?)\b", text, re.I
    ) if not re.search(r'/\s*$', text[:m.start()])}
    # "4X .25", "4X M4", "4X #10-32" and "(4) 10-32".
    prefix = re.match(
        r'^\s*(?:(\d+)\s*[Xx\u00d7]|\((\d+)\))\s*(?=[\u00d8\u2205\u2300RM#\d.])',
        text,
    )
    if prefix:
        counts.add(int(prefix[1] or prefix[2]))
    # A count written after the value: "4X" or "(4X)".
    counts.update(int(m[1]) for m in re.finditer(
        r"(?<![\w.,/+-])\(?\s*([0-9]+)\s*[Xx\u00d7]\s*\)?\s*$", text
    ))
    if counts:
        return next(iter(counts)) if len(counts) == 1 and min(counts) > 0 else None
    # TYP and the count words say there are several but not how many.
    return None if re.search(r"\b(?:HOLES?|PL(?:C['\u2019]?S?)?|PLACES?|TYP(?:ICAL)?)\b", text, re.I) else 1


def _callout_number(text):
    try:
        return numeric(text)
    except (ZeroDivisionError, OverflowError):
        return None


# A thread inside a longer note ("DRILL & TAP 10-32 UNC-2B THRU").
_THREAD_IN_NOTE = re.compile(
    r"(?<![\w/.])((?:\d+-\d+/\d+|#\s*\d+|\d+/\d+|\d+)\s*-\s*\d+\s*"
    r"(?:UNC|UNF|UNEF|NPTF?)(?![A-Z])(?:\s*-?\s*[123][AB])?"
    r"|M\d+(?:\.\d+)?\s*[X\u00d7]\s*\d*\.\d+)",
    re.IGNORECASE,
)
_THREAD_WORD = re.compile(
    r"(?<![A-Z])(?:TAP(?:PED)?|UNC|UNF|UNEF|NPTF?)(?![A-Z])", re.IGNORECASE
)


def _tidy_thread(spec):
    return re.sub(r" ?- ?", "-", re.sub(r"\s+", " ", spec)).upper()


def _thread_note(text):
    """(thread, count) for a tapped-hole note, else None; count None if unsure."""
    parsed = parse_annotation(text)
    if parsed and parsed["category"] == "thread":
        if parsed["explicit_quantity"]:
            return _tidy_thread(parsed["thread"]), parsed["quantity"]
        return _tidy_thread(parsed["thread"]), _quantity_from_callout(text)
    match = _THREAD_IN_NOTE.search(text)
    if match:
        count = _quantity_from_callout(text)
        rest = text[: match.start()] + text[match.end() :]
        if count == 1 and re.search(r"\d", rest):
            count = None  # The other number may be the count.
        return _tidy_thread(match[1]), count
    # Thread wording that cannot be read must still block a PASS.
    if re.search(r"\d", text) and _THREAD_WORD.search(text):
        return text.upper(), None
    return None


def _engineering_callouts(path, layouts, unit):
    holes = []
    threads = []
    known_unit = None if unit == "unitless" else unit
    diameter_pattern = re.compile(
        r"(?:Ø|∅|⌀|%%[Cc]|\\U\+2205|DIA(?:METER)?\.?)\s*"
        r"(\d*\.\d+|\d+[- ]\d+/\d+|\d+/\d+|\d+)",
        re.IGNORECASE,
    )
    radius_pattern = re.compile(
        r"(?<![A-Z])R\s*(\d*\.\d+|\d+[- ]\d+/\d+|\d+/\d+|\d+)",
        re.IGNORECASE,
    )
    for layout in layouts:
        for item in layout["texts"]:
            text = item["text"].strip()
            raw_quantity = _quantity_from_callout(text)
            quantity = raw_quantity or 1
            thread = _thread_note(text)
            if thread:
                spec, count = thread
                threads.append(
                    {
                        "category": "threaded_hole",
                        "thread": spec,
                        "quantity": count or 1,
                        "quantity_unresolved": count is None,
                        "detail": None,
                        "raw_text": text,
                        "anchor": item["insert"],
                        "verified": count is not None,
                        "source": _measurement_source(path, item),
                    }
                )
            diameter = diameter_pattern.search(text)
            if diameter and _callout_number(diameter.group(1)) is not None:
                displayed = diameter.group(1)
                holes.append(
                    {
                        "category": "mounting_hole_diameter"
                        if quantity > 1 or re.search(r"HOLES?", text, re.I)
                        else "diameter_callout",
                        "feature": "mounting_holes" if quantity > 1 else None,
                        "display_value": displayed,
                        "value": _callout_number(displayed),
                        "unit": known_unit,
                        "quantity": quantity,
                        "quantity_unresolved": raw_quantity is None,
                        "detail": None,
                        "typical": bool(
                            re.search(r"\bTYP\.?\b", text, re.IGNORECASE)
                        ),
                        "raw_text": text,
                        "anchor": item["insert"],
                        "verified": known_unit is not None and raw_quantity is not None,
                        "source": _measurement_source(path, item),
                    }
                )
            radius = radius_pattern.search(text)
            if radius and _callout_number(radius.group(1)) is not None:
                displayed = radius.group(1)
                holes.append(
                    {
                        "category": "radius_callout",
                        "feature": None,
                        "display_value": displayed,
                        "value": _callout_number(displayed),
                        "unit": known_unit,
                        "quantity": quantity,
                        "quantity_unresolved": raw_quantity is None,
                        "detail": None,
                        "typical": bool(
                            re.search(r"\bTYP\.?\b", text, re.IGNORECASE)
                        ),
                        "raw_text": text,
                        "anchor": item["insert"],
                        "verified": known_unit is not None and raw_quantity is not None,
                        "source": _measurement_source(path, item),
                    }
                )
    return holes, threads


def _extract_document(document, path, *, recovered=False, measurement_map=None):
    auditor = document.audit()
    recovery_errors = [str(error) for error in auditor.errors]
    unit_code = int(document.header.get("$INSUNITS", 0))
    unit = UNIT_NAMES.get(unit_code, f"dxf_unit_{unit_code}")
    layouts = [
        _extract_space(layout, layout.name, unit) for layout in document.layouts
    ]
    blocks = []
    for block in document.blocks:
        name = block.name
        if name.startswith("*"):
            continue
        extracted = _extract_space(block, f"block:{name}", unit)
        extracted["space_name"] = extracted.pop("name")
        extracted["name"] = name
        extracted["base_point"] = _point(block.block.dxf.base_point)
        blocks.append(extracted)
    dimensions, unresolved_dimensions = _dimension_requirements(path, layouts)
    drawing_views = detect_view_regions(layouts)
    dimensions = assign_measurements(dimensions, drawing_views)
    unresolved_dimensions = assign_measurements(
        unresolved_dimensions, drawing_views
    )
    hole_callouts, thread_callouts = _engineering_callouts(path, layouts, unit)
    leaders = [
        entity
        for layout in layouts
        for entity in layout["geometry"]
        if entity["entity_type"] == "LEADER"
    ]
    hole_callouts = assign_callouts(hole_callouts, drawing_views, leaders)
    thread_callouts = assign_callouts(thread_callouts, drawing_views, leaders)
    issues = []
    if unit == "unitless":
        issues.append(
            "DXF $INSUNITS is unitless; dimensions cannot be compared until units are confirmed"
        )
    if recovered:
        issues.append(
            "DXF required recovery; review audit results and extracted geometry"
        )
    if recovery_errors:
        issues.append("DXF audit reported errors")
    return {
        "schema_version": 1,
        "source": {"cad_file": str(path), "format": "DXF"},
        "dxf_version": document.dxfversion,
        "units": {
            "code": unit_code,
            "name": unit,
            "verified": unit != "unitless",
        },
        "status": "REVIEW",
        "recovered": recovered,
        "audit": {
            "error_count": len(recovery_errors),
            "errors": recovery_errors,
        },
        "issues": issues,
        "layouts": layouts,
        "blocks": blocks,
        "measurements": _structured_measurements(
            path, unit, layouts, blocks, measurement_map
        ),
        "dimensions": dimensions,
        "hole_callouts": hole_callouts,
        "thread_callouts": thread_callouts,
        "unresolved_dimensions": unresolved_dimensions,
        "drawing_views": drawing_views,
        "parts": build_part_hierarchy(drawing_views, dimensions),
        "component_candidates": _component_candidates(layouts),
        "notes": [
            "Native entities preserve CAD coordinates, layers, layouts, and handles.",
            "Block attributes and dimensions are candidates until mapped to the BOM and verified.",
            "Dynamic/undocumented CAD objects may require review or conversion by the source CAD application.",
        ],
    }


def extract_dxf(path, *, measurement_map=None):
    """Read one DXF and return traceable native entities and candidates."""
    path = Path(path).resolve()
    if path.suffix.lower() == ".dwg":
        raise ValueError(
            "DWG is not supported directly; export or convert it to DXF first"
        )
    if path.suffix.lower() != ".dxf":
        raise ValueError("CAD extraction requires a .dxf file")
    if not path.is_file():
        raise ValueError(f"DXF file does not exist: {path}")
    try:
        import ezdxf
        from ezdxf import recover
    except ImportError as exc:
        raise RuntimeError(
            "DXF support requires ezdxf; install project requirements"
        ) from exc
    try:
        recovered = False
        try:
            document = ezdxf.readfile(path)
        except (IOError, ezdxf.DXFError):
            document, _ = recover.readfile(path)
            recovered = True
        return _extract_document(
            document,
            path,
            recovered=recovered,
            measurement_map=measurement_map,
        )
    except Exception as exc:
        # A damaged DXF can fail anywhere in ezdxf, with any error type.
        raise ValueError(
            f"Invalid or unreadable DXF: {path.name} "
            f"({type(exc).__name__}: {exc})"
        ) from exc
