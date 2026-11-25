"""Incremental JSON result persistence."""

import json
import os
from pathlib import Path
import tempfile


def save_progress(result, output_path):
    """Write to a temporary file first so a crash never truncates saved pages."""
    target = Path(output_path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, delete=False
        ) as file:
            temporary = Path(file.name)
            json.dump(result, file, indent=4, ensure_ascii=False)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
