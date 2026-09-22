"""Drawing-region, cutout-label, and dimension-cluster detection."""

import re

from config import (
    CLUSTER_DISTANCE,
    CUTOUT_KEYWORDS,
    CUTOUT_REGION_X_PADDING,
    CUTOUT_REGION_Y_PADDING,
    DETAIL_REGION_BOTTOM,
    DETAIL_REGION_TOP,
    DETAIL_REGION_X_PADDING,
    MIN_CLUSTER_DIMENSIONS,
)
from parsing.dimensions import clean_text, extract_value, is_bad_label, looks_like_dimension
from utils.geometry import (
    bbox_center,
    clamp_bbox,
    distance_between_points,
    item_center,
    merge_bboxes,
)


def find_cutout_label(
    ocr_items
):

    candidates = []

    for item in ocr_items:

        text = clean_text(
            item["text"]
        )

        upper = text.upper()

        if is_bad_label(text):
            continue

        for keyword in CUTOUT_KEYWORDS:

            if keyword in upper:

                candidates.append({
                    "item": item,
                    "keyword": keyword
                })

    if not candidates:
        return None

    return candidates[0]["item"]


def assign_measurements_to_regions(
    measurements,
    regions
):
    """
    Give every measurement to its single nearest drawing region.

    Region crops may overlap, but ownership does not: choosing one
    nearest center creates a Voronoi-style partition of the page.
    """

    for region in regions:
        region["measurements"] = []

    for measurement in measurements:

        if not measurement.get("bbox"):
            continue

        measurement_center = bbox_center(
            measurement["bbox"]
        )

        best_region = None
        best_distance = float("inf")

        for region in regions:

            ownership_bbox = region.get(
                "geometry_bbox"
            ) or region["bbox"]

            region_center = bbox_center(
                ownership_bbox
            )

            distance = distance_between_points(
                measurement_center,
                region_center
            )

            if distance < best_distance:
                best_distance = distance
                best_region = region

        if best_region is not None:

            assigned = measurement.copy()
            assigned["region"] = best_region["name"]

            best_region["measurements"].append(
                assigned
            )

    return regions


def is_table_like_cluster(cluster):
    """
    Reject clusters that look like a table column rather than
    a dimensional drawing.
    """

    if len(cluster) < 4:
        return False

    centers = [
        bbox_center(item["bbox"])
        for item in cluster
    ]

    xs = [
        center[0]
        for center in centers
    ]

    ys = [
        center[1]
        for center in centers
    ]

    x_span = max(xs) - min(xs)
    y_span = max(ys) - min(ys)

    values = []

    for item in cluster:

        value = extract_value(
            item["text"]
        )

        if value is not None:
            values.append(value)

    if not values:
        return False

    unique_values = set(
        round(value, 4)
        for value in values
    )

    # -----------------------------------------------------
    # Strong table pattern:
    #
    # - narrow horizontally
    # - tall vertically
    # - many measurements
    # - very few unique values
    # -----------------------------------------------------

    if (
        len(cluster) >= 6
        and
        x_span < 150
        and
        y_span > 300
        and
        len(unique_values) <= 4
    ):
        return True

    return False


