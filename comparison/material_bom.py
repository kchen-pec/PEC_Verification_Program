"""Compare scanned material-reference tables with a searchable engineering BOM."""

from difflib import SequenceMatcher
import json
from pathlib import Path
import re

from input.bom_lookup import read_bom_rows, _compact, _manufacturer_parts
from input.pdf_dimensions import file_digest, select_pages
from input.bom_sources import bom_metadata
from comparison.part_classification import classify_part
from ocr.cache import read_cached_items
from output.serialization import atomic_write
from input.pdf_open import reading_pdf

OCR_SCALE = 1.5
CACHE_VERSION = 2


def _box(item):
    return item.get("bbox", {})


def _near(items, y, distance):
    return [
        item
        for item in items
        if abs(_box(item).get("y0", -100000) - y) <= distance
    ]


def _catalog_table_rows(items, tables, page_number, scale):
    """Read separate catalog/manufacturer columns using native PDF grid cells."""
    rows = []
    for index, table in enumerate(tables):
        def cell_items(cell):
            if cell is None:
                return []
            x0, y0, x1, y1 = cell
            return sorted(
                [item for item in items if item.get('bbox')
                 and x0 <= (item['bbox']['x0'] + item['bbox']['x1']) / (2 * scale) < x1
                 and y0 <= (item['bbox']['y0'] + item['bbox']['y1']) / (2 * scale) < y1],
                key=lambda item: (item['bbox']['y0'], item['bbox']['x0']),
            )

        def text(values):
            return ' '.join(item['text'].strip() for item in values).strip()

        if not table:
            continue
        required = {'TAG', 'CATALOG', 'MANUFACTURER', 'DESCRIPTION'}
        first = [cell for cell in table[0] if cell is not None]
        if not first:
            continue
        header_items = [item for item in items if item.get('bbox')
                        and _compact(item['text']) in required
                        and min(c[1] for c in first) <= (item['bbox']['y0'] + item['bbox']['y1']) / (2 * scale) < max(c[3] for c in first)
                        and min(c[0] for c in first) <= item['bbox']['x0'] / scale <= max(c[2] for c in first)]
        headers, left_edges = {}, {}
        for item in header_items:
            x = item['bbox']['x0'] / scale
            height = (item['bbox']['y1'] - item['bbox']['y0']) / scale
            column = min((i for i, c in enumerate(table[0]) if c is not None),
                         key=lambda i: abs(table[0][i][0] - x))
            if abs(table[0][column][0] - x) <= 2 * height:
                name = _compact(item['text'])
                headers[name] = column
                left_edges[name] = min(table[0][column][0], x - height / 2)
        if not {'TAG', 'CATALOG', 'MANUFACTURER', 'DESCRIPTION'} <= headers.keys():
            continue
        if len(set(headers.values())) != len(required):
            continue
        for cells in table[1:]:
            fields = {name: cell_items((left_edges[name], *cells[column][1:])
                                      if cells[column] is not None else None)
                      for name, column in headers.items()}
            catalog = text(fields['CATALOG'])
            manufacturer = text(fields['MANUFACTURER'])
            description = text(fields['DESCRIPTION'])
            if not (catalog or manufacturer or description or fields['TAG']):
                continue
            tags = fields['TAG']
            selected = [*tags, *fields['CATALOG'], *fields['MANUFACTURER'], *fields['DESCRIPTION']]
            evidence = [cells[headers[name]] for name in ('CATALOG', 'MANUFACTURER', 'DESCRIPTION')
                        if cells[headers[name]] is not None]
            if not evidence:
                continue
            row_box = dict(zip(('x0', 'y0', 'x1', 'y1'), (
                min(c[0] for c in evidence), min(c[1] for c in evidence),
                max(c[2] for c in evidence), max(c[3] for c in evidence),
            )))
            source_box = dict(row_box)
            if tags:
                source_box['x0'] = min(source_box['x0'], min(item['bbox']['x0'] / scale for item in tags))
            rows.append({
                'device': '; '.join(dict.fromkeys(item['text'].strip() for item in tags)),
                'description': description,
                'manufacturer_info': f'{manufacturer} - {catalog}',
                'equipment_section': None,
                'confidence': (min(float(item.get('confidence') or 0) for item in selected)
                               if catalog and manufacturer and description else 0),
                'source': {'page': page_number, 'region': f'table_{index + 1}',
                           'bbox': source_box, 'row_bbox': row_box},
            })
    return rows


