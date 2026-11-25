"""Build an auditable outline-to-material-to-BOM part discovery tree."""

import json
from copy import deepcopy
from pathlib import Path
import re

from input.bom_lookup import candidate_matches
from comparison.pdf_choices import is_excluded_part
from input.pdf_dimensions import file_digest, select_pages
from comparison.part_classification import ensure_tree_classifications
from ocr.cache import read_cached_items

OCR_SCALE = 1.5
CACHE_VERSION = 1
DISCOVERY_VERSION = 5
TAG_PATTERN = re.compile(r"(?:NP|N)\d+\b", re.I)
DEVICE_CALLOUT_PATTERN = re.compile(
    r"(?<![A-Z0-9])((?:[A-Z]{1,3}\d+|\d+[A-Z]{1,3}\d+)(?:-\d+)?)(?![A-Z0-9-])",
    re.I,
)


def _compact(value):
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def _contains_code(text, code):
    key = _compact(code)
    if len(key) < 4:
        return False
    pattern = (
        r"(?<![A-Z0-9])"
        + r"[\s\-./]*".join(map(re.escape, key))
        + r"(?![A-Z0-9])"
    )
    return bool(re.search(pattern, text.upper()))


def validate_layout_map(
    data, *, outline=None, valid_details=None, panel_marks=None
):
    """Reject unrelated JSON instead of silently losing placement links."""
    if not isinstance(data, dict):
        raise ValueError("The reviewed layout map must be a JSON object")
    if "material_list" in data and "actual_bom" in data:
        raise ValueError(
            "This is a saved material-list/BOM comparison report, not a reviewed "
            "layout map. Choose a map for this panel, or leave the field blank "
            "and choose panel details manually."
        )
    instances = data.get("layout_instances")
    bindings = data.get("bindings")
    if not isinstance(instances, list) or not isinstance(bindings, list):
        raise ValueError(
            "A reviewed layout map needs layout_instances and bindings lists"
        )
    if not instances or not bindings:
        raise ValueError("The reviewed layout map has no placement bindings")
    if any(
        not isinstance(item, dict)
        or not item.get("instance_id")
        or not item.get("device_tag")
        or not item.get("detail")
        for item in instances
    ):
        raise ValueError(
            "A layout instance is missing its ID, NP label, or DXF detail"
        )
    if any(
        not isinstance(item, dict)
        or not item.get("instance_id")
        or not isinstance(item.get("bom"), dict)
        or not item["bom"].get("item_number")
        for item in bindings
    ):
        raise ValueError(
            "A layout binding is missing its ID or material device"
        )
    instance_ids = {item["instance_id"] for item in instances}
    if not instance_ids.intersection(item["instance_id"] for item in bindings):
        raise ValueError("No layout binding matches an instance ID in this map")
    if outline is not None:
        tags = {plate["tag"].upper() for plate in outline["plates"]}
        if not tags.intersection(
            item["device_tag"].upper() for item in instances
        ):
            raise ValueError(
                "No NP labels in the map match the selected outline page"
            )
    if valid_details is not None:
        mapped = {item["detail"] for item in instances}
        if not mapped.intersection(valid_details):
            raise ValueError(
                "No DXF details in the map match the selected panel"
            )
    if panel_marks:
        mapped_marks = {
            str(item["panel_mark"]).upper()
            for item in instances
            if item.get("panel_mark")
        }
        actual_marks = {str(mark).upper() for mark in panel_marks}
        if mapped_marks and not mapped_marks.intersection(actual_marks):
            raise ValueError(
                "Layout map covers "
                + ", ".join(sorted(mapped_marks))
                + "; selected panel DXF contains "
                + ", ".join(sorted(actual_marks))
            )
    return data


def _box(item):
    return item["bbox"]


