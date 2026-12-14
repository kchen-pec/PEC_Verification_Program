"""Loading the panel and part drawings into project state."""

import json
from pathlib import Path

from cli_anything.pec.utils import pec_backend as backend


def load_panel(path):
    path = Path(path).resolve(strict=True)
    if path.suffix.lower() != ".dxf":
        raise ValueError("The panel must be a .dxf file")
    sha256 = backend.digest(path)
    data = backend.run_json(["detail-extract", str(path)])
    return {"path": str(path), "sha256": sha256, "data": data}


def load_part(path, number=None, *, pages="all", ocr="auto", extraction=None):
    """A part DXF/PDF, extracted part JSON, or PDF review decisions JSON."""
    path = Path(path).resolve(strict=True)
    number = (number or "").strip()
    sources = [path]
    if path.suffix.lower() == ".json":
        data, used = _from_json(path, extraction)
        sources += used
        number = number or data["part_number"]
    elif path.suffix.lower() in {".dxf", ".pdf"}:
        number = number or path.stem
        data = backend.run_json(
            ["part-extract", str(path), "--part-number", number]
            + ["--pages", pages, "--ocr", ocr]
            + ["--cache-dir", str(backend.cache_dir())]
        )
    else:
        raise ValueError("A part must be a .dxf, .pdf or .json file")
    files = {str(p): backend.digest(p) for p in sources}
    # A review is only good for the PDF it was read from, so record that hash.
    source = data.get("source") or {}
    pdf, sha256 = source.get("pdf_file"), source.get("sha256")
    if pdf and sha256 and Path(pdf).is_file():
        if backend.digest(pdf) != sha256:
            raise ValueError(f"This PDF changed after it was read: {pdf}")
        files[str(Path(pdf).resolve())] = sha256
    return {
        "number": number,
        "path": str(path),
        "files": files,
        "data": dict(data, part_number=number),
    }


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _from_json(path, extraction):
    document = _read(path)
    if not isinstance(document, dict):
        raise ValueError("Not a part JSON or PDF review decisions JSON")
    if document.get("purpose") == "part_measurements" and document.get(
        "part_number"
    ):
        document.pop("review_import", None)
        return document, []
    if not isinstance(document.get("decisions"), dict):
        raise ValueError("Not a part JSON or PDF review decisions JSON")
    used = []
    original = document.get("extraction")
    if extraction or not isinstance(original, dict):
        source = Path(extraction or path.parent / "extraction.json")
        if not source.is_file():
            raise ValueError(
                "Matching extraction.json not found; pass --extraction"
            )
        used = [source.resolve()]
        original = _read(source)
    reviewed = backend.run_json(
        ["pdf-review", "{extraction}", "--decisions", str(path)],
        inputs=[("extraction", original)],
    )
    return reviewed, used


def stale_files(state):
    """Source files that changed or vanished since they were loaded."""
    recorded = {}
    if state["panel"]:
        recorded[state["panel"]["path"]] = state["panel"]["sha256"]
    for part in state["parts"]:
        recorded.update(part["files"])
    return [
        path
        for path, sha256 in recorded.items()
        if not Path(path).is_file() or backend.digest(path) != sha256
    ]
