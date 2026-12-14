"""OCR setup, result normalization, and vertical-text correction."""

import logging
import os
import math
from pathlib import Path
import tempfile

import cv2
import numpy as np

from config import MIN_CONFIDENCE
from parsing.dimensions import clean_text
from parsing.pdf_dimensions import parse_annotation

# PaddleOCR imports Matplotlib internally. Keep its cache in a writable
# location for CLI runs as well as the desktop application.
_mpl_cache = Path(tempfile.gettempdir()) / "pec-matplotlib-cache"
_mpl_cache.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(_mpl_cache))


# Part of the saved-OCR key (ocr/cache.py): changing a setting re-runs OCR.
OCR_SETTINGS = dict(
    lang="en",
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False,
)


def create_ocr():

    from paddleocr import PaddleOCR

    print("Loading PaddleOCR...")

    return PaddleOCR(**OCR_SETTINGS)


def get_result_dictionary(result):

    if hasattr(result, "json"):

        data = result.json

        if callable(data):
            data = data()

        return data

    if hasattr(result, "to_dict"):

        return result.to_dict()

    if isinstance(result, dict):

        return result

    raise RuntimeError("Could not convert PaddleOCR result.")


def polygon_to_bbox(poly):

    poly = np.array(poly)

    return {
        "x0": int(np.min(poly[:, 0])),
        "y0": int(np.min(poly[:, 1])),
        "x1": int(np.max(poly[:, 0])),
        "y1": int(np.max(poly[:, 1])),
    }


def run_ocr(ocr, image, min_confidence=MIN_CONFIDENCE):

    results = ocr.predict(image)

    detected = []

    for result in results:

        data = get_result_dictionary(result)

        if "res" in data:

            data = data["res"]

        texts = data.get("rec_texts", [])

        scores = data.get("rec_scores", [])

        polygons = data.get("rec_polys")
        if polygons is None:
            polygons = data.get("dt_polys")
        if polygons is None:
            polygons = []

        for i, text in enumerate(texts):

            score = float(scores[i]) if i < len(scores) else None

            if score is not None and (
                not math.isfinite(score) or not 0 <= score <= 1
            ):
                continue

            if score is not None and score < min_confidence:

                continue

            item = {"text": clean_text(text), "confidence": score}

            if i < len(polygons):

                item["bbox"] = polygon_to_bbox(polygons[i])

            detected.append(item)

    return detected


def is_vertical_bbox(bbox, ratio=2.0):

    width = bbox["x1"] - bbox["x0"]
    height = bbox["y1"] - bbox["y0"]

    if width <= 0:
        return False

    return height / width >= ratio


def _vertical_crops(page_image, item, padding=15):
    bbox = item["bbox"]

    height, width = page_image.shape[:2]

    x0 = min(width, max(0, bbox["x0"] - padding))

    y0 = min(height, max(0, bbox["y0"] - padding))

    x1 = max(0, min(width, bbox["x1"] + padding))

    y1 = max(0, min(height, bbox["y1"] + padding))

    crop = page_image[y0:y1, x0:x1]

    if crop.size == 0:
        return []
    return [
        cv2.rotate(crop, rotation)
        for rotation in (
            cv2.ROTATE_90_CLOCKWISE,
            cv2.ROTATE_90_COUNTERCLOCKWISE,
        )
    ]