def parse_material_rows(items, *, page_number=1, scale=OCR_SCALE, tables=()):
    """Locate material tables by their column headers, then recover their rows."""
    rows = _catalog_table_rows(items, tables, page_number, scale)
    if rows:
        return rows
    located = [item for item in items if "bbox" in item]
    devices = [
        item for item in located if _compact(item.get("text", "")) == "DEVICE"
    ]
    descriptions = [
        item for item in located if _compact(item.get("text", "")) == "DESCRIPTION"
    ]
    manufacturers = [
        item
        for item in located
        if "MANUFACTURER" in item.get("text", "").upper()
        and "REF" in item.get("text", "").upper()
    ]
    headers = []
    for device in devices:
        device_box = _box(device)
        height = max(device_box["y1"] - device_box["y0"], 1)
        candidates = [
            (description, manufacturer)
            for description in descriptions
            for manufacturer in manufacturers
            if device_box["x0"]
            < _box(description)["x0"]
            < _box(manufacturer)["x0"]
            and abs(_box(description)["y0"] - device_box["y0"]) <= height
            and abs(_box(manufacturer)["y0"] - device_box["y0"]) <= height
        ]
        if candidates:
            description, manufacturer = min(
                candidates,
                key=lambda pair: _box(pair[1])["x0"] - device_box["x0"],
            )
            headers.append((device, description, manufacturer))
    columns = []
    for header in sorted(headers, key=lambda triple: _box(triple[0])["x0"]):
        x = _box(header[0])["x0"]
        width = _box(header[2])["x0"] - x
        column = next(
            (
                group
                for group in columns
                if abs(_box(group[0][0])["x0"] - x) < width * 0.1
            ),
            None,
        )
        if column is None:
            columns.append([header])
        else:
            column.append(header)
    headers = [
        header
        for column in columns
        for header in sorted(column, key=lambda triple: _box(triple[0])["y0"])
    ]
    for index, (device_header, _, vendor_header) in enumerate(headers):
        device_box = _box(device_header)
        vendor_box = _box(vendor_header)
        width = vendor_box["x0"] - device_box["x0"]
        height = max(device_box["y1"] - device_box["y0"], 1)
        # Section titles travel with their detected table, regardless of page
        # position. They describe equipment membership, not a component model.
        section_items = [
            item
            for item in located
            if device_box["y0"] - height * 5 <= _box(item)["y0"]
            and _box(item)["y1"] < device_box["y0"]
            and device_box["x0"] + width * 0.25
            <= (_box(item)["x0"] + _box(item)["x1"]) / 2
            <= vendor_box["x1"]
            and re.search(r"[A-Z]{3}", item.get("text", ""), re.I)
            and not re.search(
                r"[,<>]|\d\s*V(?:AC|DC)\b", item.get("text", ""), re.I
            )
        ]
        section_title = max(
            section_items, key=lambda item: _box(item)["y0"], default=None
        )
        section = (
            {
                "text": section_title["text"].strip(),
                "source": {
                    "page": page_number,
                    "bbox": {
                        key: value / scale
                        for key, value in _box(section_title).items()
                    },
                },
            }
            if section_title
            else None
        )
        next_headers = [
            _box(other[0])["y0"]
            for other in headers
            if _box(other[0])["y0"] > device_box["y0"]
            and abs(_box(other[0])["x0"] - device_box["x0"]) < width * 0.1
        ]
        bottom_y = min(next_headers) if next_headers else float("inf")
        in_table = [
            item
            for item in located
            if device_box["y1"] + height * 0.1 <= _box(item)["y0"] < bottom_y
        ]
        vendor_items = sorted(
            (
                item
                for item in in_table
                if vendor_box["x0"] - width * 0.14
                <= _box(item)["x0"]
                < vendor_box["x0"] + width * 0.32
                and len(item.get("text", "").strip()) >= 3
                and _box(item)["x1"] - _box(item)["x0"]
                >= 1.5 * (_box(item)["y1"] - _box(item)["y0"])
                and _compact(item.get("text", ""))
                not in {"MANUFACTURERSREF", "DEVICE", "DESCRIPTION"}
            ),
            key=lambda item: _box(item)["y0"],
        )
        device_items = [
            item
            for item in in_table
            if device_box["x0"] - width * 0.08
            <= _box(item)["x0"]
            < device_box["x0"] + width * 0.1
        ]
        device_groups = []
        for item in sorted(device_items, key=lambda value: _box(value)["y0"]):
            box = _box(item)
            if device_groups and box["y0"] <= max(
                _box(peer)["y1"] for peer in device_groups[-1]
            ):
                device_groups[-1].append(item)
            else:
                device_groups.append([item])
        description_items = [
            item
            for item in in_table
            if device_box["x0"] + width * 0.1
            <= _box(item)["x0"]
            < vendor_box["x0"] - width * 0.14
        ]
        previous_y = device_box["y0"]
        for vendor in vendor_items:
            y = _box(vendor)["y0"]
            row_tolerance = height * 0.8
            nearest_descriptions = _near(description_items, y, row_tolerance)
            description = (
                min(
                    nearest_descriptions,
                    key=lambda item: abs(_box(item)["y0"] - y),
                )
                if nearest_descriptions
                else None
            )
            nearby_devices = _near(device_items, y, row_tolerance)
            nearby_devices = sorted(
                {
                    id(item): item
                    for group in device_groups
                    if any(item in nearby_devices for item in group)
                    for item in group
                }.values(),
                key=lambda item: _box(item)["y0"],
            )
            if y - previous_y > height * 3 and not nearby_devices:
                continue
            previous_y = y
            selected = [vendor, *nearby_devices]
            if description is not None:
                selected.append(description)
            boxes = [_box(item) for item in selected]
            source_box = {
                "x0": min(box["x0"] for box in boxes) / scale,
                "y0": min(box["y0"] for box in boxes) / scale,
                "x1": max(box["x1"] for box in boxes) / scale,
                "y1": max(box["y1"] for box in boxes) / scale,
            }
            rows.append(
                {
                    "device": "; ".join(
                        dict.fromkeys(
                            item["text"].strip() for item in nearby_devices
                        )
                    ),
                    "description": description["text"] if description else "",
                    "manufacturer_info": vendor["text"].strip(),
                    "equipment_section": section,
                    "confidence": min(
                        float(item.get("confidence") or 0) for item in selected
                    ),
                    "source": {
                        "page": page_number,
                        "region": f"table_{index + 1}",
                        "bbox": source_box,
                        "row_bbox": {
                            "x0": min(
                                _box(item)["x0"]
                                for item in [vendor, description]
                                if item is not None
                            )
                            / scale,
                            "y0": min(
                                _box(item)["y0"]
                                for item in [vendor, description]
                                if item is not None
                            )
                            / scale,
                            "x1": max(
                                _box(item)["x1"]
                                for item in [vendor, description]
                                if item is not None
                            )
                            / scale,
                            "y1": max(
                                _box(item)["y1"]
                                for item in [vendor, description]
                                if item is not None
                            )
                            / scale,
                        },
                    },
                }
            )
    if not headers or not rows:
        raise ValueError(
            "No readable material table (DEVICE / DESCRIPTION / MANUFACTURER'S REF. "
            "or TAG / CATALOG / MANUFACTURER / DESCRIPTION) "
            f"was found on PDF page {page_number}; select the material-table pages or check OCR quality"
        )
    return rows


