"""Extract selected drawing pages into reviewable candidates, excluding wiring."""

import json
from pathlib import Path
from input.pdf_open import reading_pdf


def dimension_candidates(items):
    """Sizes for review; a line that looks like a size but cannot be read keeps value None."""
    from parsing.dimensions import looks_like_dimension
    from parsing.pdf_dimensions import parse_annotation, size_pair

    found = []
    for item in items:
        for text in size_pair(item["text"]) or [item["text"]]:
            parsed = parse_annotation(text) or {}
            if parsed.get("bare_integer"):
                continue
            if parsed.get("value") is None and not looks_like_dimension(text):
                continue
            confidence = item.get("confidence")
            found.append(
                {
                    "id": len(found) + 1,
                    "raw_text": item["text"],
                    "type": parsed.get("category"),
                    "value": parsed.get("value"),
                    "quantity": parsed.get("quantity", 1),
                    "confidence": None
                    if confidence is None
                    else round(confidence, 4),
                    "bbox": item.get("bbox"),
                }
            )
    return found


def prepare_project(config_path, output_dir, *, native_only=False):

    config_path = Path(config_path).resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    root = config_path.parent
    parts_dir = (root / config["parts_dir"]).resolve()
    if not parts_dir.is_dir():
        raise ValueError(f"Parts folder does not exist: {parts_dir}")
    documents = [
        dict(config["bom"], role="bom"),
        dict(config["panel"], role="panel"),
    ]
    if config.get("layout"):
        documents.append(dict(config["layout"], role="layout"))
    selections = config.get("part_pages", {})
    for path in sorted(parts_dir.glob("*.pdf")):
        documents.append(
            {
                "pdf": str(path),
                "role": "part",
                "pages": selections.get(path.name),
            }
        )
    # Validate all page selections before starting OCR or writing output.
    for entry in documents:
        path = (root / entry["pdf"]).resolve()
        entry["pdf"] = str(path)
        with reading_pdf(path) as doc:
            pages = entry.get("pages")
            if pages is None and entry["role"] == "part" and len(doc) == 1:
                pages = entry["pages"] = [1]
            if (
                not isinstance(pages, list)
                or not pages
                or any(
                    type(p) is not int or p < 1 or p > len(doc) for p in pages
                )
                or len(set(pages)) != len(pages)
            ):
                raise ValueError(
                    f"Specify unique 1-based PDF pages for {path.name}"
                )
    output_dir = Path(output_dir)
    target = output_dir / "extraction_candidates.json"
    if target.exists():
        raise ValueError(
            f"Output already exists; choose a new output directory: {target}"
        )
    ocr = None
    extracted = []
    for entry in documents:
        record = dict(entry, pages=[])
        with reading_pdf(entry["pdf"]) as doc:
            for page_number in entry["pages"]:
                print(
                    f"Extracting {entry['role']}: {Path(entry['pdf']).name}, page {page_number}",
                    flush=True,
                )
                page = doc[page_number - 1]
                items = []
                for block in page.get_text("dict")["blocks"]:
                    for line in block.get("lines", []):
                        text = " ".join(
                            span["text"] for span in line["spans"]
                        ).strip()
                        if text:
                            items.append(
                                {
                                    "text": text,
                                    "confidence": None,
                                    "bbox": dict(
                                        zip(
                                            ("x0", "y0", "x1", "y1"),
                                            line["bbox"],
                                        )
                                    ),
                                }
                            )
                method, coordinates = "native_text", "pdf_points"
                if not items and not native_only:
                    from config import PAGE_DPI
                    from ocr.engine import create_ocr, run_ocr
                    from pdf.rendering import render_page

                    if ocr is None:
                        ocr = create_ocr()
                    items = run_ocr(ocr, render_page(page, PAGE_DPI))
                    method, coordinates = "ocr", f"pixels_at_{PAGE_DPI}_dpi"
                source = {"pdf": entry["pdf"], "page": page_number}
                measurements = []
                if entry["role"] in {"part", "panel"}:
                    for candidate in dimension_candidates(items):
                        # Candidates only: units and features need review.
                        candidate.update(
                            unit=None,
                            category=None,
                            feature=None,
                            verified=False,
                            source=source,
                        )
                        measurements.append(candidate)
                record["pages"].append(
                    {
                        "page": page_number,
                        "method": method,
                        "coordinate_system": coordinates,
                        "status": "REVIEW",
                        "needs_ocr": not bool(items),
                        "text": items,
                        "measurement_candidates": measurements,
                    }
                )
        extracted.append(record)
    result = {
        "schema_version": 1,
        "status": "REVIEW",
        "wiring_diagrams_in_scope": False,
        "documents": extracted,
        "notes": [
            "BOM rows, component mappings, feature identity, and units need review.",
            "Candidate values are heuristic; use the source text/drawing for exact values.",
            "Native text may omit dimensions embedded as images; review page coverage.",
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False)
    return target