def parse_nameplates(items, *, page_number=1, scale=OCR_SCALE):
    """Read nameplate labels and the text directly above each legend label."""
    located = [item for item in items if "bbox" in item]
    # Some drawings put NP labels and their text side by side in a table.
    table_plates = []
    for header in located:
        if _compact(header.get("text", "")) != "DEVICE":
            continue
        box = _box(header)
        height = max(box["y1"] - box["y0"], 1)
        text_header = next(
            (
                item
                for item in located
                if _compact(item.get("text", "")) == "NAMEPLATETEXT"
                and _box(item)["x0"] > box["x1"]
                and abs(_box(item)["y0"] - box["y0"]) <= height
            ),
            None,
        )
        if text_header is None:
            continue
        gap = _box(text_header)["x0"] - box["x0"]
        for label in located:
            tag = label.get("text", "").strip().upper()
            label_box = _box(label)
            if (
                not re.fullmatch(r"[A-Z0-9][A-Z0-9/_-]*", tag)
                or not re.search(r"[A-Z]", tag)
                or not re.search(r"\d", tag)
                or label_box["y0"] <= box["y1"]
            ):
                continue
            if (
                not box["x0"] - gap * 0.2
                <= label_box["x0"]
                <= box["x0"] + gap * 0.3
            ):
                continue
            body = sorted(
                [
                    item
                    for item in located
                    if box["x1"] + gap * 0.05
                    <= _box(item)["x0"]
                    <= _box(text_header)["x1"] + gap * 0.65
                    and abs(_box(item)["y0"] - label_box["y0"])
                    <= max(height, label_box["y1"] - label_box["y0"]) * 0.8
                ],
                key=lambda item: _box(item)["x0"],
            )
            if not body:
                continue
            boxes = [label_box, *(_box(item) for item in body)]
            table_plates.append(
                {
                    "tag": tag,
                    "text": " ".join(item["text"].strip() for item in body),
                    "confidence": min(
                        float(item.get("confidence") or 0)
                        for item in [label, *body]
                    ),
                    "source": {
                        "page": page_number,
                        "bbox": {
                            key: (
                                min(b[key] for b in boxes)
                                if key.endswith("0")
                                else max(b[key] for b in boxes)
                            )
                            / scale
                            for key in ("x0", "y0", "x1", "y1")
                        },
                    },
                }
            )
    if table_plates:
        table_plates.sort(
            key=lambda plate: (
                plate["source"]["bbox"]["y0"],
                plate["source"]["bbox"]["x0"],
            )
        )
        for order, plate in enumerate(table_plates):
            plate["source"]["legend_order"] = order
        return table_plates
    title = [
        item
        for item in located
        if re.search(r"\bNAME\s*PLATES?\b", item.get("text", ""), re.I)
    ]
    if not title:
        raise ValueError(
            "No device nameplate legend was found on the selected page"
        )
    title_y = min(_box(item)["y0"] for item in title)
    tags = {}
    for item in located:
        match = TAG_PATTERN.fullmatch(item.get("text", "").strip())
        if match and _box(item)["y0"] > title_y:
            tag = match.group().upper()
            if tag not in tags or _box(item)["y0"] < _box(tags[tag])["y0"]:
                tags[tag] = item
    plates = []
    for tag, label in tags.items():
        box = _box(label)
        width = max(box["x1"] - box["x0"], 1)
        height = max(box["y1"] - box["y0"], 1)
        center = (box["x0"] + box["x1"]) / 2
        body = [
            item
            for item in located
            if item is not label
            and box["y0"] - height * 4.5
            <= _box(item)["y0"]
            < box["y0"] - height * 0.45
            and abs((_box(item)["x0"] + _box(item)["x1"]) / 2 - center)
            <= width * 4.3
            and not TAG_PATTERN.fullmatch(item.get("text", "").strip())
            and re.search(r"[A-Z]", item.get("text", ""), re.I)
        ]
        body.sort(key=lambda item: (_box(item)["y0"], _box(item)["x0"]))
        boxes = [box, *(_box(item) for item in body)]
        text = " ".join(item["text"].strip() for item in body)
        plates.append(
            {
                "tag": tag,
                "text": text,
                "confidence": min(
                    float(item.get("confidence") or 0)
                    for item in [label, *body]
                ),
                "source": {
                    "page": page_number,
                    "bbox": {
                        key: (
                            min(value[key] for value in boxes)
                            if key.endswith("0")
                            else max(value[key] for value in boxes)
                        )
                        / scale
                        for key in ("x0", "y0", "x1", "y1")
                    },
                },
            }
        )
    if not plates:
        raise ValueError("The nameplate legend has no readable NP labels")
    return sorted(
        plates,
        key=lambda plate: (
            re.sub(r"\d+", "", plate["tag"]),
            int(re.search(r"\d+", plate["tag"]).group()),
        ),
    )


def parse_device_callouts(items, *, page_number=1, scale=OCR_SCALE, plates=()):
    """Keep separately printed device tags, including tags outside the NP legend."""
    callouts = {}
    for item in items:
        if "bbox" not in item:
            continue
        if _in_legend(item, plates, scale):
            continue
        # A device label is standalone. Do not take S8 out of 8-M-S8,
        # or a bus identifier out of a nameplate's explanatory sentence.
        words = re.split(r"[\s,;]+", item.get("text", "").strip())
        if not words or not all(
            DEVICE_CALLOUT_PATTERN.fullmatch(word) for word in words
        ):
            continue
        for match in DEVICE_CALLOUT_PATTERN.finditer(item.get("text", "")):
            tag = match.group(1).upper()
            if TAG_PATTERN.fullmatch(tag):
                continue
            box = item["bbox"]
            callouts.setdefault(
                tag,
                {
                    "tag": tag,
                    "text": item["text"].strip(),
                    "confidence": float(item.get("confidence") or 0),
                    "source": {
                        "page": page_number,
                        "bbox": {
                            key: float(value) / scale
                            for key, value in box.items()
                        },
                    },
                },
            )
    return list(callouts.values())