def _default_cache_dir():
    from input.pdf_folder_index import app_cache_root

    return app_cache_root() / "PanelPartVerification" / "material-bom-cache"


def read_material_list(
    pdf_path,
    *,
    pages="1",
    cache_dir=None,
    progress=None,
    cancel_event=None,
    recognize=None,
):
    """OCR selected material-list pages, retaining page and box evidence."""
    import cv2
    import numpy as np
    import pymupdf

    source = Path(pdf_path)
    digest = file_digest(source)
    cache = Path(cache_dir) if cache_dir is not None else _default_cache_dir()
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # The cache write below is skipped if this failed.
    model = None
    all_rows = []
    selected_pages = []
    with reading_pdf(source) as document:
        if document.needs_pass:
            raise ValueError("Material-list PDF requires a password")
        selected_pages = select_pages(pages, len(document))
        for page_number in selected_pages:
            if cancel_event is not None and cancel_event.is_set():
                break
            cache_file = (
                cache
                / f"{digest}-material-v{CACHE_VERSION}-page-{page_number}.json"
            )
            items = read_cached_items(cache_file, digest)
            if items is None:
                page = document[page_number - 1]
                if progress:
                    progress(f"OCR material list page {page_number}: full page")
                pixmap = page.get_pixmap(
                    matrix=pymupdf.Matrix(OCR_SCALE, OCR_SCALE), alpha=False
                )
                image = np.frombuffer(pixmap.samples, dtype=np.uint8)
                image = image.reshape(pixmap.height, pixmap.width, pixmap.n)
                image = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
                if recognize is None:
                    from ocr.engine import create_ocr, run_ocr

                    if model is None:
                        model = create_ocr()
                    items = run_ocr(model, image, min_confidence=0.0)
                else:
                    items = recognize(image, "page")
                if cancel_event is not None and cancel_event.is_set():
                    break
                try:
                    atomic_write(
                        cache_file,
                        lambda stream: json.dump(
                            {"source_digest": digest, "items": items},
                            stream,
                            ensure_ascii=False,
                        ),
                        mode="w",
                        encoding="utf-8",
                    )
                except OSError:
                    pass  # A failed cache write must not discard the OCR.
            try:
                rows = parse_material_rows(items, page_number=page_number)
            except ValueError:
                page = document[page_number - 1]
                tables = [
                    [row.cells for row in table.rows]
                    for table in getattr(page.find_tables(), "tables", None) or []
                ]
                rows = parse_material_rows(items, page_number=page_number, tables=tables)
            all_rows.extend(rows)
    if cancel_event is not None and cancel_event.is_set():
        return None
    return {
        "path": str(source),
        "sha256": digest,
        "pages": selected_pages,
        "rows": all_rows,
        "coverage_status": "REVIEW",
    }


