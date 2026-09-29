"""Extract selected drawing pages into reviewable candidates, excluding wiring."""

import json
from pathlib import Path


def prepare_project(config_path, output_dir, *, native_only=False):
    import pymupdf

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
        with pymupdf.open(path) as doc:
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
    # Import the existing dimension parser only after validating the input plan.
    from pipeline.processor import extract_dimensions_from_ocr

    ocr = None
    extracted = []
    for entry in documents:
        record = dict(entry, pages=[])
        with pymupdf.open(entry["pdf"]) as doc:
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
                    for candidate in extract_dimensions_from_ocr(items):
                        # Legacy values are heuristic candidates, not authoritative units/features.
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
