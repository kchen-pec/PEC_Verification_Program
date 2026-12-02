"""Incremental JSON result persistence."""

import json
import os
from pathlib import Path
import tempfile


def atomic_write(target, write, **open_options):
    """Write to a unique temporary file, then replace the target.

    write(stream) fills the file. open_options go to NamedTemporaryFile
    (mode defaults to binary). A crash or error never truncates the target.
    """
    target = Path(target)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent, delete=False, **open_options
        ) as stream:
            temporary = Path(stream.name)
            write(stream)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def save_progress(result, output_path):
    """Write to a temporary file first so a crash never truncates saved pages."""
    atomic_write(
        output_path,
        lambda file: json.dump(result, file, indent=4, ensure_ascii=False),
        mode="w",
        encoding="utf-8",
    )
