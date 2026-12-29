"""Read searchable BOM tables using their headings and visible table geometry."""

import re

HEADER_ALIASES = {
    "item": (
        "ITEM",
        "ITEMNO",
        "ITEMNUMBER",
        "LINE",
        "LINENO",
        "POSITION",
        "POS",
    ),
    "quantity": ("QTY", "UQTY", "QUANTITY", "COUNT"),
    "description": (
        "DESCRIPTION",
        "PARTNAME",
        "PARTDESCRIPTION",
        "ITEMDESCRIPTION",
    ),
    "part_number": (
        "PARTNUMBER",
        "PARTNO",
        "PECPARTNO",
        "INTERNALPARTNUMBER",
        "PN",
    ),
    "location": (
        "LOCATION",
        "REMARKS",
        "DEVICE",
        "DEVICETAG",
        "DEVICEDESIGNATION",
    ),
    "manufacturer_info": (
        "MANUFACTURERINFO",
        "MANUFACTURER",
        "MANUFACTURERSREF",
        "MANUFACTURERREFERENCE",
        "MANUFACTURERSREFERENCE",
        "MFRREF",
        "MFG",
        "VENDOR",
        "SUPPLIER",
    ),
    "supplier_model": (
        "MODEL",
        "MODELNUMBER",
        "MFRPARTNO",
        "MFRPARTNUMBER",
        "MFRPN",
        "MFGPN",
        "MANUFACTURERPARTNUMBER",
        "MANUFACTURERPARTNO",
    ),
    "ignored": (
        "UM",
        "UOM",
        "UNIT",
        "UNITS",
        "REV",
        "REVISION",
        "COST",
        "PRICE",
    ),
}
REQUIRED_COLUMNS = {"item", "quantity", "description", "part_number"}
SECTION_LABELS = {"LOCATION", "SECTION", "ASSEMBLY", "PANEL"}
FOOTER_LABELS = {
    "ISSUE",
    "HISTORY",
    "NOTE",
    "NOTES",
    "REVISION",
    "REVISIONS",
    "PREPARED",
    "CHECKED",
    "APPROVED",
    "TOTAL",
    "TOTALS",
    "PAGE",
}


def _compact(value):
    """Part numbers and labels compared without case, spaces or punctuation."""
    return "".join(re.findall(r"[A-Z0-9]+", str(value).upper()))


# A quantity cell starts with a number (4, 0.5, (4), 4EA) or "as required".
QUANTITY = r"\(?\d.*|A/?R"


def _item_value(text):
    return (
        # A trailing note mark, as in "1*", is part of the item number.
        bool(re.fullmatch(r"[A-Z0-9]+(?:[.-][A-Z0-9]+)*[*†‡#]*", text, re.I))
        and _compact(text) not in SECTION_LABELS | FOOTER_LABELS
    )


def _has_word(words, y, height, bounds, pattern):
    return any(
        abs(w[1] - y) < height * 0.5
        and bounds[0] <= w[0] < bounds[1]
        and re.fullmatch(pattern, w[4])
        for w in words
    )


def _lines(words):
    lines = []
    for word in sorted(words, key=lambda w: (w[1], w[0])):
        height = max(word[3] - word[1], 1)
        if lines and abs(word[1] - lines[-1][0][1]) <= height * 0.35:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda w: w[0]) for line in lines]


def column_text(words, left, right):
    return " ".join(
        w[4]
        for line in _lines([w for w in words if left <= w[0] < right])
        for w in line
    ).strip()


def _headings(words):
    aliases = {
        alias: field
        for field, names in HEADER_ALIASES.items()
        for alias in names
    }
    candidates = []

    def add(span):
        key = _compact(" ".join(w[4] for w in span))
        if key in aliases:
            candidates.append(
                {
                    "field": aliases[key],
                    "words": span,
                    "left": min(w[0] for w in span),
                    "right": max(w[2] for w in span),
                    "top": min(w[1] for w in span),
                    "bottom": max(w[3] for w in span),
                }
            )

    lines = _lines(words)
    for line in lines:
        for start in range(len(line)):
            for size in range(1, min(5, len(line) - start) + 1):
                span = line[start : start + size]
                height = max(w[3] - w[1] for w in span)
                if all(
                    b[0] - a[2] <= height * 2.5 for a, b in zip(span, span[1:])
                ):
                    add(span)
    # Also accept common two-line headings such as PART / NUMBER.
    for upper, lower in zip(lines, lines[1:]):
        for first in upper:
            for second in lower:
                height = max(first[3] - first[1], second[3] - second[1])
                if (
                    0 < second[1] - first[1] <= height * 1.8
                    and abs(first[0] - second[0]) <= height
                ):
                    add([first, second])
    # A supplier PART NUMBER must not also become an internal PART NUMBER.
    chosen, consumed = [], set()
    for candidate in sorted(candidates, key=lambda c: -len(c["words"])):
        ids = {id(w) for w in candidate["words"]}
        if not ids & consumed:
            chosen.append(candidate)
            consumed.update(ids)
    return chosen


