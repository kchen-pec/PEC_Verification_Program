"""Project preparation and JSON comparison commands."""

import argparse
import json
from pathlib import Path


def run(argv):
    parser = argparse.ArgumentParser(
        description="Prepare mechanical drawings or compare reviewed measurements."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser(
        "prepare", help="Extract only configured PDF pages"
    )
    prepare.add_argument("project", type=Path)
    prepare.add_argument("--output-dir", type=Path, required=True)
    prepare.add_argument(
        "--native-only",
        action="store_true",
        help="Mark scanned pages for OCR without loading models",
    )
    compare = commands.add_parser(
        "compare", help="Compare reviewed BOM, references, and panel instances"
    )
    compare.add_argument("measurements", type=Path)
    compare.add_argument("--output", type=Path, required=True)
    link = commands.add_parser(
        "link",
        help="Merge reference measurements and apply panel/detail bindings",
    )
    link.add_argument("measurements", type=Path)
    link.add_argument("--catalog", type=Path, required=True)
    link.add_argument("--bindings", type=Path, required=True)
    link.add_argument("--output", type=Path, required=True)
    cad = commands.add_parser(
        "cad-extract", help="Extract native DXF entities to reviewable JSON"
    )
    cad.add_argument("drawing", type=Path)
    cad.add_argument("--output", type=Path, required=True)
    cad.add_argument(
        "--measurement-map",
        type=Path,
        help="JSON mapping of DXF entity handles to reviewed measurement meanings",
    )
    details = commands.add_parser(
        "detail-extract", help="Extract only labelled DETAIL views from a DXF"
    )
    details.add_argument("drawing", type=Path)
    details.add_argument("--output", type=Path, required=True)
    part = commands.add_parser(
        "part-extract", help="Extract one known part DXF/PDF to normalized JSON"
    )
    part.add_argument("drawing", type=Path)
    part.add_argument("--part-number", required=True)
    part.add_argument("--output", type=Path, required=True)
    part.add_argument(
        "--pages", default="all", help="PDF pages: all or 1-3,8,12"
    )
    part.add_argument(
        "--ocr", choices=("auto", "always", "never"), default="auto"
    )
    part.add_argument("--dpi", type=int, default=300)
    part.add_argument(
        "--cache-dir", type=Path, default=Path("artifacts/pdf-cache")
    )
    part.add_argument(
        "--review-dir",
        type=Path,
        help="Write an interactive local evidence report",
    )
    pdf_review = commands.add_parser(
        "pdf-review", help="Apply explicit PDF candidate review decisions"
    )
    pdf_review.add_argument("extraction", type=Path)
    pdf_review.add_argument("--decisions", type=Path, required=True)
    pdf_review.add_argument("--output", type=Path, required=True)
    detail_compare = commands.add_parser(
        "detail-compare", help="Compare one named panel detail to one part"
    )
    detail_compare.add_argument("panel", type=Path)
    detail_compare.add_argument("part", type=Path)
    detail_compare.add_argument(
        "--scope",
        choices=("all", "cutout_diameter"),
        default="all",
        help="Compare all existing requirements or cutouts/diameters and identically labeled spacing",
    )
    detail_compare.add_argument(
        "--mode",
        choices=("verified", "displayed_values"),
        default="verified",
        help="displayed_values is what the desktop app uses",
    )
    selection = detail_compare.add_mutually_exclusive_group()
    selection.add_argument(
        "--detail", help="Compare only one detail, for example: DETAIL A"
    )
    selection.add_argument(
        "--details",
        action="store_true",
        help="Compare the part against every detail (default)",
    )
    detail_compare.add_argument("--output", type=Path, required=True)
    bom_find = commands.add_parser(
        "bom-find", help="Find candidate part PDFs for each actual BOM row"
    )
    bom_find.add_argument("bom", type=Path)
    bom_find.add_argument(
        "--folder", action="append", required=True, help="Repeatable"
    )
    bom_find.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            from pipeline.project import prepare_project

            target = prepare_project(
                args.project, args.output_dir, native_only=args.native_only
            )
            print(f"Review candidates saved to {target}")
        elif args.command == "cad-extract":
            from input.dxf import extract_dxf

            measurement_map = (
                json.loads(args.measurement_map.read_text(encoding="utf-8"))
                if args.measurement_map
                else None
            )
            extracted = extract_dxf(
                args.drawing, measurement_map=measurement_map
            )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(extracted, stream, indent=2, ensure_ascii=False)
            print(f"{extracted['status']}: DXF evidence saved to {args.output}")
        elif args.command == "detail-extract":
            from grouping.details import extract_detail_measurements
            from input.dxf import extract_dxf

            extracted = extract_detail_measurements(extract_dxf(args.drawing))
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(extracted, stream, indent=2, ensure_ascii=False)
            print(
                f"{extracted['status']}: detail measurements saved to {args.output}"
            )
        elif args.command == "part-extract":
            from input.part import extract_part

            if args.output.exists():
                raise ValueError(f"Output already exists: {args.output}")
            extracted = extract_part(
                args.drawing,
                args.part_number,
                pages=args.pages,
                ocr_mode=args.ocr,
                dpi=args.dpi,
                cache_dir=args.cache_dir,
                progress=lambda p, total: print(
                    f"PDF page {p}/{total}", flush=True
                ),
            )
            if args.review_dir:
                if args.drawing.suffix.lower() != ".pdf":
                    raise ValueError(
                        "--review-dir is only available for PDF input"
                    )
                from output.pdf_review import write_pdf_review

                print(
                    f"Evidence report: {write_pdf_review(extracted, args.review_dir)}"
                )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(extracted, stream, indent=2, ensure_ascii=False)
            print(
                f"{extracted['status']}: part measurements saved to {args.output}"
            )
        elif args.command == "pdf-review":
            from input.part import check_source_pdf
            from output.pdf_review import apply_pdf_review

            extracted = json.loads(args.extraction.read_text(encoding="utf-8"))
            decisions = json.loads(args.decisions.read_text(encoding="utf-8"))
            reviewed = apply_pdf_review(extracted, decisions)
            check_source_pdf(reviewed)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(reviewed, stream, indent=2, ensure_ascii=False)
            print(
                f"{reviewed['status']}: reviewed PDF measurements saved to {args.output}"
            )
        elif args.command == "detail-compare":
            from comparison.detail_part import compare_all_details, compare_detail_to_part

            load = lambda path: json.loads(path.read_text(encoding="utf-8"))
            from input.part import check_source_pdf

            panel_data, part_data = load(args.panel), load(args.part)
            check_source_pdf(part_data)
            report = (
                compare_detail_to_part(
                    panel_data,
                    part_data,
                    args.detail,
                    comparison_mode=args.mode,
                    comparison_scope=args.scope,
                )
                if args.detail
                else compare_all_details(
                    panel_data,
                    part_data,
                    comparison_mode=args.mode,
                    comparison_scope=args.scope,
                )
            )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(report, stream, indent=2, ensure_ascii=False)
            print(f"{report['status']}: comparison saved to {args.output}")
        elif args.command == "bom-find":
            from input.bom_lookup import find_bom_pdfs

            rows, errors, pdf_count = find_bom_pdfs(args.bom, args.folder)
            found = {
                "bom": str(args.bom.resolve()),
                "pdf_count": pdf_count,
                "errors": errors,
                "rows": rows,
            }
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(
                    found, stream, indent=2, ensure_ascii=False, default=str
                )
            print(
                f"{len(rows)} BOM rows, {pdf_count} PDFs searched: {args.output}"
            )
        elif args.command == "link":
            from comparison.linking import link_measurements

            load = lambda path: json.loads(path.read_text(encoding="utf-8"))
            linked = link_measurements(
                load(args.measurements), load(args.catalog), load(args.bindings)
            )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(linked, stream, indent=2, ensure_ascii=False)
            print(
                f"Linked input saved to {args.output}; unresolved bindings remain REVIEW"
            )
        else:
            from comparison.report import build_report

            report = build_report(
                json.loads(args.measurements.read_text(encoding="utf-8"))
            )
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(report, stream, indent=2, ensure_ascii=False)
            print(f"{report['status']}: report saved to {args.output}")
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        parser.error(str(exc))
