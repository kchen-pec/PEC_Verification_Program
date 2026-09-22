"""Bounding-box and coordinate helpers."""




def bbox_center(bbox):

    return (
        (
            bbox["x0"]
            + bbox["x1"]
        ) / 2,

        (
            bbox["y0"]
            + bbox["y1"]
        ) / 2
    )


def distance_between_points(a, b):

    return (
        (a[0] - b[0]) ** 2
        +
        (a[1] - b[1]) ** 2
    ) ** 0.5


def clamp_bbox(bbox, image_shape):

    height, width = image_shape[:2]

    return {
        "x0": max(0, min(width, int(bbox["x0"]))),
        "y0": max(0, min(height, int(bbox["y0"]))),
        "x1": max(0, min(width, int(bbox["x1"]))),
        "y1": max(0, min(height, int(bbox["y1"]))),
    }


def bbox_intersects(a, b, gap=0):

    return not (
        a["x1"] + gap < b["x0"]
        or b["x1"] + gap < a["x0"]
        or a["y1"] + gap < b["y0"]
        or b["y1"] + gap < a["y0"]
    )


def merge_bboxes(boxes, gap=40):

    boxes = [dict(box) for box in boxes]
    merged = []

    while boxes:

        current = boxes.pop(0)
        changed = True

        while changed:
            changed = False
            remaining = []

            for other in boxes:

                if bbox_intersects(current, other, gap=gap):

                    current = {
                        "x0": min(current["x0"], other["x0"]),
                        "y0": min(current["y0"], other["y0"]),
                        "x1": max(current["x1"], other["x1"]),
                        "y1": max(current["y1"], other["y1"]),
                    }

                    changed = True

                else:
                    remaining.append(other)

            boxes = remaining

        merged.append(current)

    return merged


def item_center(item):

    return bbox_center(item["bbox"])


def items_in_bbox(ocr_items, bbox):

    selected = []

    for item in ocr_items:

        if "bbox" not in item:
            continue

        cx, cy = item_center(item)

        if (
            bbox["x0"] <= cx <= bbox["x1"]
            and
            bbox["y0"] <= cy <= bbox["y1"]
        ):
            selected.append(item)

    return selected


def scale_bbox(
    bbox,
    scale
):

    return {
        "x0": int(
            bbox["x0"]
            * scale
        ),

        "y0": int(
            bbox["y0"]
            * scale
        ),

        "x1": int(
            bbox["x1"]
            * scale
        ),

        "y1": int(
            bbox["y1"]
            * scale
        )
    }