def find_dimension_cluster(
    ocr_items,
    distance_threshold=CLUSTER_DISTANCE,
    min_dimensions=MIN_CLUSTER_DIMENSIONS
):
    """
    Find compact spatial groups of dimension-like OCR items.

    The best cluster is chosen based on:
    - number of dimensions
    - how compact the cluster is

    This helps avoid selecting a huge section of the page.
    """

    dimension_items = []

    # -----------------------------------------------------
    # Keep only OCR items that look like dimensions
    # -----------------------------------------------------

    for item in ocr_items:

        if "bbox" not in item:
            continue

        text = item["text"]

        if not looks_like_dimension(text):
            continue

        value = extract_value(text)

        if value is None:
            continue

        dimension_items.append(item)

    if len(dimension_items) < min_dimensions:
        return None

    # -----------------------------------------------------
    # Build clusters
    # -----------------------------------------------------

    clusters = []
    used = set()

    for i, item in enumerate(dimension_items):

        if i in used:
            continue

        cluster = [item]
        used.add(i)

        changed = True

        while changed:

            changed = False

            for j, candidate in enumerate(dimension_items):

                if j in used:
                    continue

                candidate_center = bbox_center(
                    candidate["bbox"]
                )

                for existing in cluster:

                    existing_center = bbox_center(
                        existing["bbox"]
                    )

                    dx = (
                        candidate_center[0]
                        - existing_center[0]
                    )

                    dy = (
                        candidate_center[1]
                        - existing_center[1]
                    )

                    distance = (
                        dx ** 2
                        + dy ** 2
                    ) ** 0.5

                    if distance <= distance_threshold:

                        cluster.append(candidate)

                        used.add(j)

                        changed = True

                        break

        clusters.append(cluster)

    # -----------------------------------------------------
    # Remove very small clusters
    # -----------------------------------------------------

    clusters = [
        cluster
        for cluster in clusters
        if len(cluster) >= min_dimensions
    ]

    # -----------------------------------------------------
    # Remove table-like clusters
    # -----------------------------------------------------

    clusters = [
        cluster
        for cluster in clusters
        if not is_table_like_cluster(cluster)
    ]

    if not clusters:
        return None

    # -----------------------------------------------------
    # Score the selected cluster for result metadata
    # -----------------------------------------------------

    def cluster_score(cluster):

        x0 = min(
            item["bbox"]["x0"]
            for item in cluster
        )

        y0 = min(
            item["bbox"]["y0"]
            for item in cluster
        )

        x1 = max(
            item["bbox"]["x1"]
            for item in cluster
        )

        y1 = max(
            item["bbox"]["y1"]
            for item in cluster
        )

        width = max(
            x1 - x0,
            1
        )

        height = max(
            y1 - y0,
            1
        )

        area = width * height

        # Multiply so score is easier to inspect/debug
        return (
            len(cluster) * 1_000_000
            / area
        )

    # -----------------------------------------------------
    # Pick the largest actual drawing cluster
    # -----------------------------------------------------

    best_cluster = max(
        clusters,
        key=len
    )

    # -----------------------------------------------------
    # Create bounding box around selected cluster
    # -----------------------------------------------------

    x0 = min(
        item["bbox"]["x0"]
        for item in best_cluster
    )

    y0 = min(
        item["bbox"]["y0"]
        for item in best_cluster
    )

    x1 = max(
        item["bbox"]["x1"]
        for item in best_cluster
    )

    y1 = max(
        item["bbox"]["y1"]
        for item in best_cluster
    )

    return {
        "items": best_cluster,

        "bbox": {
            "x0": x0,
            "y0": y0,
            "x1": x1,
            "y1": y1
        },

        "score": cluster_score(
            best_cluster
        )
    }


def crop_cutout_region(
    image,
    label
):

    bbox = label[
        "bbox"
    ]

    x0 = bbox["x0"]
    y0 = bbox["y0"]
    x1 = bbox["x1"]
    y1 = bbox["y1"]

    height, width = (
        image.shape[:2]
    )

    LEFT = 200
    RIGHT = 800
    TOP = 150
    BOTTOM = 1000

    crop_x0 = max(
        0,
        x0 - LEFT
    )

    crop_y0 = max(
        0,
        y0 - TOP
    )

    crop_x1 = min(
        width,
        x1 + RIGHT
    )

    crop_y1 = min(
        height,
        y1 + BOTTOM
    )

    crop = image[
        crop_y0:crop_y1,
        crop_x0:crop_x1
    ]

    return crop, {
        "x0": crop_x0,
        "y0": crop_y0,
        "x1": crop_x1,
        "y1": crop_y1
    }


def crop_dimension_cluster(
    image,
    cluster_bbox,
    padding=250
):

    height, width = (
        image.shape[:2]
    )

    x0 = max(
        0,
        cluster_bbox["x0"]
        - padding
    )

    y0 = max(
        0,
        cluster_bbox["y0"]
        - padding
    )

    x1 = min(
        width,
        cluster_bbox["x1"]
        + padding
    )

    y1 = min(
        height,
        cluster_bbox["y1"]
        + padding
    )

    crop = image[
        y0:y1,
        x0:x1
    ]

    return crop, {
        "x0": x0,
        "y0": y0,
        "x1": x1,
        "y1": y1
    }


