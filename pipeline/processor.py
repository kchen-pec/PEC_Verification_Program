"""End-to-end document processing pipeline."""

from pathlib import Path

import fitz

from config import PAGE_DPI
from detection.geometry import (
    detect_cv_geometry,
    geometry_bbox_from_detection,
)
from detection.regions import (
    assign_measurements_to_regions,
    build_drawing_regions,
    crop_cutout_region,
    find_cutout_label,
    find_dimension_cluster,
)
from ocr.engine import create_ocr, fix_vertical_dimensions, run_ocr
from output.serialization import save_progress
from parsing.dimensions import (
    classify_dimension,
    extract_quantity,
    extract_value,
    looks_like_dimension,
)
from pdf.rendering import render_page
from utils.geometry import item_center, items_in_bbox


def process_cv_regions(
    ocr,
    page_image,
    full_ocr
):
    """
    Build multiple engineering-detail regions on a page,
    run OpenCV geometry detection, then assign every page
    measurement to exactly one nearest region.
    """

    regions = build_drawing_regions(
        full_ocr,
        page_image.shape
    )

    results = []

    # Stage 1: detect every region and its geometry. Region text may
    # overlap for diagnostic output, but measurements are not collected
    # independently here.
    for region in regions:

        region_items = items_in_bbox(
            full_ocr,
            region["bbox"]
        )

        geometry = detect_cv_geometry(
            page_image,
            region["bbox"]
        )

        geometry_bbox = geometry_bbox_from_detection(
            geometry
        )

        results.append({
            "name": region["name"],
            "source": region["source"],
            "bbox": region["bbox"],
            "geometry_bbox": geometry_bbox,
            "measurements": [],
            "geometry": geometry,
            "text": region_items,
        })

    # Stage 2: collect each candidate OCR item once from the union of
    # the search regions, then choose its single nearest owner.
    dimension_items = []

    for item in full_ocr:

        if "bbox" not in item:
            continue

        if not looks_like_dimension(
            item["text"]
        ):
            continue

        center = item_center(item)

        belongs_to_search_area = any(
            (
                region["bbox"]["x0"]
                <= center[0]
                <= region["bbox"]["x1"]
                and
                region["bbox"]["y0"]
                <= center[1]
                <= region["bbox"]["y1"]
            )
            for region in results
        )

        if belongs_to_search_area:
            dimension_items.append(item)

    # Only re-OCR likely vertical dimensions, once per OCR item.
    dimension_items = fix_vertical_dimensions(
        ocr,
        page_image,
        dimension_items
    )

    measurements = extract_dimensions_from_ocr(
        dimension_items
    )

    return assign_measurements_to_regions(
        measurements,
        results
    )


def extract_dimensions_from_ocr(
    ocr_items
):

    measurements = []

    measurement_id = 1

    for item in ocr_items:

        text = item[
            "text"
        ]

        if not looks_like_dimension(
            text
        ):

            continue

        value = extract_value(
            text
        )

        if value is None:
            continue

        measurements.append({
            "id": measurement_id,

            "raw_text": text,

            "type": classify_dimension(
                text
            ),

            "value": value,

            "unit": "inch",

            "quantity": extract_quantity(
                text
            ),

            "confidence": (
                round(
                    item["confidence"],
                    4
                )
                if
                item["confidence"]
                is not None
                else None
            ),

            "bbox": item.get(
                "bbox"
            )
        })

        measurement_id += 1

    return measurements


