"""OpenCV line, circle, and rectangle detection."""

import cv2
import numpy as np

from config import (
    CV_CANNY_HIGH,
    CV_CANNY_LOW,
    CV_MAX_CIRCLES_PER_REGION,
    CV_MAX_LINES_PER_REGION,
    CV_MAX_LINE_GAP,
    CV_MAX_RECTANGLES_PER_REGION,
    CV_MIN_CONTOUR_AREA,
    CV_MIN_LINE_LENGTH,
)
from utils.geometry import clamp_bbox


def _dedupe_lines(lines, tolerance=8):

    unique = []

    for line in lines:

        x1 = line["x1"]
        y1 = line["y1"]
        x2 = line["x2"]
        y2 = line["y2"]

        duplicate = False

        for other in unique:

            direct = (
                abs(x1 - other["x1"]) <= tolerance
                and abs(y1 - other["y1"]) <= tolerance
                and abs(x2 - other["x2"]) <= tolerance
                and abs(y2 - other["y2"]) <= tolerance
            )

            reverse = (
                abs(x1 - other["x2"]) <= tolerance
                and abs(y1 - other["y2"]) <= tolerance
                and abs(x2 - other["x1"]) <= tolerance
                and abs(y2 - other["y1"]) <= tolerance
            )

            if direct or reverse:
                duplicate = True
                break

        if not duplicate:
            unique.append(line)

    return unique


def detect_cv_geometry(
    page_image,
    region_bbox
):
    """
    Detect generic engineering geometry inside one candidate region.

    This does NOT try to decide what a dimension means yet.
    It gives the parser spatial evidence:
      - straight line segments
      - rectangular contours
      - circular contours / possible holes
    """

    bbox = clamp_bbox(
        region_bbox,
        page_image.shape
    )

    crop = page_image[
        bbox["y0"]:bbox["y1"],
        bbox["x0"]:bbox["x1"]
    ]

    if crop.size == 0:
        return {
            "lines": [],
            "rectangles": [],
            "circles": [],
        }

    gray = cv2.cvtColor(
        crop,
        cv2.COLOR_BGR2GRAY
    )

    # -----------------------------------------------------
    # Straight lines
    # -----------------------------------------------------

    edges = cv2.Canny(
        gray,
        CV_CANNY_LOW,
        CV_CANNY_HIGH
    )

    hough = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 180,
        threshold=45,
        minLineLength=CV_MIN_LINE_LENGTH,
        maxLineGap=CV_MAX_LINE_GAP
    )

    lines = []

    if hough is not None:

        for raw in hough[
            :CV_MAX_LINES_PER_REGION
        ]:

            coordinates = np.asarray(
                raw
            ).reshape(-1)

            if coordinates.size != 4:
                continue

            x1, y1, x2, y2 = map(
                int,
                coordinates
            )

            length = (
                (x2 - x1) ** 2
                + (y2 - y1) ** 2
            ) ** 0.5

            angle = np.degrees(
                np.arctan2(
                    y2 - y1,
                    x2 - x1
                )
            )

            lines.append({
                "x1": x1 + bbox["x0"],
                "y1": y1 + bbox["y0"],
                "x2": x2 + bbox["x0"],
                "y2": y2 + bbox["y0"],
                "length_px": round(
                    float(length),
                    2
                ),
                "angle_deg": round(
                    float(angle),
                    2
                ),
            })

    lines = _dedupe_lines(lines)

    # -----------------------------------------------------
    # Closed shapes: rectangles and circles
    # -----------------------------------------------------

    _, binary = cv2.threshold(
        gray,
        0,
        255,
        cv2.THRESH_BINARY_INV
        + cv2.THRESH_OTSU
    )

    contours, _ = cv2.findContours(
        binary,
        cv2.RETR_LIST,
        cv2.CHAIN_APPROX_SIMPLE
    )

    rectangles = []
    circles = []

    for contour in contours:

        area = cv2.contourArea(
            contour
        )

        if area < CV_MIN_CONTOUR_AREA:
            continue

        perimeter = cv2.arcLength(
            contour,
            True
        )

        if perimeter <= 0:
            continue

        approx = cv2.approxPolyDP(
            contour,
            0.02 * perimeter,
            True
        )

        x, y, w, h = cv2.boundingRect(
            contour
        )

        # Ignore giant region-border-like shapes.
        if (
            w >= crop.shape[1] * 0.95
            and
            h >= crop.shape[0] * 0.95
        ):
            continue

        if (
            len(approx) == 4
            and w >= 12
            and h >= 12
            and len(rectangles)
            < CV_MAX_RECTANGLES_PER_REGION
        ):

            rectangles.append({
                "bbox": {
                    "x0": x + bbox["x0"],
                    "y0": y + bbox["y0"],
                    "x1": x + w + bbox["x0"],
                    "y1": y + h + bbox["y0"],
                },
                "width_px": int(w),
                "height_px": int(h),
                "area_px": round(
                    float(area),
                    2
                ),
            })

        circularity = (
            4
            * np.pi
            * area
            / (perimeter ** 2)
        )

        aspect = (
            w / h
            if h > 0
            else 0
        )

        if (
            0.72 <= circularity <= 1.15
            and 0.75 <= aspect <= 1.25
            and w >= 8
            and h >= 8
            and len(circles)
            < CV_MAX_CIRCLES_PER_REGION
        ):

            (cx, cy), radius = (
                cv2.minEnclosingCircle(
                    contour
                )
            )

            circles.append({
                "center": {
                    "x": round(
                        float(
                            cx + bbox["x0"]
                        ),
                        2
                    ),
                    "y": round(
                        float(
                            cy + bbox["y0"]
                        ),
                        2
                    ),
                },
                "radius_px": round(
                    float(radius),
                    2
                ),
                "diameter_px": round(
                    float(radius * 2),
                    2
                ),
                "circularity": round(
                    float(circularity),
                    3
                ),
            })

    return {
        "lines": lines,
        "rectangles": rectangles,
        "circles": circles,
    }


def geometry_bbox_from_detection(geometry):
    """Return the bounds of detected drawing geometry in page pixels."""

    xs = []
    ys = []

    for line in geometry["lines"]:
        xs.extend([line["x1"], line["x2"]])
        ys.extend([line["y1"], line["y2"]])

    for rectangle in geometry["rectangles"]:
        bbox = rectangle["bbox"]
        xs.extend([bbox["x0"], bbox["x1"]])
        ys.extend([bbox["y0"], bbox["y1"]])

    for circle in geometry["circles"]:
        center = circle["center"]
        radius = circle["radius_px"]
        xs.extend([
            center["x"] - radius,
            center["x"] + radius,
        ])
        ys.extend([
            center["y"] - radius,
            center["y"] + radius,
        ])

    if not xs or not ys:
        return None

    return {
        "x0": int(np.floor(min(xs))),
        "y0": int(np.floor(min(ys))),
        "x1": int(np.ceil(max(xs))),
        "y1": int(np.ceil(max(ys))),
    }