def parse_component_callouts(items, *, page_number=1, scale=OCR_SCALE):
    """Retain physical component captions outside the material table and NP tags."""
    captions = []
    consumed = set()
    for item in sorted(
        items,
        key=lambda i: (
            i.get("bbox", {}).get("y0", 0),
            i.get("bbox", {}).get("x0", 0),
        ),
    ):
        text = item.get("text", "").strip()
        box = item.get("bbox")
        if not box or id(item) in consumed or not component_kind(text):
            continue
        height = max(box["y1"] - box["y0"], 1)
        following = [
            other
            for other in items
            if other is not item
            and other.get("bbox")
            and 0 <= other["bbox"]["y0"] - box["y1"] <= height
            and abs(
                (
                    other["bbox"]["x0"]
                    + other["bbox"]["x1"]
                    - box["x0"]
                    - box["x1"]
                )
                / 2
            )
            < 4 * height
        ]
        # A two-line leader caption is one observation; unrelated text stays separate.
        description = " ".join(
            [
                text,
                *(
                    other["text"].strip()
                    for other in following
                    if re.search(
                        r"\b(?:TURN|LATCHES|COUNTER|ANNUNCIATOR)\b",
                        other["text"],
                        re.I,
                    )
                ),
            ]
        )
        consumed.update(
            id(other)
            for other in following
            if other["text"].strip() in description
        )
        kind = component_kind(description)
        if kind in {"warning", "information"}:
            continue
        captions.append(
            dict(
                description=description,
                kind=kind,
                source=dict(
                    page=page_number,
                    bbox={k: v / scale for k, v in box.items()},
                ),
            )
        )
    return captions


def _in_legend(item, plates, scale):
    box = item["bbox"]
    x, y = (box["x0"] + box["x1"]) / (2 * scale), (box["y0"] + box["y1"]) / (
        2 * scale
    )
    return any(
        source.get("x0", float("inf")) <= x <= source.get("x1", -float("inf"))
        and source.get("y0", float("inf"))
        <= y
        <= source.get("y1", -float("inf"))
        for plate in plates
        for source in [plate.get("source", {}).get("bbox", {})]
    )


def parse_nameplate_locations(items, plates, *, page_number, scale=OCR_SCALE):
    return [
        {
            "tag": item["text"].strip().upper(),
            "source": {
                "page": page_number,
                "bbox": {k: v / scale for k, v in item["bbox"].items()},
            },
            "confidence": float(item.get("confidence") or 0),
        }
        for item in items
        if "bbox" in item
        and TAG_PATTERN.fullmatch(item.get("text", "").strip())
        and not _in_legend(item, plates, scale)
    ]


def _cache_dir():
    from input.pdf_folder_index import app_cache_root

    return app_cache_root() / "PanelPartVerification" / "part-discovery-cache"


def read_nameplates(
    pdf_path,
    *,
    page_number,
    cache_dir=None,
    progress=None,
    cancel_event=None,
    recognize=None,
):
    """OCR an outline page, cache raw boxes, and retain page-coordinate evidence."""
    import cv2
    import numpy as np
    import pymupdf

    source = Path(pdf_path)
    digest = file_digest(source)
    cache = Path(cache_dir) if cache_dir is not None else _cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    cache_file = (
        cache / f"{digest}-outline-v{CACHE_VERSION}-page-{page_number}.json"
    )
    with pymupdf.open(source) as document:
        if document.needs_pass:
            raise ValueError("Outline PDF requires a password")
        if not 1 <= int(page_number) <= len(document):
            raise ValueError("Outline page is outside the PDF")
        if cancel_event is not None and cancel_event.is_set():
            return None
        page = document[int(page_number) - 1]
        native_items = [
            {
                "text": "".join(span["text"] for span in line["spans"]),
                "confidence": 1,
                "bbox": dict(
                    zip(
                        ("x0", "y0", "x1", "y1"),
                        pymupdf.Rect(line["bbox"]) * page.rotation_matrix,
                    )
                ),
            }
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
        ]
        try:
            native_plates = parse_nameplates(
                native_items, page_number=int(page_number), scale=1
            )
        except ValueError:
            native_plates = None
        scale = 1 if native_plates else OCR_SCALE
        items = (
            native_items
            if native_plates
            else read_cached_items(cache_file, digest)
        )
        if items is None:
            if progress:
                progress(f"OCR outline page {page_number}")
            page = document[int(page_number) - 1]
            pixmap = page.get_pixmap(
                matrix=pymupdf.Matrix(OCR_SCALE, OCR_SCALE), alpha=False
            )
            image = np.frombuffer(pixmap.samples, dtype=np.uint8)
            image = image.reshape(pixmap.height, pixmap.width, pixmap.n)
            image = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
            if recognize is None:
                from ocr.engine import create_ocr, run_ocr

                items = run_ocr(create_ocr(), image, min_confidence=0.0)
            else:
                items = recognize(image)
            if cancel_event is not None and cancel_event.is_set():
                return None
            temporary = cache_file.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"source_digest": digest, "items": items}),
                encoding="utf-8",
            )
            temporary.replace(cache_file)
    try:
        plates = native_plates or parse_nameplates(
            items, page_number=int(page_number)
        )
    except ValueError as error:
        raise ValueError(
            f"PDF page {page_number}: {error}. Check Project files > Label page."
        ) from error
    return {
        "path": str(source),
        "sha256": digest,
        "page": int(page_number),
        "plates": plates,
        "callouts": parse_device_callouts(
            items, page_number=int(page_number), plates=plates, scale=scale
        ),
        "component_callouts": parse_component_callouts(items, page_number=int(page_number), scale=scale),
        "nameplate_locations": parse_nameplate_locations(
            items, plates, page_number=int(page_number), scale=scale
        ),
    }


