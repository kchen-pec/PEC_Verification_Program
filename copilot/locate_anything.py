"""Review-only LocateAnything client for an OpenAI-compatible model server."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from PIL import Image


BOX_PATTERN = re.compile(
    r"(?:<ref>(?P<label>.*?)</ref>\s*)?"
    r"<box>\s*<?(?P<x1>\d+)>?\s*,?\s*<?(?P<y1>\d+)>?\s*,?\s*"
    r"<?(?P<x2>\d+)>?\s*,?\s*<?(?P<y2>\d+)>?\s*</box>",
    re.I | re.S,
)


def parse_detections(answer, width, height):
    """Convert LocateAnything's normalized box tokens into image pixels."""
    if not isinstance(answer, str):
        raise ValueError("LocateAnything response content must be text")
    detections = []
    for match in BOX_PATTERN.finditer(answer):
        coordinates = [int(match[name]) for name in ("x1", "y1", "x2", "y2")]
        if any(value < 0 or value > 1000 for value in coordinates):
            continue
        x1, y1, x2, y2 = coordinates
        if x2 <= x1 or y2 <= y1:
            continue
        label = re.sub(r"\s+", " ", (match["label"] or "unlabeled")).strip()
        detections.append({
            "label": label,
            "bbox_normalized": coordinates,
            "bbox_pixels": [
                round(x1 / 1000 * width, 2),
                round(y1 / 1000 * height, 2),
                round(x2 / 1000 * width, 2),
                round(y2 / 1000 * height, 2),
            ],
            "verified": False,
        })
    return detections


def _prompt(task, query):
    if task == "ocr":
        return "Detect all the text in box format."
    if not isinstance(query, str) or not query.strip():
        raise ValueError("A non-empty query is required for detection or grounding")
    if task == "grounding":
        return f"Please locate the text referred as {query.strip()}."
    return f"Locate all the instances that match the following description: {query.strip()}."


def locate(image_path, *, endpoint, query="components and detail regions", task="detection",
           model="nvidia/LocateAnything-3B", api_key=None, timeout=180):
    image_path = Path(image_path).resolve()
    if not image_path.is_file():
        raise ValueError(f"Image does not exist: {image_path}")
    if task not in {"detection", "grounding", "ocr"}:
        raise ValueError("Task must be detection, grounding, or ocr")
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Endpoint must be an HTTP(S) URL")
    url = endpoint.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"

    try:
        with Image.open(image_path) as image:
            width, height = image.size
    except (OSError, ValueError) as exc:
        raise ValueError(f"Image cannot be read: {image_path}") from exc
    mime = mimetypes.guess_type(image_path.name)[0] or "image/png"
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    prompt = _prompt(task, query)
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}},
            {"type": "text", "text": prompt},
        ]}],
    }
    headers = {"Content-Type": "application/json"}
    token = api_key or os.environ.get("PEC_AI_API_KEY")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            reply = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read(1000).decode("utf-8", errors="replace")
        raise RuntimeError(f"LocateAnything endpoint returned HTTP {exc.code}: {detail}") from exc
    try:
        answer = reply["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("LocateAnything endpoint returned an unexpected response") from exc
    detections = parse_detections(answer, width, height)
    notes = [
        "All model detections are unverified review candidates.",
        "Detections never change authoritative validation results.",
    ]
    if "<box>" in answer.lower() and not detections:
        notes.append("The model returned box syntax that could not be validated.")
    return {
        "schema_version": 1,
        "purpose": "locate_anything_proposals",
        "status": "REVIEW",
        "model": model,
        "task": task,
        "query": query,
        "source": {"image": str(image_path), "width": width, "height": height},
        "detections": detections,
        "raw_response": answer,
        "notes": notes,
    }
