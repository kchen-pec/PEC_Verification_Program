"""Backward-compatible API and executable entry point.

Implementation is organized by responsibility in the project packages.
"""

from config import (
    CLUSTER_DISTANCE,
    CUTOUT_KEYWORDS,
    CUTOUT_REGION_X_PADDING,
    CUTOUT_REGION_Y_PADDING,
    CV_CANNY_HIGH,
    CV_CANNY_LOW,
    CV_MAX_CIRCLES_PER_REGION,
    CV_MAX_LINES_PER_REGION,
    CV_MAX_LINE_GAP,
    CV_MAX_RECTANGLES_PER_REGION,
    CV_MIN_CONTOUR_AREA,
    CV_MIN_LINE_LENGTH,
    DETAIL_REGION_BOTTOM,
    DETAIL_REGION_TOP,
    DETAIL_REGION_X_PADDING,
    DIMENSION_EXCLUDE_PHRASES,
    DIMENSION_PATTERNS,
    LABEL_EXCLUDE_PHRASES,
    MIN_CLUSTER_DIMENSIONS,
    MIN_CONFIDENCE,
    PAGE_DPI,
)
from detection.geometry import (
    _dedupe_lines,
    detect_cv_geometry,
    geometry_bbox_from_detection,
)
from detection.regions import (
    assign_measurements_to_regions,
    build_drawing_regions,
    crop_cutout_region,
    crop_dimension_cluster,
    find_all_cutout_labels,
    find_cutout_label,
    find_detail_labels,
    find_dimension_cluster,
    is_table_like_cluster,
)
from main import main
from ocr.engine import (
    create_ocr,
    fix_vertical_dimensions,
    get_result_dictionary,
    is_vertical_bbox,
    polygon_to_bbox,
    reocr_vertical_item,
    run_ocr,
)
from output.serialization import save_progress
from parsing.dimensions import (
    classify_dimension,
    clean_text,
    extract_quantity,
    extract_value,
    fraction_to_float,
    is_bad_label,
    is_date,
    is_dimension_note,
    looks_like_dimension,
)
from pdf.rendering import render_page
from pipeline.processor import (
    extract_dimensions_from_ocr,
    process_cv_regions,
    process_pdf,
)
from utils.geometry import (
    bbox_center,
    bbox_intersects,
    clamp_bbox,
    distance_between_points,
    item_center,
    items_in_bbox,
    merge_bboxes,
    scale_bbox,
)


if __name__ == "__main__":
    main()