def _verticals(page):
    lines = []
    for shape in page.get_drawings():
        for item in shape["items"]:
            if item[0] == "l":
                a, b = item[1:3]
                if abs(a.x - b.x) < 1:
                    lines.append((a.x, min(a.y, b.y), max(a.y, b.y)))
            elif item[0] == "re":
                r = item[1]
                if r.width < 2:
                    lines.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
                elif r.height > 2:
                    lines.extend(((r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)))
    return lines


def _tables(page, words):
    headings = _headings(words)
    verticals = _verticals(page)
    tables = []
    for anchor in (h for h in headings if h["field"] == "item"):
        height = max(anchor["bottom"] - anchor["top"], 1)
        band = [
            h for h in headings if abs(h["top"] - anchor["top"]) <= height * 1.8
        ]
        if sum(h["field"] == "item" for h in band) > 1:
            raise ValueError(
                "Multiple BOM tables share a heading band; review the PDF layout before comparing"
            )
        fields = {}
        for h in sorted(headings, key=lambda h: abs(h["top"] - anchor["top"])):
            if abs(h["top"] - anchor["top"]) <= height * 1.8:
                fields.setdefault(h["field"], h)
        if not REQUIRED_COLUMNS <= fields.keys():
            continue
        top = min(h["top"] for h in fields.values())
        bottom = max(h["bottom"] for h in fields.values())
        columns = [h for h in fields.values() if h["field"] != "ignored"] + [
            h for h in band if h["field"] == "ignored"
        ]
        # Preserve extra columns as separators, including fields we do not use.
        used = {id(w) for h in columns for w in h["words"]}
        for line in _lines(
            [
                w
                for w in words
                if top - height * 0.2 <= w[1] <= bottom - height * 0.4
            ]
        ):
            for w in line:
                if id(w) not in used:
                    if any(
                        h["field"] != "ignored"
                        and 0 <= w[0] - h["right"] < height
                        and abs(w[1] - h["top"]) < height * 0.35
                        for h in columns
                    ):
                        raise ValueError(
                            "An unsupported BOM heading extends a recognized column; review the complete header text"
                        )
                    columns.append(
                        {
                            "field": "ignored",
                            "left": w[0],
                            "right": w[2],
                            "top": w[1],
                            "bottom": w[3],
                        }
                    )
        columns.sort(key=lambda h: h["left"])
        boundaries = []
        for h in columns:
            edges = sorted(
                {
                    x
                    for x, y0, y1 in verticals
                    if y0 <= top + height * 0.3 and y1 >= bottom + height
                }
            )
            left = max((x for x in edges if x <= h["left"]), default=None)
            right = min((x for x in edges if x >= h["right"]), default=None)
            enclosed = (
                left is not None
                and right is not None
                and not any(
                    other is not h and left <= other["left"] < right
                    for other in columns
                )
            )
            boundaries.append(left if enclosed else h["left"] - height * 0.45)
        if boundaries != sorted(set(boundaries)):
            raise ValueError(
                "BOM column boundaries are ambiguous; review the PDF headings"
            )
        cells = {
            h["field"]: (
                left,
                boundaries[i + 1]
                if i + 1 < len(boundaries)
                else page.cropbox.x1,
            )
            for i, (h, left) in enumerate(zip(columns, boundaries))
            if h["field"] != "ignored"
        }
        tables.append(
            {"top": top, "bottom": bottom, "height": height, "cells": cells}
        )
    return sorted(tables, key=lambda t: t["top"])