# Where a device sits is not which device it is ("FRONT DOOR" names no device).
_LOCATION_WORDS = {
    "BY", "OF", "THE", "PROVIDED", "FRONT", "REAR", "BACK", "DOOR", "PANEL",
    "SWING", "LEFT", "RIGHT", "TOP", "BOTTOM", "SIDE", "INSIDE", "OUTSIDE",
    "UPPER", "LOWER", "CENTER", "CABINET", "ENCLOSURE", "INTERIOR", "EXTERIOR",
    "MOUNTED", "ON", "IN",
}


def _tags(value):
    """Device tags (CS1, HMI, 52CC and its alias YE), with ranges expanded."""
    from comparison.switch_links import location_tags

    text = re.sub(r"\(?\bPROVIDED\s+BY\b.*?(?:\)|$)", "", value.upper())
    # Unlike outline locations, a bracketed alias such as "(YE)" is a tag here.
    text = text.replace("(", " ").replace(")", " ")
    return {
        tag
        for tag in location_tags(text)
        if len(tag) >= 2 and tag not in _LOCATION_WORDS
    }


def _model_parts(value):
    return _manufacturer_parts(value)


def _description_similarity(left, right):
    return SequenceMatcher(None, _compact(left), _compact(right)).ratio()


def _fahrenheit_range(description):
    """Read an explicit Fahrenheit range without guessing from unrelated numbers."""
    text = description.upper()
    match = re.search(
        r"(?<!\d)([+-]?[0-9O]+(?:\.[0-9O]+)?)\s*(?:F|(?:DEG\.?\s*)?F)?"
        r"\s*(?:-|TO)\s*([+-]?[0-9O]+(?:\.[0-9O]+)?)\s*(?:DEG\.?\s*)?F\b",
        text,
    )
    if match:
        return tuple(float(value.replace("O", "0")) for value in match.groups())
    return None


