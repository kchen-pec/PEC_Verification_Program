"""Runs the real app through its own command line (main.py).

The app's top-level packages (utils, input, output, pdf) are never imported
here, so they cannot collide with anything on the harness's import path.
"""

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path


class BackendError(RuntimeError):
    pass


def app_root():
    root = Path(os.environ.get("PEC_ROOT") or Path(__file__).parents[4])
    if not (root / "main.py").is_file():
        raise BackendError(
            f"PEC app not found at {root}. Set PEC_ROOT to the repository folder."
        )
    return root.resolve()


def app_python():
    override = os.environ.get("PEC_PYTHON")
    root = app_root()
    python = Path(override) if override else root / "venv/Scripts/python.exe"
    if not python.is_file():
        raise BackendError(
            f"Python not found: {python}. In {root} run: python -m venv venv, "
            "then venv\\Scripts\\pip install -r requirements.txt -c constraints.txt"
        )
    return python


def cache_dir():
    local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local"
    return Path(local) / "PanelPartVerification" / "pdf-cache"


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run_json(args, inputs=()):
    """Run one main.py subcommand and return the JSON it writes.

    `inputs` are (name, data) pairs written to temp files; "{name}" in args is
    replaced with that file's path.
    """
    with tempfile.TemporaryDirectory(prefix="cli-pec-") as folder:
        paths = {}
        for name, data in inputs:
            paths[name] = os.path.join(folder, f"{name}.json")
            with open(paths[name], "w", encoding="utf-8") as stream:
                json.dump(data, stream)
        output = os.path.join(folder, "output.json")
        command = [str(app_python()), str(app_root() / "main.py")]
        command += [a.format(**paths) if a[:1] == "{" else a for a in args]
        command += ["--output", output]
        done = subprocess.run(
            command,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=dict(os.environ, PYTHONUTF8="1"),
        )
        if done.returncode or not os.path.isfile(output):
            text = (done.stderr or done.stdout).strip()
            raise BackendError(
                text.split("error: ", 1)[-1][-2000:]
                or f"{args[0]} failed with exit code {done.returncode}"
            )
        with open(output, encoding="utf-8") as stream:
            return json.load(stream)