def refine_outline_locations(
    outline,
    material_report,
    *,
    cache_dir=None,
    progress=None,
    cancel_event=None,
    recognize=None,
):
    """Read small nearby labels at higher resolution using located sibling tags.

    The crop positions come from OCR evidence, never a fixed drawing region.
    A recovered tag must be an expected material device or an NP label.
    """
    import cv2
    import numpy as np
    import pymupdf

    callouts = {c["tag"]: c for c in outline.get("callouts", [])}
    groups = [
        set(device_tags(r["material"]["device"]))
        for r in material_report["results"]
    ]
    expected = set().union(*groups) if groups else set()
    plates = outline["plates"]
    locations = list(outline.get("nameplate_locations", []))
    cache = Path(cache_dir) if cache_dir is not None else _cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    visited = set()
    model = None
    with pymupdf.open(outline["path"]) as document:
        page = document[outline["page"] - 1]
        for group in groups:
            missing = group - callouts.keys()
            if not missing:
                continue
            anchors = [callouts[tag] for tag in sorted(group & callouts.keys())]
            # Prefer a sibling on the same panel (e.g. R1-1 before R1-2).
            anchors.sort(
                key=lambda anchor: not any(
                    "-" in tag
                    and tag.rsplit("-", 1)[1]
                    == anchor["tag"].rsplit("-", 1)[-1]
                    for tag in missing
                )
            )
            for anchor in anchors:
                if not group - callouts.keys():
                    break
                if cancel_event is not None and cancel_event.is_set():
                    return None
                box = anchor["source"]["bbox"]
                if not all(k in box for k in ("x0", "y0", "x1", "y1")):
                    continue
                # Radius scales with the printed tag height, not page coordinates.
                radius = max(box["y1"] - box["y0"], 1) * 9
                clip = (
                    pymupdf.Rect(
                        box["x0"] - radius,
                        box["y0"] - radius,
                        box["x1"] + radius,
                        box["y1"] + radius,
                    )
                    & page.rect
                )
                key = tuple(round(v, 2) for v in clip)
                if key in visited:
                    continue
                visited.add(key)
                cache_file = cache / (
                    outline["sha256"]
                    + f"-detail-v1-page-{outline['page']}-"
                    + "_".join(map(str, key))
                    + ".json"
                )
                items = read_cached_items(cache_file, outline["sha256"])
                if items is None:
                    if progress:
                        progress(
                            f"Reading small outline labels near {anchor['tag']}..."
                        )
                    pixmap = page.get_pixmap(
                        matrix=pymupdf.Matrix(4, 4), clip=clip, alpha=False
                    )
                    image = np.frombuffer(
                        pixmap.samples, dtype=np.uint8
                    ).reshape(pixmap.height, pixmap.width, pixmap.n)
                    image = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
                    if recognize is None:
                        from ocr.engine import create_ocr, run_ocr

                        if model is None:
                            model = create_ocr()
                        items = run_ocr(model, image, min_confidence=0.0)
                    else:
                        items = recognize(image)
                    if cancel_event is not None and cancel_event.is_set():
                        return None
                    temporary = cache_file.with_suffix(".tmp")
                    temporary.write_text(
                        json.dumps(
                            {"source_digest": outline["sha256"], "items": items}
                        ),
                        encoding="utf-8",
                    )
                    temporary.replace(cache_file)
                # Pixmap origins are rounded to device pixels by MuPDF.
                origin_x, origin_y = int(clip.x0 * 4) / 4, int(clip.y0 * 4) / 4
                transformed = [
                    dict(
                        item,
                        bbox={
                            k: v / 4
                            + (origin_x if k.startswith("x") else origin_y)
                            for k, v in item["bbox"].items()
                        },
                    )
                    for item in items
                    if "bbox" in item
                    and float(item.get("confidence") or 0) >= 0.9
                ]
                for callout in parse_device_callouts(
                    transformed,
                    page_number=outline["page"],
                    scale=1,
                    plates=plates,
                ):
                    if callout["tag"] in expected:
                        callout["source"][
                            "method"
                        ] = "High resolution sibling-label OCR"
                        callouts.setdefault(callout["tag"], callout)
                for location in parse_nameplate_locations(
                    transformed, plates, page_number=outline["page"], scale=1
                ):
                    if location["tag"] not in {p["tag"] for p in plates}:
                        continue
                    if not any(
                        loc["tag"] == location["tag"]
                        and abs(
                            loc["source"]["bbox"]["x0"]
                            - location["source"]["bbox"]["x0"]
                        )
                        < 5
                        and abs(
                            loc["source"]["bbox"]["y0"]
                            - location["source"]["bbox"]["y0"]
                        )
                        < 5
                        for loc in locations
                    ):
                        locations.append(location)
    return dict(
        outline, callouts=list(callouts.values()), nameplate_locations=locations
    )


