"""Render DXF regions or the first PDF page to PNG bytes."""

from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path
import tempfile

from input.dxf import normalize_dxf_text, placed_notes

from input.pdf_open import reading_pdf


def _tighten_to_visible_ink(png, padding=18):
    """Remove display-only whitespace without interpreting measurements."""
    import cv2
    import numpy as np

    encoded = np.frombuffer(png, dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None:
        return png
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    mask = cv2.threshold(gray, 245, 255, cv2.THRESH_BINARY_INV)[1]
    contours, _ = cv2.findContours(
        mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    boxes = [
        cv2.boundingRect(contour)
        for contour in contours
        if cv2.contourArea(contour) >= 2
    ]
    if not boxes:
        return png
    x0 = max(min(x for x, _, _, _ in boxes) - padding, 0)
    y0 = max(min(y for _, y, _, _ in boxes) - padding, 0)
    x1 = min(
        max(x + width for x, _, width, _ in boxes) + padding, image.shape[1]
    )
    y1 = min(
        max(y + height for _, y, _, height in boxes) + padding, image.shape[0]
    )
    if x1 <= x0 or y1 <= y0:
        return png
    success, cropped = cv2.imencode(".png", image[y0:y1, x0:x1])
    return cropped.tobytes() if success else png


def _render_dxf(
    path,
    region=None,
    text_handles=None,
    entity_handles=None,
    highlight_handles=None,
):
    cache = Path(tempfile.gettempdir()) / "pec-matplotlib-cache"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(cache))
    import ezdxf
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, Configuration
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

    try:
        document = ezdxf.readfile(path)
    except ezdxf.DXFError:
        # Match extract_dxf: a file it recovered must also preview.
        from ezdxf import recover

        document, _ = recover.readfile(path)
    # Normalize literal DXF Unicode escapes only in the in-memory preview.
    # Extraction retains the original source text and entity provenance.
    for entity in document.entitydb.values():
        try:
            if entity.dxftype() == "MTEXT":  # MTEXT keeps its content in .text, not dxf.text
                entity.text = normalize_dxf_text(entity.text)
            elif entity.dxf.hasattr("text"):
                text = entity.dxf.text
                normalized = normalize_dxf_text(text)
                if normalized != text:
                    entity.dxf.text = normalized
        except (AttributeError, TypeError):
            continue
    model = document.modelspace()
    highlights = {str(handle).upper() for handle in (highlight_handles or [])}
    figure = plt.figure(figsize=(10, 7), facecolor="white")
    axes = figure.add_axes((0.02, 0.02, 0.96, 0.96))
    axes.set_facecolor("white")
    allowed_text = set(text_handles) if text_handles is not None else None
    # A note inside a block has a "<block handle>/<number>" handle; the block
    # is what gets drawn.
    allowed_entities = (
        {str(handle).split("/")[0] for handle in entity_handles}
        if entity_handles is not None
        else None
    )

    def include_entity(entity):
        handle = str(entity.dxf.get("handle", "")).upper()
        if allowed_entities is not None:
            return handle in allowed_entities or handle in highlights
        if allowed_text is not None and entity.dxftype() in {"TEXT", "MTEXT"}:
            return handle in allowed_text or handle in highlights
        if region is None or entity.dxftype() not in {
            "DIMENSION",
            "TEXT",
            "MTEXT",
            "LEADER",
        }:
            return True
        from input.dxf import _preview_bounds

        bounds = _preview_bounds(entity)
        if bounds is None:
            return True
        # An annotation belongs in a detail preview only when its complete
        # extent fits. Otherwise a neighboring sheet dimension can leave a
        # misleading fragment at the crop edge.
        return (
            bounds["x0"] >= region["x0"]
            and bounds["x1"] <= region["x1"]
            and bounds["y0"] >= region["y0"]
            and bounds["y1"] <= region["y1"]
        )

    context = RenderContext(document)
    frontend = Frontend(
        context,
        MatplotlibBackend(axes),
        config=Configuration(
            background_policy=BackgroundPolicy.CUSTOM, custom_bg_color="#ffffff"
        ),
    )
    frontend.draw_layout(
        model, finalize=not highlights, filter_func=include_entity
    )
    highlighted_entities = []
    if highlights:
        parents = {handle.split("/")[0] for handle in highlights}
        candidates = []
        for entity in model:
            if str(entity.dxf.get("handle", "")).upper() in parents:
                candidates += [entity, *placed_notes(entity)]
        for entity in candidates:
            if str(entity.dxf.get("handle", "")).upper() not in highlights:
                continue
            properties = context.resolve_all(entity)
            properties.color = "#ff1744"
            properties.lineweight = 2.11
            frontend.draw_entity(entity, properties)
            highlighted_entities.append(entity)
        frontend.pipeline.finalize()
    if region:
        width = region["x1"] - region["x0"]
        height = region["y1"] - region["y0"]
        margin = 0.0  # The adaptive region already contains its final padding.
        axes.set_xlim(region["x0"] - margin, region["x1"] + margin)
        axes.set_ylim(region["y0"] - margin, region["y1"] + margin)
    axes.set_aspect("equal", adjustable="box")
    axes.axis("off")
    if highlighted_entities:
        from matplotlib.patches import Rectangle
        from ezdxf import bbox as dxf_bbox

        view_width = abs(axes.get_xlim()[1] - axes.get_xlim()[0])
        view_height = abs(axes.get_ylim()[1] - axes.get_ylim()[0])
        pad = max(view_width, view_height) * 0.018
        for entity in highlighted_entities:
            try:
                bounds = dxf_bbox.extents([entity])
                if not bounds.has_data:
                    continue
                x0, y0 = bounds.extmin.x, bounds.extmin.y
                x1, y1 = bounds.extmax.x, bounds.extmax.y
                axes.add_patch(
                    Rectangle(
                        (x0 - pad, y0 - pad),
                        max(x1 - x0, 0) + 2 * pad,
                        max(y1 - y0, 0) + 2 * pad,
                        facecolor="#ffeb3b",
                        edgecolor="#ff1744",
                        linewidth=3.5,
                        alpha=0.32,
                        zorder=1000,
                        clip_on=True,
                    )
                )
            except (ArithmeticError, AttributeError, TypeError, ValueError):
                continue
    output = BytesIO()
    figure.savefig(
        output, format="png", dpi=180, bbox_inches="tight", facecolor="white"
    )
    plt.close(figure)
    png = output.getvalue()
    return _tighten_to_visible_ink(png) if region else png


def _render_pdf(
    path,
    page_number=1,
    highlight_bbox=None,
    focus=False,
    highlight_space="unrotated",
):
    import math
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    pymupdf.TOOLS.mupdf_warnings()
    with reading_pdf(path) as document:
        if document.needs_pass:
            raise ValueError("PDF requires a password")
        if type(page_number) is not int or not 1 <= page_number <= len(
            document
        ):
            raise ValueError(f"PDF page must be between 1 and {len(document)}")
        page = document[page_number - 1]
        clip = None
        if highlight_bbox is not None:
            if (
                not isinstance(highlight_bbox, (list, tuple))
                or len(highlight_bbox) != 4
                or any(
                    not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    for value in highlight_bbox
                )
            ):
                raise ValueError(
                    "PDF highlight requires a four-value source bounding box"
                )
            if highlight_space not in {"unrotated", "display"}:
                raise ValueError("Unknown PDF evidence coordinate space")
            if highlight_space == "unrotated":
                page.set_rotation(0)
            rect = pymupdf.Rect(*highlight_bbox) & page.rect
            if rect.is_empty:
                raise ValueError(
                    "PDF evidence bounding box is outside the page"
                )
            if focus:
                padding = max(35, min(120, max(rect.width, rect.height) * 0.3))
                clip = (
                    pymupdf.Rect(
                        rect.x0 - padding,
                        rect.y0 - padding,
                        rect.x1 + padding,
                        rect.y1 + padding,
                    )
                    & page.rect
                )
            if not rect.is_empty:
                page.draw_rect(
                    rect * page.derotation_matrix
                    if highlight_space == "display"
                    else rect,
                    color=(1.0, 0.0, 0.18),
                    fill=(1.0, 0.9, 0.0),
                    fill_opacity=0.42,
                    width=1.2 if focus else 6.0,
                    overlay=True,
                )
        pixmap = page.get_pixmap(
            matrix=pymupdf.Matrix(3 if clip else 1.5, 3 if clip else 1.5),
            clip=clip,
            alpha=False,
        )
        warnings = pymupdf.TOOLS.mupdf_warnings()
        if warnings and any(
            word in warnings.lower()
            for word in (
                "cannot find object",
                "expected object number",
                "syntax error",
                "format error",
            )
        ):
            raise RuntimeError(f"PDF preview has missing objects: {warnings}")
        return pixmap.tobytes("png")


def render_drawing_png(
    path,
    region=None,
    text_handles=None,
    entity_handles=None,
    *,
    highlight_handles=None,
    page_number=1,
    highlight_bbox=None,
    focus=False,
    highlight_space="unrotated",
):
    path = Path(path)
    if path.suffix.lower() == ".dxf":
        return _render_dxf(
            path, region, text_handles, entity_handles, highlight_handles
        )
    if path.suffix.lower() == ".pdf":
        if (
            region is not None
            or text_handles is not None
            or entity_handles is not None
            or highlight_handles
        ):
            raise ValueError(
                "CAD-coordinate region cropping is only available for DXF"
            )
        return _render_pdf(
            path, page_number, highlight_bbox, focus, highlight_space
        )
    raise ValueError("Preview rendering requires a DXF or PDF file")
