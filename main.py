"""Command-line entry point for PDF dimension extraction."""

import sys
from pathlib import Path

def main():

    if len(sys.argv) > 1 and sys.argv[1] in {"locate-demo", "pdf-review", "prepare", "cad-extract", "detail-extract", "part-extract", "detail-compare", "link", "compare", "--help", "-h"}:
        from pipeline.cli import run
        run(sys.argv[1:])
        return

    if len(sys.argv) < 2:

        print(
            "\nUsage:\n"
            "python main.py "
            "\"ABB_Button.pdf\"\n"
        )

        return

    pdf_path = Path(
        sys.argv[1]
    )

    if not pdf_path.exists():

        print(
            f"PDF not found:\n"
            f"{pdf_path}"
        )

        return

    output_path = (
        pdf_path.parent
        /
        f"{pdf_path.stem}_dimensions.json"
    )

    from pipeline.processor import process_pdf

    result = process_pdf(
        str(pdf_path),
        output_path
    )   

    # =====================================================
    # SUMMARY
    # =====================================================

    print()

    print(
        "=" * 60
    )

    print(
        "FINISHED"
    )

    print(
        "=" * 60
    )

    pages_with_cutouts = sum(
        1
        for page
        in result["pages"]
        
        if page[
            "cutout_found"
        ]
    )

    label_pages = sum(
        1
        for page
        in result["pages"]
        if page[
            "detection_method"
        ] == "label"
    )

    cluster_pages = sum(
        1
        for page
        in result["pages"]
        if page[
            "detection_method"
        ] == "dimension_cluster"
    )

    total_measurements = sum(
        len(
            page[
                "measurements"
            ]
        )
        for page
        in result[
            "pages"
        ]
    )

    print(
        f"Pages processed: "
        f"{result['page_count']}"
    )

    print(
        f"Pages with detected "
        f"cutouts: "
        f"{pages_with_cutouts}"
    )

    print(
        f"Detected using labels: "
        f"{label_pages}"
    )

    print(
        f"Detected using "
        f"dimension clusters: "
        f"{cluster_pages}"
    )

    print(
        f"Measurements found: "
        f"{total_measurements}"
    )

    print(
        f"\nJSON saved to:\n"
        f"{output_path.resolve()}"
    )


if __name__ == "__main__":
    main()