def _tokens(value):
    tokens = re.findall(r"[A-Z0-9]+", value.upper())
    aliases = {
        "CB": "BREAKER",
        "OPERATIONS": "COUNTER",
        "OPERATION": "COUNTER",
        "COUNTS": "COUNTER",
        "CAMERAS": "CAMERA",
    }
    tokens = [aliases.get(token, token) for token in tokens]
    stop = {"THE", "AND", "FOR", "WITH", "LOCAL", "CONTROL", "SWITCH", "RELAY"}
    return {token for token in tokens if len(token) >= 3 and token not in stop}


def is_cs_tag(value):
    """Identify CS device labels for display, independently of equipment ownership."""
    return re.match(r"CS(?:$|-[A-Z0-9]|\d)", value.strip(), re.I) is not None


def device_tags(value):
    """Expand device ranges without losing numeric tags or inventing aliases."""
    text = (
        re.sub(r"\([^)]*\)", "", value.upper())
        .replace("THRU", " - ")
        .replace("\u2013", "-")
    )
    pattern = re.compile(
        r"(?<![A-Z0-9/-])([A-Z0-9]*[A-Z]|[A-Z0-9]+-)(\d+)"
        r"\s*-\s*\1(\d+)(?![A-Z0-9/-])"
    )

    def expand(match):
        start, end = int(match[2]), int(match[3])
        if 0 <= end - start <= 100:
            width = len(match[2]) if match[2].startswith("0") else 0
            return ", ".join(
                match[1] + str(n).zfill(width) for n in range(start, end + 1)
            )
        return match[0]

    text = pattern.sub(expand, text)
    return sorted(
        set(re.findall(r"[A-Z0-9]+(?:[-/][A-Z0-9]+)*", text)) - {"AND", "TO"}
    )


def equipment_family(text):
    text = text.upper()
    if "FAST ACTING" in text and "GROUND" in text:
        return "fast_ground_switch"
    if "DISCONNECT" in text and "GROUND" in text:
        return "disconnect_ground_switch"
    if "DISCONNECT" in text:
        return "disconnect_switch"
    if "GROUND" in text and ("SWITCH" in text or "SW." in text):
        return "ground_switch"
    if "CIRCUIT BREAKER" in text:
        return "circuit_breaker"
    if "GAS MONITORING" in text or "MSM MONITORING" in text:
        return "gas_monitoring"
    if "CAPACITOR BANK" in text:
        return "capacitor_bank"
    if "VOLTAGE TRANSFORMER" in text:
        return "voltage_transformer"
    if "MAIN BUS" in text:
        return "bus"
    return None


def component_kind(text):
    text = text.upper()
    if re.search(r'\b(?:T["\s-]*HANDLE|QUARTER[ -]TURN|(?:1\s*/\s*4|0\.25)\s+TURN)\b', text):
        return 'latch'
    # Instructions ("PRIOR TO PLACING CIRCUIT BREAKER ...") name equipment
    # but are drawing notes, not purchased components.
    if re.match(
        r"\s*(?:VERIFY|WARNING|CAUTION|DANGER|PRIOR\s+TO|BEFORE|AFTER|"
        r"DO\s+NOT|ENSURE|NEVER)\b",
        text,
    ):
        return "warning"
    if "INFORMATION TAG" in text or "MESSAGE INDICATION" in text:
        return "information"
    # Cable/destination labels ("TO LCC 05 (-Q02-2)") and numbered drawing
    # notes ("7. THE NAMEPLATES OF ...") are not purchased components.
    if re.match(r"\s*TO\s+(?:FUTURE\s+)?[A-Z]+\s+\d", text) or re.match(
        r"\s*\d{1,2}\.\s+(?:THE|ALL|EACH|NAMEPLATES?|PROVIDE|SEE)\b", text
    ):
        return "information"
    if re.fullmatch(
        r'\s*\d+(?:\.\d+)?\s*KV\s+(?:(?:"[^"\r\n]+"|[A-Z]+)\s+)?BUS(?:\s+\d+)?\s*',
        text,
    ):
        return "information"
    if re.match(r"\s*RELAY\b", text) or "LATCHING RELAY" in text:
        return "relay"
    if "COUNTER" in text or "OPERATIONS" in text or "COUNTS" in text:
        return "counter"
    if "CONTROL SWITCH" in text:
        return "control_switch:" + (equipment_family(text) or "general")
    if "MINIATURE" in text or "MINI-CIRCUIT" in text:
        return "miniature_breaker"
    if "ANNUNCIATOR" in text:
        return "annunciator"
    if re.search(r"\bCAMERAS?\b", text) and not re.search(
        r"\b(?:SELECTOR|SWITCH|ON|OFF)\b", text
    ):
        return "camera_reference"
    if "HMI" in text or "DISPLAY" in text:
        return "display"
    family = equipment_family(text)
    if family:
        return "equipment:" + family
    if "CAPACITOR" in text:
        return "capacitor"
    if "OUTLET" in text or "GFR" in text:
        return "outlet"
    return None


