"""OCR setup, result normalization, and vertical-text correction."""

import os
from pathlib import Path
import tempfile

import cv2
import numpy as np

from config import MIN_CONFIDENCE
from parsing.dimensions import clean_text


# PaddleOCR imports Matplotlib internally. Keep its cache in a writable
# location for CLI runs as well as the desktop application.
_mpl_cache = Path(tempfile.gettempdir()) / "pec-matplotlib-cache"
_mpl_cache.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(_mpl_cache))


def create_ocr():

    from paddleocr import PaddleOCR

    print(
        "Loading PaddleOCR..."
    )

    return PaddleOCR(
        lang="en",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False
    )


def get_result_dictionary(result):

    if hasattr(
        result,
        "json"
    ):

        data = result.json

        if callable(data):
            data = data()

        return data

    if hasattr(
        result,
        "to_dict"
    ):

        return result.to_dict()

    if isinstance(
        result,
        dict
    ):

        return result

    raise RuntimeError(
        "Could not convert PaddleOCR result."
    )


def polygon_to_bbox(poly):

    poly = np.array(poly)

    return {
        "x0": int(
            np.min(
                poly[:, 0]
            )
        ),
        "y0": int(
            np.min(
                poly[:, 1]
            )
        ),
        "x1": int(
            np.max(
                poly[:, 0]
            )
        ),
        "y1": int(
            np.max(
                poly[:, 1]
            )
        )
    }


def run_ocr(
    ocr,
    image,
    min_confidence=MIN_CONFIDENCE
):

    results = ocr.predict(
        image
    )

    detected = []

    for result in results:

        data = get_result_dictionary(
            result
        )

        if "res" in data:

            data = data["res"]

        texts = data.get(
            "rec_texts",
            []
        )

        scores = data.get(
            "rec_scores",
            []
        )

        polygons = data.get("rec_polys")
        if polygons is None:
            polygons = data.get("dt_polys")
        if polygons is None:
            polygons = []

        for i, text in enumerate(texts):

            score = (
                float(
                    scores[i]
                )
                if i < len(scores)
                else None
            )

            if (
                score is not None
                and
                score < min_confidence
            ):

                continue

            item = {
                "text": clean_text(
                    text
                ),
                "confidence": score
            }

            if i < len(polygons):

                item["bbox"] = (
                    polygon_to_bbox(
                        polygons[i]
                    )
                )

            detected.append(
                item
            )

    return detected


def is_vertical_bbox(bbox, ratio=2.0):

    width = bbox["x1"] - bbox["x0"]
    height = bbox["y1"] - bbox["y0"]

    if width <= 0:
        return False

    return height / width >= ratio


def reocr_vertical_item(
    ocr,
    page_image,
    item,
    padding=15
):

    bbox = item["bbox"]

    height, width = page_image.shape[:2]

    x0 = max(
        0,
        bbox["x0"] - padding
    )

    y0 = max(
        0,
        bbox["y0"] - padding
    )

    x1 = min(
        width,
        bbox["x1"] + padding
    )

    y1 = min(
        height,
        bbox["y1"] + padding
    )

    crop = page_image[
        y0:y1,
        x0:x1
    ]

    # Rotate clockwise
    rotated = cv2.rotate(
        crop,
        cv2.ROTATE_90_CLOCKWISE
    )

    results = run_ocr(
        ocr,
        rotated
    )

    if not results:
        return item

    # Pick highest confidence result
    best = max(
        results,
        key=lambda x: (
            x["confidence"]
            if x["confidence"] is not None
            else 0
        )
    )

    corrected = item.copy()

    corrected["original_text"] = (
        item["text"]
    )

    corrected["text"] = (
        best["text"]
    )

    corrected["vertical_reocr"] = True

    corrected["confidence"] = (
        best["confidence"]
    )

    return corrected


def fix_vertical_dimensions(
    ocr,
    page_image,
    items
):

    corrected = []

    for item in items:

        if (
            "bbox" in item
            and is_vertical_bbox(
                item["bbox"]
            )
        ):

            item = reocr_vertical_item(
                ocr,
                page_image,
                item
            )

        corrected.append(
            item
        )

    return corrected