def _read_vertical_words(ocr, page_image, items, progress):
    pipeline = getattr(ocr, "__dict__", {}).get("paddlex_pipeline")
    recognize = (
        getattr(pipeline, "text_rec_model", None)
        if pipeline is not None
        else None
    )
    if not callable(recognize):
        return {}
    vertical = [
        (i, item)
        for i, item in enumerate(items)
        if "bbox" in item and is_vertical_bbox(item["bbox"])
    ]
    readings = {}
    for offset in range(0, len(vertical), 16):
        positions, images = [], []
        for index, item in vertical[offset : offset + 16]:
            crops = _vertical_crops(page_image, item)
            if crops:
                positions.append(index)
                images.extend(crops)
        if not images:
            continue
        order = sorted(
            range(len(images)),
            key=lambda index: images[index].shape[1] / images[index].shape[0],
        )
        try:
            results = iter(
                recognize(
                    [images[index] for index in order], return_word_box=False
                )
            )
        except Exception:
            # The model may fail in any way; keep the first reading but leave a trace.
            logging.getLogger(__name__).warning(
                "vertical text OCR failed", exc_info=True
            )
            return {}
        found = [None] * len(images)
        for index in range(len(images)):
            if progress:
                progress(
                    f"reading vertical text crop {index + 1}/{len(images)}"
                )
            try:
                data = get_result_dictionary(next(results))
                data = data.get("res", data)
                score = float(data["rec_score"])
                if (
                    not isinstance(data["rec_text"], str)
                    or isinstance(data["rec_score"], bool)
                    or not math.isfinite(score)
                    or not 0 <= score <= 1
                ):
                    return {}
                found[order[index]] = {
                    "text": clean_text(data["rec_text"]),
                    "confidence": score,
                }
            except (
                KeyError,
                TypeError,
                ValueError,
                AttributeError,
                StopIteration,
                RuntimeError,
                ArithmeticError,
            ):
                return {}
        try:
            next(results)
        except StopIteration:
            pass
        except Exception:
            logging.getLogger(__name__).warning(
                "vertical text OCR failed", exc_info=True
            )
            return {}
        else:
            return {}
        for index, position in enumerate(positions):
            best = max(
                found[index * 2 : index * 2 + 2],
                key=lambda value: value["confidence"],
            )
            original = items[position]
            # shortcut: skip the slow full re-read when no reading has a digit;
            # a digit only the re-read would find is lost. Re-compare if dimensions go missing.
            seen = original["text"] + "".join(
                reading["text"] for reading in found[index * 2 : index * 2 + 2]
            )
            if not any(char.isdigit() for char in seen):
                readings[position] = original
            if not best["text"] or best["confidence"] < 0.95:
                continue
            if (
                best["confidence"] <= (original.get("confidence") or 0)
                and clean_text(best["text"]).upper()
                != clean_text(original["text"]).upper()
            ):
                continue
            original_value = parse_annotation(original["text"])
            new_value = parse_annotation(best["text"])
            if original_value != new_value and (
                original_value is not None or new_value is not None
            ):
                continue
            readings[position] = best
    return readings


def reocr_vertical_item(
    ocr, page_image, item, padding=15, *, progress=None, reading=None
):
    crops = _vertical_crops(page_image, item, padding)
    if not crops:
        return item

    results = [reading] if reading is not None else []
    if reading is None:
        for index, crop in enumerate(crops, 1):
            if progress:
                progress(f"rotation retry {index}/2")
            results.extend(run_ocr(ocr, crop))

    if not results:
        return item

    # Pick highest confidence result
    best = max(
        results,
        key=lambda x: (x["confidence"] if x["confidence"] is not None else 0),
    )

    if (
        not best["text"]
        or best["confidence"] is None
        or best["confidence"] <= (item.get("confidence") or 0)
    ):
        return item

    corrected = item.copy()

    corrected["original_text"] = item["text"]

    corrected["text"] = best["text"]

    corrected["vertical_reocr"] = True

    corrected["confidence"] = best["confidence"]

    return corrected


def fix_vertical_dimensions(ocr, page_image, items, *, progress=None):

    corrected = []
    readings = _read_vertical_words(ocr, page_image, items, progress)

    for index, item in enumerate(items, 1):

        if "bbox" in item and is_vertical_bbox(item["bbox"]):

            item = reocr_vertical_item(
                ocr,
                page_image,
                item,
                progress=(
                    lambda message: progress(
                        f"vertical text {index}/{len(items)}; {message}"
                    )
                )
                if progress
                else None,
                reading=readings.get(index - 1),
            )

        corrected.append(item)

    return corrected