def component_pdf_required(node):
    return node.get("kind") != "nameplate" or component_kind(
        node.get("project_description", node["nameplate"]["text"])
    ) not in {"warning", "information"}


def _material_score(plate, material):
    text = plate["text"]
    device = material["device"]
    description = material["description"]
    plate_kind, material_kind = component_kind(text), component_kind(
        description
    )
    if plate_kind in {"warning", "information"}:
        return 0, []
    if plate_kind and plate_kind != material_kind:
        return 0, []
    if plate_kind == "counter" and ("PUMP" in text.upper()) != (
        "PUMP" in description.upper()
    ):
        return 0, []
    score = 0
    reasons = []
    if any(
        re.search(
            r"(?<![A-Z0-9/-])" + re.escape(tag) + r"(?![A-Z0-9/-])", text.upper()
        )
        for tag in device_tags(device)
    ):
        score += 100
        reasons.append("device code printed on nameplate")
    overlap = _tokens(text) & _tokens(description)
    # Description evidence is useful only after the device roles agree.
    # An equipment name alone does not identify one of its internal parts.
    if (
        overlap
        and plate_kind
        and plate_kind == material_kind
        and not plate_kind.startswith("equipment:")
    ):
        score += min(len(overlap), 4) * 15
        reasons.append("shared description: " + ", ".join(sorted(overlap)))
    manufacturer_key = _compact(material["manufacturer_info"])
    if len(manufacturer_key) >= 5 and _contains_code(
        text, material["manufacturer_info"]
    ):
        score += 40
        reasons.append("manufacturer reference printed on nameplate")
    return score, reasons


def _equipment_parent(material, outline):
    section = material.get("equipment_section") or {}
    family = equipment_family(section.get("text", ""))
    parents = (
        [
            plate
            for plate in outline["plates"]
            if component_kind(plate["text"])
            not in {"warning", "information", "counter"}
            and equipment_family(plate["text"]) == family
        ]
        if family
        else []
    )
    # Combined DS/GS tables contain more than one equipment family.
    if family == "disconnect_ground_switch":
        parents = [
            plate
            for plate in outline["plates"]
            if equipment_family(plate["text"])
            in {"disconnect_switch", "ground_switch"}
            and component_kind(plate["text"]) not in {"warning", "information"}
        ]
    codes = [
        code
        for code in re.findall(
            r"\b[A-Z0-9]+(?:[-/][A-Z0-9]+)*\b", section.get("text", "").upper()
        )
        if len(_compact(code)) >= 4
        and re.search(r"[A-Z]", code)
        and re.search(r"\d", code)
        and not re.fullmatch(r"\d+(?:KV|V|A|HZ|HP|W|VAC|VDC)", code)
    ]
    if codes:
        parents = [
            p
            for p in parents
            if any(_contains_code(p["text"], c) for c in codes)
        ]
    direct = [
        p
        for p in outline["plates"]
        if "device code printed on nameplate" in _material_score(p, material)[1]
    ]
    if direct:
        parents = direct
    return {
        "parent_tag": parents[0]["tag"] if len(parents) == 1 else None,
        "parent_candidates": [p["tag"] for p in parents],
        "equipment_association": {
            "status": "REVIEW" if parents else "UNASSIGNED",
            "verified": False,
            "reason": (
                "Device designation printed on nameplate"
                if direct
                else "Material-list equipment section"
            )
            if parents
            else "No unique equipment evidence",
            "section": section or None,
        },
    }