def _voltage_values(description):
    return {
        float(value)
        for value in re.findall(
            r"(?<![A-Z0-9])(?:[+-]?)(\d+(?:\.\d+)?)\s*V(?:AC|DC)?\b",
            description.upper(),
        )
    }


def _primary_model(model):
    for marker in (" W/", " ENGRAVING CODE"):
        position = model.upper().find(marker)
        if position >= 0:
            return model[:position].strip()
    return model.strip()


def _whole_model_in_text(model, text):
    model_key = _compact(model)
    if len(model_key) < 4:
        return False
    flexible = r"[^A-Z0-9]*".join(re.escape(char) for char in model_key)
    return bool(
        re.search(
            rf"(?<![A-Z0-9]){flexible}(?![A-Z0-9-])",
            text.upper(),
        )
    )


def _model_has_suffix(model, text):
    model_key = _compact(model)
    if len(model_key) < 5:
        return False
    flexible = r"[^A-Z0-9]*".join(re.escape(char) for char in model_key)
    return bool(
        re.search(
            rf"(?<![A-Z0-9]){flexible}-(?=[A-Z0-9])",
            text.upper(),
        )
    )


_LOOKALIKES = str.maketrans('OI', '01')


def _candidate_score(material, bom):
    material_reference = _compact(material["manufacturer_info"])
    brand, model = _model_parts(bom["manufacturer_info"])
    model_key = _compact(_primary_model(model))
    exact_model = _whole_model_in_text(
        _primary_model(model), material["manufacturer_info"]
    )
    if not exact_model and '/' in model:
        base, engraving = model.split('/', 1)
        exact_model = bool(
            _whole_model_in_text(base, material['manufacturer_info'])
            and re.search(r'\bENGRAVING\s+CODE\b', material.get('description', ''), re.I)
            and _whole_model_in_text(engraving, material.get('description', ''))
        )
    material_tags, bom_tags = _tags(material["device"]), _tags(bom["location"])
    tags_overlap = bool(material_tags & bom_tags) or (
        exact_model
        and any(
            tag.startswith(base + "-")
            and re.fullmatch(r"[A-Z][A-Z0-9]*\d[A-Z0-9]*", tag[len(base) + 1 :])
            for tag in material_tags
            for base in bom_tags
        )
    )
    model_in_description = bool(
        len(material_reference) >= 5
        and material_reference in _compact(bom["description"])
    )
    partial_model = not exact_model and _model_has_suffix(
        _primary_model(model), material["manufacturer_info"]
    )
    similar_description = _description_similarity(
        material.get("description", ""), bom.get("description", "")
    )
    material_tokens = re.findall(
        r"[A-Z0-9][A-Z0-9./-]*", material["manufacturer_info"].upper()
    )
    material_model = _compact(material_tokens[-1]) if material_tokens else ""
    near_model = bool(
        model_key
        and material_model
        and SequenceMatcher(None, model_key, material_model).ratio() >= 0.8
    )
    brand_in_reference = bool(brand and _compact(brand) in material_reference)
    score = 0
    if exact_model:
        score += 120
    elif model_in_description:
        score += 100
    elif partial_model:
        score += 50
    elif (
        model_key
        and tags_overlap
        and SequenceMatcher(None, model_key, material_reference).ratio() >= 0.55
    ):
        score += 20
    elif near_model and brand_in_reference and similar_description >= 0.35:
        score += 60
    if tags_overlap:
        score += 75
    if similar_description >= 0.55:
        score += 25
    elif similar_description >= 0.35:
        score += 10
    if brand_in_reference:
        score += 10
    return score, exact_model, tags_overlap, model_in_description, partial_model


