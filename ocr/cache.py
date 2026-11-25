"""Reject damaged raw OCR caches before drawing parsers consume them."""

import json
import math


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
    except (OSError, ValueError, KeyError, TypeError):
        return None