def build_part_tree(
    outline, material_report, *, layout_map=None, pdf_paths=(), panel_marks=None
):
    """Build candidate links; only reviewed layout bindings establish placement."""
    layout_map = layout_map or {}
    if layout_map:
        validate_layout_map(
            layout_map, outline=outline, panel_marks=panel_marks
        )
    actual_marks = {str(mark).upper() for mark in panel_marks or ()}
    instances = {
        item["device_tag"].upper(): item
        for item in layout_map.get("layout_instances", [])
        if not actual_marks
        or not item.get("panel_mark")
        or str(item["panel_mark"]).upper() in actual_marks
    }
    bindings = {
        item["instance_id"]: item for item in layout_map.get("bindings", [])
    }
    results = material_report["results"]
    pdf_matches = {}

    def pdf_candidates(bom, material_candidates=()):
        if bom is None:
            return deepcopy(list(material_candidates))
        if not pdf_paths:
            return []
        key = (bom["item"], bom["manufacturer_info"])
        if key not in pdf_matches:
            pdf_matches[key] = candidate_matches(bom, pdf_paths, limit=None)
        return pdf_matches[key]

    nodes = []
    for plate in outline["plates"]:
        instance = instances.get(plate["tag"])
        binding = bindings.get(instance["instance_id"]) if instance else None
        bound_device = (
            binding.get("bom", {}).get("item_number", "") if binding else ""
        )
        candidates = []
        for index, result in enumerate(results):
            material = result["material"]
            score, reasons = _material_score(plate, material)
            if bound_device and _compact(material["device"]) == _compact(
                bound_device
            ):
                score += 200
                reasons.insert(0, "reviewed outline-to-material binding")
            if score:
                candidates.append(
                    {
                        "result_index": index,
                        "score": score,
                        "reasons": reasons,
                        "material": material,
                        "bom": result.get("bom"),
                        "bom_status": result["status"],
                    }
                )
        candidates.sort(key=lambda row: (-row["score"], row["result_index"]))
        for candidate in candidates:
            candidate["pdf_candidates"] = pdf_candidates(
                candidate["bom"],
                results[candidate["result_index"]].get("pdf_candidates", []),
            )
        nodes.append(
            {
                "kind": "nameplate",
                "tag": plate["tag"],
                "role": component_kind(plate["text"]),
                "nameplate": plate,
                "detail": instance.get("detail") if instance else None,
                "layout_source": instance.get("layout_source")
                if instance
                else None,
                "layout_verified": bool(
                    instance and binding and binding.get("verified")
                ),
                "candidates": candidates,
                "selected_result_index": (
                    candidates[0]["result_index"]
                    if candidates and binding and candidates[0]["score"] >= 200
                    else None
                ),
                "part_link_confirmed": False,
                "link_review_note": None,
                "confirmed_pdf": None,
                "status": "LINK REVIEW"
                if instance and binding
                else "PLACEMENT REVIEW",
            }
        )
    callouts = {item["tag"]: item for item in outline.get("callouts", [])}
    for index, result in enumerate(results):
        material = result["material"]
        row_tags = device_tags(material["device"]) or [
            f"Unlabeled row {index + 1}"
        ]
        for tag in sorted(row_tags):
            callout = callouts.get(tag)
            candidate = {
                "result_index": index,
                "score": 100 if callout else 50,
                "reasons": [
                    "device tag printed on outline"
                    if callout
                    else "Material-list inventory; outline location unresolved"
                ],
                "material": material,
                "bom": result.get("bom"),
                "bom_status": result["status"],
                "pdf_candidates": pdf_candidates(
                    result.get("bom"), result.get("pdf_candidates", [])
                ),
            }
            nodes.append(
                {
                    "kind": "device_part",
                    "tag": f"MATERIAL:{tag}:{index}",
                    "display_tag": tag,
                    "nameplate": {
                        "text": material["description"],
                        "source": (
                            callout["source"] if callout else material["source"]
                        ),
                    },
                    "outline_callout": callout,
                    **_equipment_parent(material, outline),
                    "detail": None,
                    "layout_source": None,
                    "layout_verified": False,
                    "candidates": [candidate],
                    "selected_result_index": None,
                    "part_link_confirmed": False,
                    "link_review_note": None,
                    "confirmed_pdf": None,
                    "status": (
                        "PLACEMENT REVIEW" if callout else "LOCATION REVIEW"
                    ),
                }
            )
    tree = {
        "schema_version": 3,
        "discovery_version": DISCOVERY_VERSION,
        "bom_path": material_report["actual_bom"].get("path"),
        "outline": {
            key: value for key, value in outline.items() if key != "plates"
        },
        "material_list": {
            key: value
            for key, value in material_report["material_list"].items()
            if key in {"path", "sha256", "pages"}
        },
        "material_sha256": material_report["material_list"]["sha256"],
        "bom_sha256": material_report["actual_bom"]["sha256"],
        "nodes": nodes,
        "inventory": {
            "material_rows": len(results),
            "represented_rows": len(
                {
                    n["candidates"][0]["result_index"]
                    for n in nodes
                    if n["kind"] == "device_part"
                }
            ),
            "complete_for_parsed_rows": True,
            "source_coverage_confirmed": material_report.get(
                "coverage_confirmed", False
            ),
        },
        "note": "Candidate links and PDF filenames require review before cutout comparison.",
    }
    ensure_tree_classifications(tree)
    return tree


def device_identity_key(node):
    material = node["candidates"][0]["material"]
    source = material.get("source", {})
    section = material.get("equipment_section") or {}
    return (
        node["display_tag"],
        source.get("page"),
        source.get("region"),
        section.get("text"),
    )