def find_detail_labels(ocr_items):
    """
    Find OCR labels such as DETAIL A, DETAIL B, etc.
    Also supports the case where OCR reads DETAIL and the letter
    as two nearby boxes.
    """

    labels = []

    # Direct matches first.
    for item in ocr_items:

        if "bbox" not in item:
            continue

        upper = clean_text(item["text"]).upper()

        # A real detail marker is a short standalone label. Using a
        # substring match here also finds revision sentences such as
        # "Detail A, updated for..." and creates false regions.
        match = re.fullmatch(
            r"DETAIL\s*([A-Z])",
            upper
        )

        if match:

            labels.append({
                "name": f"DETAIL {match.group(1)}",
                "bbox": item["bbox"],
                "source_items": [item],
            })

    # Pair "DETAIL" with a nearby one-letter OCR item.
    detail_words = [
        item
        for item in ocr_items
        if (
            "bbox" in item
            and clean_text(item["text"]).upper() == "DETAIL"
        )
    ]

    letters = [
        item
        for item in ocr_items
        if (
            "bbox" in item
            and re.fullmatch(
                r"[A-Z]",
                clean_text(item["text"]).upper()
            )
        )
    ]

    for detail_item in detail_words:

        dx, dy = item_center(detail_item)

        best = None
        best_distance = None

        for letter in letters:

            lx, ly = item_center(letter)

            # Most DETAIL labels are horizontal.
            if abs(ly - dy) > 60:
                continue

            if lx < dx:
                continue

            distance = ((lx - dx) ** 2 + (ly - dy) ** 2) ** 0.5

            if distance > 180:
                continue

            if best_distance is None or distance < best_distance:
                best = letter
                best_distance = distance

        if best is not None:

            name = (
                "DETAIL "
                + clean_text(best["text"]).upper()
            )

            bbox = {
                "x0": min(
                    detail_item["bbox"]["x0"],
                    best["bbox"]["x0"]
                ),
                "y0": min(
                    detail_item["bbox"]["y0"],
                    best["bbox"]["y0"]
                ),
                "x1": max(
                    detail_item["bbox"]["x1"],
                    best["bbox"]["x1"]
                ),
                "y1": max(
                    detail_item["bbox"]["y1"],
                    best["bbox"]["y1"]
                ),
            }

            labels.append({
                "name": name,
                "bbox": bbox,
                "source_items": [
                    detail_item,
                    best
                ],
            })

    # Deduplicate by name + location.
    deduped = []

    for label in labels:

        cx, cy = bbox_center(label["bbox"])

        duplicate = False

        for existing in deduped:

            ex, ey = bbox_center(existing["bbox"])

            if (
                label["name"] == existing["name"]
                and abs(cx - ex) < 80
                and abs(cy - ey) < 80
            ):
                duplicate = True
                break

        if not duplicate:
            deduped.append(label)

    return deduped


def find_all_cutout_labels(ocr_items):
    """
    Return short CUTOUT callouts only.
    This deliberately rejects long tolerance/note sentences.
    """

    labels = []

    for item in ocr_items:

        if "bbox" not in item:
            continue

        text = clean_text(item["text"])
        upper = text.upper()

        if is_bad_label(text):
            continue

        if "CUTOUT" not in upper:
            continue

        # Do not treat long note sentences as cutout callouts.
        if len(text) > 40:
            continue

        labels.append(item)

    return labels


def build_drawing_regions(
    ocr_items,
    image_shape
):
    """
    Prefer explicit DETAIL A/B/C... labels.
    If none are found, fall back to multiple CUTOUT callouts.
    """

    detail_labels = find_detail_labels(
        ocr_items
    )

    regions = []

    if detail_labels:

        for label in detail_labels:

            bbox = label["bbox"]

            region_bbox = clamp_bbox(
                {
                    "x0": (
                        bbox["x0"]
                        - DETAIL_REGION_X_PADDING
                    ),
                    "y0": (
                        bbox["y0"]
                        - DETAIL_REGION_TOP
                    ),
                    "x1": (
                        bbox["x1"]
                        + DETAIL_REGION_X_PADDING
                    ),
                    "y1": (
                        bbox["y1"]
                        + DETAIL_REGION_BOTTOM
                    ),
                },
                image_shape
            )

            regions.append({
                "name": label["name"],
                "bbox": region_bbox,
                "source": "detail_label",
            })

        return regions

    cutout_labels = find_all_cutout_labels(
        ocr_items
    )

    if not cutout_labels:
        return []

    boxes = []

    for item in cutout_labels:

        bbox = item["bbox"]

        boxes.append(
            clamp_bbox(
                {
                    "x0": (
                        bbox["x0"]
                        - CUTOUT_REGION_X_PADDING
                    ),
                    "y0": (
                        bbox["y0"]
                        - CUTOUT_REGION_Y_PADDING
                    ),
                    "x1": (
                        bbox["x1"]
                        + CUTOUT_REGION_X_PADDING
                    ),
                    "y1": (
                        bbox["y1"]
                        + CUTOUT_REGION_Y_PADDING
                    ),
                },
                image_shape
            )
        )

    boxes = merge_bboxes(
        boxes,
        gap=60
    )

    for index, bbox in enumerate(
        boxes,
        start=1
    ):

        regions.append({
            "name": f"CUTOUT REGION {index}",
            "bbox": bbox,
            "source": "cutout_label",
        })

    return regions
