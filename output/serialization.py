"""Incremental JSON result persistence."""

import json
import os
from pathlib import Path
import secrets


def create_temp_file(directory, suffix=""):
    """Create an empty, uniquely named file in `directory` and return its path.

    tempfile retries a PermissionError for a very long time on Windows, so a
    folder the user cannot write to would hang instead of failing.
    """
    for _ in range(100):
        # Short on purpose: cache paths can sit close to Windows' 260 limit.
        path = Path(directory) / f"tmp{secrets.token_hex(4)}{suffix}"
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return path
        except FileExistsError:
            continue
    raise FileExistsError(f"Could not create a temporary file in {directory}")


def atomic_write(target, write, **open_options):
    """Write to a unique temporary file, then replace the target.

    write(stream) fills the file. open_options go to open() (mode defaults
    to binary). A crash or error never truncates the target.
    """
    target = Path(target)
    temporary = None
    try:
        temporary = create_temp_file(target.parent)
        with open(temporary, **{"mode": "wb", **open_options}) as stream:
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