def process_pdf(
    pdf_path, output_path
):

    fitz.TOOLS.mupdf_display_errors(False)
    fitz.TOOLS.mupdf_display_warnings(False)
    fitz.TOOLS.mupdf_warnings()
    doc = fitz.open(
        pdf_path
    )
    opening_diagnostics = fitz.TOOLS.mupdf_warnings()

    ocr = create_ocr()

    result = {
        "source_pdf": (
            Path(
                pdf_path
            ).name
        ),
        "page_count": len(doc),
        "pages": []
    }

    total_pages = len(doc)

    for page_index in range(
        total_pages
    ):

        page_number = (
            page_index
            + 1
        )

        print()

        print(
            "=" * 60
        )

        print(
            f"Processing page "
            f"{page_number}/"
            f"{total_pages}"
        )

        print(
            "=" * 60
        )

        page = doc[
            page_index
        ]

        # -------------------------------------------------
        # Render ONCE.
        # -------------------------------------------------

        page_image = render_page(
            page,
            PAGE_DPI
        )
        page_diagnostics = fitz.TOOLS.mupdf_warnings()

        # -------------------------------------------------
        # OCR ONCE for the whole page.
        # OpenCV then works on selected smaller regions.
        # -------------------------------------------------

        full_ocr = run_ocr(
            ocr,
            page_image
        )

        page_result = {
            "page": page_number,
            "issues": ([f"MuPDF diagnostics on open: {opening_diagnostics}"]
                       if page_index == 0 and opening_diagnostics else [])
                      + ([f"MuPDF diagnostics on render: {page_diagnostics}"] if page_diagnostics else []),
            "cutout_found": False,
            "detection_method": None,
            "label": None,
            "measurements": [],
            "regions": []
        }

        # =================================================
        # METHOD 1:
        # MULTI-REGION HYBRID OCR + COMPUTER VISION
        #
        # Engineering panel drawings often contain several
        # DETAIL A/B/C/... regions on one page. Detect those
        # first instead of forcing the page into one crop.
        # =================================================

        cv_regions = process_cv_regions(
            ocr,
            page_image,
            full_ocr
        )

        useful_regions = [
            region
            for region in cv_regions
            if (
                region["measurements"]
                or region["geometry"]["circles"]
                or region["geometry"]["rectangles"]
                or region["geometry"]["lines"]
            )
        ]

        if useful_regions:

            print(
                f"Computer vision found "
                f"{len(useful_regions)} "
                f"drawing region(s)."
            )

            page_result[
                "cutout_found"
            ] = True

            page_result[
                "detection_method"
            ] = "hybrid_cv"

            page_result[
                "regions"
            ] = useful_regions

            # Keep a flattened measurement list for
            # compatibility with your existing JSON.
            flattened = []

            measurement_id = 1

            for region in useful_regions:

                for measurement in (
                    region["measurements"]
                ):

                    item = dict(
                        measurement
                    )

                    item[
                        "id"
                    ] = measurement_id

                    item[
                        "region"
                    ] = region["name"]

                    flattened.append(
                        item
                    )

                    measurement_id += 1

            page_result[
                "measurements"
            ] = flattened

            print(
                f"Measurements found: "
                f"{len(flattened)}"
            )

            result[
                "pages"
            ].append(
                page_result
            )

            save_progress(
                result,
                output_path
            )

            print(
                f"Progress saved after page "
                f"{page_number}"
            )

            continue

        # =================================================
        # METHOD 2:
        # SINGLE CUTOUT LABEL FALLBACK
        # =================================================

        label = find_cutout_label(
            full_ocr
        )

        if label is not None:

            print(
                f"Found label: "
                f"{label['text']}"
            )

            crop, crop_bbox = (
                crop_cutout_region(
                    page_image,
                    label
                )
            )

            crop_ocr = run_ocr(
                ocr,
                crop
            )

            measurements = (
                extract_dimensions_from_ocr(
                    crop_ocr
                )
            )

            geometry = detect_cv_geometry(
                page_image,
                crop_bbox
            )

            page_result[
                "cutout_found"
            ] = True

            page_result[
                "detection_method"
            ] = "label_cv"

            page_result[
                "label"
            ] = label["text"]

            page_result[
                "crop_bbox"
            ] = crop_bbox

            page_result[
                "measurements"
            ] = measurements

            page_result[
                "geometry"
            ] = geometry

            page_result[
                "all_crop_text"
            ] = crop_ocr

            print(
                f"Measurements found: "
                f"{len(measurements)}"
            )

            result[
                "pages"
            ].append(
                page_result
            )

            save_progress(
                result,
                output_path
            )

            print(
                f"Progress saved after page "
                f"{page_number}"
            )

            continue

        # =================================================
        # METHOD 3:
        # DIMENSION-CLUSTER FALLBACK
        # =================================================

        print(
            "No useful detail/cutout region found."
        )

        print(
            "Looking for dimension cluster..."
        )

        cluster = find_dimension_cluster(
            full_ocr
        )

        if cluster is None:

            print(
                "No dimension cluster found."
            )

            result[
                "pages"
            ].append(
                page_result
            )

            save_progress(
                result,
                output_path
            )

            print(
                f"Progress saved after page "
                f"{page_number}"
            )

            continue

        print(
            f"Dimension cluster found "
            f"with "
            f"{len(cluster['items'])} "
            f"dimension candidates."
        )

        dimension_items = (
            fix_vertical_dimensions(
                ocr,
                page_image,
                cluster["items"]
            )
        )

        measurements = (
            extract_dimensions_from_ocr(
                dimension_items
            )
        )

        geometry = detect_cv_geometry(
            page_image,
            cluster["bbox"]
        )

        page_result[
            "cutout_found"
        ] = True

        page_result[
            "detection_method"
        ] = "dimension_cluster_cv"

        page_result[
            "crop_bbox"
        ] = cluster["bbox"]

        page_result[
            "measurements"
        ] = measurements

        page_result[
            "geometry"
        ] = geometry

        page_result[
            "all_crop_text"
        ] = dimension_items

        print(
            f"Measurements found: "
            f"{len(measurements)}"
        )

        result[
            "pages"
        ].append(
            page_result
        )

        save_progress(
            result,
            output_path
        )

        print(
            f"Progress saved after page "
            f"{page_number}"
        )

    doc.close()

    return result