def _head_noun(description):
    """Return the item noun, e.g. COUNTER for 'TOTALIZING COUNTER 0 464 110'."""
    lead = re.split(r",|\bFOR\b|\bWITH\b|\bW/", description.upper(), maxsplit=1)[0]
    words = []
    for word in re.findall(r"[A-Z0-9#./-]+", lead):
        if re.search(r"\d", word):
            break
        words.append(word)
    return words[-1] if words else ""


def compare_rows(material_rows, bom_rows):
    """Return directional material-to-BOM checks with explicit review states."""
    results = []
    for material in material_rows:
        reference = material["manufacturer_info"].strip()
        has_model_reference = bool(re.search(r"\d", reference))
        ranked = [
            (
                score,
                bom,
                exact_model,
                tag_overlap,
                model_in_description,
                partial_model,
            )
            for bom in bom_rows
            for (
                score,
                exact_model,
                tag_overlap,
                model_in_description,
                partial_model,
            ) in [_candidate_score(material, bom)]
            if score >= 70
        ]
        ranked.sort(key=lambda item: -item[0])
        if not ranked:
            status = (
                "REVIEW"
                if material["confidence"] < 0.75 or not has_model_reference
                else "NOT FOUND"
            )
            results.append(
                {
                    "status": status,
                    "reason": "Manufacturer reference has no model/part identifier; review source and BOM scope"
                    if not has_model_reference
                    else "No corresponding BOM row found; check source text and BOM scope",
                    "material": material,
                    "bom": None,
                }
            )
            continue
        (
            score,
            bom,
            exact_model,
            tag_overlap,
            model_in_description,
            partial_model,
        ) = ranked[0]
        close = [item for item in ranked if score - item[0] <= 15]
        same_item = [
            item for item in close
            if _head_noun(item[1]["description"])
            and _head_noun(item[1]["description"]) == _head_noun(material.get("description", ""))
        ]
        if (
            len(close) > 1
            and len(same_item) == 1
            and not any(item[2] for item in close if item is not same_item[0])
        ):
            # Same device, different item kinds (counter, frame, connection
            # box): the item noun identifies the row whose model is compared.
            (
                score,
                bom,
                exact_model,
                tag_overlap,
                model_in_description,
                partial_model,
            ) = same_item[0]
        elif len(ranked) > 1 and (
            ranked[1][0] == score
            or (
                not exact_model
                and not model_in_description
                and score - ranked[1][0] <= 15
                and ranked[1][3]
            )
        ):
            results.append(
                {
                    "status": "REVIEW",
                    "reason": "Several BOM rows are plausible for this device; confirm the correct item",
                    "material": material,
                    "bom": None,
                    "bom_candidates": [
                        item[1]["item"]
                        for item in ranked
                        if score - item[0] <= 15
                    ],
                }
            )
            continue
        brand, model = _model_parts(bom["manufacturer_info"])
        if not has_model_reference:
            status, reason = (
                "REVIEW",
                "Device evidence suggests this BOM row, but the material reference has no model/part identifier",
            )
        elif model_in_description and tag_overlap:
            status, reason = (
                "REVIEW",
                "Material reference appears in the BOM description, but manufacturer fields differ",
            )
        elif not model:
            status, reason = (
                "REVIEW",
                "Device/description suggests this BOM row, but BOM has no manufacturer reference",
            )
        elif partial_model and tag_overlap:
            status, reason = (
                "REVIEW",
                "Model base matches, but the material-list suffix or variant needs confirmation",
            )
        elif (
            not exact_model
            and tag_overlap
            and _whole_model_in_text(
                _primary_model(model).upper().translate(_LOOKALIKES),
                reference.upper().translate(_LOOKALIKES),
            )
        ):
            status, reason = (
                "REVIEW",
                "Model differs only by O/0 or I/1; probably a scan misread",
            )
        elif not exact_model and tag_overlap:
            status, reason = (
                "DIFFERENCE",
                "Device matches, but manufacturer model differs; possible typo or part change",
            )
        elif not exact_model:
            status, reason = (
                "REVIEW",
                "Possible BOM association; manufacturer model needs confirmation",
            )
        elif not tag_overlap:
            status, reason = (
                "REVIEW",
                "Manufacturer model matches, but drawing device is absent or differs from BOM location",
            )
        elif material["confidence"] < 0.75:
            status, reason = (
                "REVIEW",
                "OCR confidence is low; verify the scanned text",
            )
        elif brand and _compact(brand) not in _compact(reference):
            material_brand = re.findall(r"[A-Z]+", reference.upper())
            bom_brand = re.findall(r"[A-Z]+", brand.upper())
            similarity = (
                SequenceMatcher(None, material_brand[0], bom_brand[0]).ratio()
                if material_brand and bom_brand
                else 0
            )
            status = "REVIEW"
            reason = (
                "Manufacturer name differs although the model matches"
                if similarity < 0.6 and _compact(reference) != _compact(model)
                else "Manufacturer name is omitted or OCR needs checking"
            )
        elif (
            _fahrenheit_range(material["description"]) is not None
            and _fahrenheit_range(bom["description"]) is not None
            and _fahrenheit_range(material["description"])
            != _fahrenheit_range(bom["description"])
        ):
            status, reason = (
                "DIFFERENCE",
                "Temperature range differs despite matching device and model; possible description typo",
            )
        elif (
            _voltage_values(material["description"])
            and _voltage_values(bom["description"])
            and _voltage_values(material["description"]).isdisjoint(
                _voltage_values(bom["description"])
            )
        ):
            status, reason = (
                "REVIEW",
                "Printed voltage values differ; verify whether these describe ratings or operating voltage",
            )
        else:
            status, reason = "MATCH", "Manufacturer model and device match"
        results.append(
            {
                "status": status,
                "reason": reason,
                "material": material,
                "bom": bom,
                "match_score": score,
            }
        )
    for result in results:
        result["classification"] = classify_part(
            result["material"], result.get("bom")
        )
    return results


