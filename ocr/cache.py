"""Reject damaged raw OCR caches before drawing parsers consume them."""

from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace


def read_cached_items(path, digest):
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict) or saved.get("source_digest") != digest:
            return None
        items = saved["items"]
        if not isinstance(items, list):
            return None
        for item in items:
            if not isinstance(item, dict) or not isinstance(
                item.get("text"), str
            ):
                return None
            if "bbox" in item:
                box = item["bbox"]
                if not isinstance(box, dict) or any(
                    type(box.get(key)) not in (int, float)
                    or not math.isfinite(box[key])
                    for key in ("x0", "y0", "x1", "y1")
                ):
                    return None
            confidence = item.get("confidence")
            if confidence is not None and (
                type(confidence) not in (int, float)
                or not math.isfinite(confidence)
            ):
                return None
        return items
    except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        return None


@lru_cache(maxsize=1)
def ocr_identity():
    """What decides the model's raw output; deliberately no code hash."""
    from importlib.metadata import PackageNotFoundError, version
    from ocr.engine import OCR_SETTINGS

    versions = {}
    for name in ("paddleocr", "paddlepaddle", "paddlex"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = None
    return json.dumps(["raw-ocr-v1", OCR_SETTINGS, versions], sort_keys=True)


def _key(kind, image):
    import numpy as np

    image = np.ascontiguousarray(image)
    digest = hashlib.sha256(ocr_identity().encode())
    digest.update(f"|{kind}|{image.dtype}|{image.shape}|".encode())
    digest.update(image.tobytes())
    return digest.hexdigest()


def _number(value):
    # abs(...) < 1e308 rejects NaN, infinity and ints too big for a float.
    return type(value) in (int, float) and abs(value) < 1e308


def _valid_page(result):
    return isinstance(result, list) and all(
        isinstance(page, dict)
        and isinstance(page.get("rec_texts"), list)
        and all(isinstance(text, str) for text in page["rec_texts"])
        and isinstance(page.get("rec_scores"), list)
        and all(_number(score) for score in page["rec_scores"])
        and isinstance(page.get("rec_polys"), list)
        and len(page["rec_texts"]) == len(page["rec_scores"]) == len(page["rec_polys"])
        and all(
            isinstance(poly, list)
            and poly
            and all(
                isinstance(point, list)
                and len(point) == 2
                and all(_number(v) for v in point)
                for point in poly
            )
            for poly in page["rec_polys"]
        )
        for page in result
    )


def _valid_crop(result):
    return (
        isinstance(result, dict)
        and isinstance(result.get("rec_text"), str)
        and _number(result.get("rec_score"))
    )


class CachedOcr:
    """PaddleOCR stand-in that saves the model's raw output by input pixels.

    Confidence filtering, clean_text, vertical fixes and dimension parsing run
    again on every read, so editing that code never discards saved OCR.
    ``load`` returns the real model and is called only on a miss.
    Entries unused for 30 days are removed by prune_stale_pdf_cache.
    """

    def __init__(self, directory, load, on_hit=None):
        self.directory = Path(directory) if directory else None
        self._load = load
        self._on_hit = on_hit
        self._memory = {}
        self.paddlex_pipeline = SimpleNamespace(text_rec_model=self._recognize)

    def _read(self, key, valid):
        result = self._memory.get(key)
        if result is None and self.directory:
            try:
                path = self.directory / f"{key}.json"
                saved = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(saved, dict) and saved.get("key") == key:
                    result = saved.get("result")
                    path.touch()  # use keeps it from the monthly prune
            except (OSError, ValueError, RecursionError):
                pass
        return result if valid(result) else None

    def _save(self, key, result):
        self._memory[key] = result
        if not self.directory:
            return
        from output.serialization import atomic_write

        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            atomic_write(
                self.directory / f"{key}.json",
                lambda stream: json.dump({"key": key, "result": result}, stream),
                mode="w",
                encoding="utf-8",
            )
        except OSError:
            pass  # A failed cache write must not fail the OCR itself.

    def predict(self, image):
        key = _key("page", image)
        result = self._read(key, _valid_page)
        if result is not None:
            if self._on_hit:
                self._on_hit()
            return result
        import numpy as np
        from ocr.engine import get_result_dictionary

        result = []
        for raw in self._load().predict(image):
            data = get_result_dictionary(raw)
            data = data.get("res", data)
            polys = data.get("rec_polys")
            if polys is None:
                polys = data.get("dt_polys")
            result.append(
                {
                    "rec_texts": [str(text) for text in data.get("rec_texts", [])],
                    "rec_scores": [
                        float(score) for score in data.get("rec_scores", [])
                    ],
                    "rec_polys": [
                        np.asarray(poly).tolist() for poly in (polys if polys is not None else [])
                    ],
                }
            )
        if _valid_page(result):
            self._save(key, result)
        return result

    def _recognize(self, images, **options):
        keys = [_key("crop", image) for image in images]
        results = [self._read(key, _valid_crop) for key in keys]
        missing = [i for i, result in enumerate(results) if result is None]
        if missing:
            from ocr.engine import get_result_dictionary

            pipeline = getattr(self._load(), "__dict__", {}).get("paddlex_pipeline")
            recognize = getattr(pipeline, "text_rec_model", None)
            if not callable(recognize):
                raise RuntimeError("OCR model has no text recognizer")
            fresh = list(recognize([images[i] for i in missing], **options))
            if len(fresh) != len(missing):
                raise RuntimeError("text recognizer returned the wrong count")
            for index, raw in zip(missing, fresh):
                data = get_result_dictionary(raw)
                data = data.get("res", data)
                results[index] = data
                if isinstance(data.get("rec_text"), str):
                    try:
                        saved = {
                            "rec_text": data["rec_text"],
                            "rec_score": float(data["rec_score"]),
                        }
                    except (KeyError, TypeError, ValueError):
                        continue
                    self._save(keys[index], saved)
        elif self._on_hit:
            self._on_hit()
        return iter(results)
