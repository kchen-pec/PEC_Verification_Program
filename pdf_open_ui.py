"""Open the clicked part drawing in the Windows PDF viewer."""

import os
from pathlib import Path
from tkinter import messagebox

from comparison.pdf_choices import recommended_pdf, visible_pdf_choices


def model_pdf_path(candidates, preferred=None, *, part_drawings_only=False, bom=None):
    """Use a reviewed choice or a single model match without picking a revision."""
    if part_drawings_only:
        choices = visible_pdf_choices(
            candidates, part_drawings_only=True, bom=bom,
            pinned=[(preferred or {}).get("path")],
        )
        paths = {c["path"] for _, c in choices}
        if preferred and preferred["path"] in paths:
            return preferred["path"]
        return next(iter(paths)) if len(paths) == 1 else None
    if preferred:
        return preferred["path"]
    paths = {c["path"] for c in candidates if recommended_pdf(c)}
    return next(iter(paths)) if len(paths) == 1 else None


def open_pdf(path, parent):
    try:
        source = Path(path)
        if source.suffix.casefold() != ".pdf":
            raise ValueError("Choose a PDF drawing.")
        if not source.is_file():
            raise FileNotFoundError(
                f"PDF not found or folder unavailable: {source}"
            )
        os.startfile(str(source))
    except (OSError, ValueError) as error:
        messagebox.showerror("Cannot open PDF", str(error), parent=parent)


def open_clicked_model(tree, event, open_selected):
    """Identify the clicked row, so a stale selection cannot open another model."""
    if tree.identify_region(event.x, event.y) not in {"tree", "cell"}:
        return None
    row = tree.identify_row(event.y)
    if not row:
        return None
    tree.selection_set(row)
    tree.focus(row)
    return "break" if open_selected() else None