def confirm_equipment_parent(tree, node, parent_tag, note):
    """Record a reviewed equipment relationship without changing other devices."""
    if node.get("kind") != "device_part":
        raise ValueError("Select a material device to group under equipment")
    if not note.strip():
        raise ValueError("An equipment review note is required")
    parent = next(
        (
            n
            for n in tree["nodes"]
            if n["kind"] == "nameplate" and n["tag"] == parent_tag
        ),
        None,
    )
    if parent is None or parent.get("role") in {"warning", "information"}:
        raise ValueError("Choose an equipment or device nameplate")
    for sibling in tree["nodes"]:
        if sibling.get("kind") != "device_part" or device_identity_key(
            sibling
        ) != device_identity_key(node):
            continue
        if sibling.get("parent_tag") != parent_tag:
            sibling.update(
                part_link_confirmed=False,
                confirmed_pdf=None,
                layout_verified=False,
                selected_result_index=None,
                detail=None,
                status="PLACEMENT REVIEW"
                if sibling.get("outline_callout")
                else "LOCATION REVIEW",
            )
        sibling["parent_tag"] = parent_tag
        sibling["parent_candidates"] = [parent_tag]
        sibling["equipment_association"] = {
            "status": "CONFIRMED",
            "verified": True,
            "reason": note.strip(),
            "source": parent["nameplate"]["source"],
        }


def confirm_part_link(node, candidate, detail, note, *, valid_details=None):
    """Record a user's reviewed outline, detail, and material association."""
    if not note.strip():
        raise ValueError("A review note is required for the part link")
    if valid_details is not None and detail not in valid_details:
        raise ValueError("Choose a detail from the loaded panel DXF")
    if candidate not in node["candidates"]:
        raise ValueError(
            "The selected material candidate does not belong to this label"
        )
    node["detail"] = detail
    node["layout_verified"] = True
    node["selected_result_index"] = candidate["result_index"]
    node["part_link_confirmed"] = True
    node["link_review_note"] = note.strip()
    node["confirmed_pdf"] = None
    node["status"] = "PDF NEEDED"


def confirm_part_pdf(
    node,
    candidate,
    path,
    pages,
    note,
    *,
    model=None,
    revision="",
    project_key="",
    store=None,
):
    """Record a reviewed PDF identity and the applicable catalog pages."""
    if is_excluded_part(candidate["material"]) or is_excluded_part(
        candidate["bom"]
    ):
        raise ValueError(
            "Fuses and relays are excluded from this project's cutout comparison"
        )
    if not node["part_link_confirmed"]:
        raise ValueError("Confirm the part and cutout link first")
    if candidate["result_index"] != node["selected_result_index"]:
        raise ValueError("The PDF is for a different material candidate")
    if candidate["bom"] is None:
        raise ValueError("The material candidate has no actual BOM item")
    if path not in {item["path"] for item in candidate["pdf_candidates"]}:
        raise ValueError("The PDF must be one of this BOM item's candidates")
    if not note.strip():
        raise ValueError("A PDF identity review note is required")
    if not pages.strip():
        raise ValueError("Choose the PDF pages that apply to this model")
    from input.pdf_dimensions import select_pages
    import pymupdf

    digest = file_digest(path)
    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ValueError("The selected part PDF requires a password")
        selected = select_pages(pages, len(document))
        _, separator, parsed_model = candidate["bom"][
            "manufacturer_info"
        ].partition(" - ")
        model_key = _compact(parsed_model) if separator else ""
        found_on = [
            page_number
            for page_number in selected
            if len(model_key) >= 5
            and model_key in _compact(document[page_number - 1].get_text())
        ]
    if file_digest(path) != digest:
        raise ValueError("Part PDF changed during review; review again")
    source = {
        "path": str(path),
        "sha256": digest,
        "pages": selected,
        "review_note": note.strip(),
        "bom_item": candidate["bom"]["item"],
        "part_number": candidate["bom"]["part_number"],
        "model_text_found_on_pages": found_on,
        "identity_evidence": (
            "MODEL_TEXT_FOUND" if found_on else "MANUAL_REVIEW_ONLY"
        ),
    }
    from comparison.pdf_match_memory import remember_review

    item = {
        "bom": candidate["bom"],
        "candidates": candidate["pdf_candidates"],
        "pdf_reviews": candidate.get("pdf_reviews", []),
    }
    review = remember_review(
        item,
        source,
        "approved",
        model=model,
        revision=revision,
        project_key=project_key,
        store=store,
    )
    candidate["pdf_reviews"] = item["pdf_reviews"]
    node["confirmed_pdf"] = dict(
        source, model=review["model"], revision=review["revision"]
    )
    node["status"] = "READY TO COMPARE"


def ready_parts(tree):
    """Return unique reviewed PDF inputs while preserving each cutout link."""
    ready = []
    for node in tree["nodes"]:
        selected = next(
            (
                c
                for c in node["candidates"]
                if c["result_index"] == node["selected_result_index"]
            ),
            None,
        )
        if selected and (
            is_excluded_part(selected["material"])
            or is_excluded_part(selected["bom"])
        ):
            continue
        if (
            node["layout_verified"]
            and node["part_link_confirmed"]
            and node["selected_result_index"] is not None
            and node["confirmed_pdf"]
        ):
            ready.append(
                {
                    "tag": node["tag"],
                    "detail": node["detail"],
                    "result_index": node["selected_result_index"],
                    "pdf": node["confirmed_pdf"],
                }
            )
    return ready