def compare_documents(
    material_path,
    bom_path,
    *,
    material_pages="1",
    cache_dir=None,
    progress=None,
    cancel_event=None,
    recognize=None,
):
    """Run the standalone material-list-to-BOM comparison."""
    if progress:
        progress("Reading actual BOM")
    bom_rows = read_bom_rows(bom_path)
    bom_digest = file_digest(bom_path)
    material = read_material_list(
        material_path,
        pages=material_pages,
        cache_dir=cache_dir,
        progress=progress,
        cancel_event=cancel_event,
        recognize=recognize,
    )
    if material is None:
        return None
    if progress:
        progress("Comparing material references with BOM rows")
    results = compare_rows(material["rows"], bom_rows)
    counts = {
        status: sum(result["status"] == status for result in results)
        for status in ("MATCH", "DIFFERENCE", "NOT FOUND", "REVIEW")
    }
    return {
        "schema_version": 1,
        "material_list": material,
        "actual_bom": dict(bom_metadata(bom_path, bom_digest), rows=bom_rows),
        "results": results,
        "counts": counts,
        "status": (
            "DIFFERENCE"
            if counts["DIFFERENCE"] or counts["NOT FOUND"]
            else "REVIEW"
        ),
        "coverage_confirmed": False,
        "quality_status": "REVIEW",
        "note": "OCR and document scope require human review before approval.",
    }