def extract_bom_rows(document):
    rows = []
    for page_index, page in enumerate(document):
        words = page.get_text("words")
        tables = _tables(page, words)
        if not tables:
            raise ValueError(
                f"Page {page_index + 1} is not a searchable BOM table with readable Item, Qty, Description and Part Number headings; review the PDF layout"
            )
        for ordinal, table in enumerate(tables):
            cells, height = table["cells"], table["height"]
            bottom = (
                tables[ordinal + 1]["top"]
                if ordinal + 1 < len(tables)
                else page.cropbox.y1
            )
            left, right = cells["item"]
            first_left, first_right = min(cells.values())
            number_lines = [
                w[1]
                for w in words
                if left <= w[0] < right
                and _item_value(w[4])
                and w[4][-1] not in "*†‡#"
            ]
            footers = [
                w[1]
                for w in words
                if first_left <= w[0] < first_right
                and table["bottom"] < w[1] < bottom
                and not any(abs(w[1] - y) < height * 0.5 for y in number_lines)
                and re.fullmatch(
                    r"(?:ISSUE|HISTORY:?|NOTES?:?|REVISIONS?:?|PREPARED|CHECKED|APPROVED|TOTALS?:?|PAGE)",
                    w[4],
                    re.I,
                )
            ]
            footer = min(footers, default=None)
            if footer is not None and any(
                footer < w[1] < bottom
                and left <= w[0] < right
                and re.fullmatch(r"\d+[*†‡#]*", w[4])
                and _has_word(
                    words, w[1], height, cells["quantity"], QUANTITY
                )
                and _has_word(words, w[1], height, cells["part_number"], r".+")
                for w in words
            ):
                raise ValueError(
                    f"Page {page_index + 1}: BOM rows continue below a note or footer line; review the PDF rather than omit them"
                )
            bottom = min(footers, default=bottom)
            body = [
                w
                for w in words
                if table["bottom"] + height * 0.1 <= w[1] < bottom
            ]
            starts = sorted(
                {
                    round(w[1], 2)
                    for w in body
                    if left <= w[0] < right and _item_value(w[4])
                }
            )
            sections = [
                w[1]
                for w in body
                if left <= w[0] < right
                and re.fullmatch(
                    r"(?:LOCATION|SECTION|ASSEMBLY|PANEL):?", w[4], re.I
                )
            ]
            # A second quantity under one item number is another row, one with
            # no readable number: reading on would merge it or drop it. A tall
            # row has one quantity, which may sit below its item number.
            counted, last_line = set(), None
            for w in sorted(body, key=lambda w: w[1]):
                left_edge, right_edge = cells["quantity"]
                y = w[1]
                if (
                    not left_edge <= w[0] < right_edge
                    or not re.fullmatch(QUANTITY, w[4], re.I)
                    or (last_line is not None and y - last_line < height * 0.5)
                    or any(abs(y - s) < height * 0.5 for s in sections)
                ):
                    continue
                last_line = y
                owner = max(
                    (
                        s
                        for s in starts
                        if s <= y + height * 0.5
                        and not any(s < x < y for x in sections)
                    ),
                    default=None,
                )
                part = column_text(
                    [x for x in body if abs(x[1] - y) < height * 0.5],
                    *cells["part_number"],
                )
                if (owner is None or owner in counted) and re.search(
                    r"\d", part
                ):
                    raise ValueError(
                        f"Page {page_index + 1}: the BOM row for part {part} has no readable item number; review the PDF rather than omit this row"
                    )
                counted.add(owner)
            for position, top in enumerate(starts):
                end = (
                    starts[position + 1]
                    if position + 1 < len(starts)
                    else bottom
                )
                end = min([end, *(y for y in sections if top < y < end)])
                row_words = [
                    w
                    for w in body
                    if top - height * 0.1 <= w[1] < end - height * 0.1
                ]
                row = {
                    field: column_text(row_words, *bounds)
                    for field, bounds in cells.items()
                }
                if not _item_value(row["item"]) or any(
                    not row[field] for field in REQUIRED_COLUMNS
                ):
                    raise ValueError(
                        f"Page {page_index + 1}, item {row['item'] or '?'} has incomplete BOM cells; review the PDF rather than omit this row"
                    )
                vendor = row.get("manufacturer_info", "")
                if row.get("supplier_model"):
                    vendor = (
                        f"{vendor} - {row['supplier_model']}"
                        if vendor
                        else row["supplier_model"]
                    )
                rows.append(
                    {
                        "item": row["item"],
                        "quantity": row["quantity"],
                        "description": row["description"],
                        "part_number": row["part_number"],
                        "location": row.get("location", ""),
                        "manufacturer_info": vendor,
                        "page": page_index + 1,
                    }
                )
    if not rows:
        raise ValueError("No BOM rows could be read; review the PDF layout")
    return rows
