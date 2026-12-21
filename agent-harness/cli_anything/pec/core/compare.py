"""Comparing loaded parts with the loaded panel, and exporting the result."""

import json
from pathlib import Path

from cli_anything.pec.core.project import stale_files
from cli_anything.pec.utils import pec_backend as backend


def _require_current(state):
    changed = stale_files(state)
    if changed:
        raise ValueError(
            "Source files changed or are missing; load them again: "
            + ", ".join(changed)
        )


def compare(state, *, mode="displayed_values", scope="cutout_diameter"):
    """Defaults are the desktop app's: displayed values, cutouts/diameters."""
    if not state["panel"]:
        raise ValueError("No panel loaded (use: panel set)")
    if not state["parts"]:
        raise ValueError("No parts loaded (use: part add)")
    _require_current(state)
    reports = {}
    for part in state["parts"]:
        reports[part["number"]] = backend.run_json(
            ["detail-compare", "{panel}", "{part}"]
            + ["--mode", mode, "--scope", scope],
            inputs=[("panel", state["panel"]["data"]), ("part", part["data"])],
        )
    return {"mode": mode, "scope": scope, "parts": reports}


def summary(results):
    """Per part: the app's status for the part and for each panel detail."""
    return {
        "mode": results["mode"],
        "scope": results["scope"],
        "parts": {
            number: {
                "status": report["status"],
                "matching_details": report["matching_details"],
                "details": {
                    name: detail["status"]
                    for name, detail in report["results"].items()
                },
            }
            for number, report in results["parts"].items()
        },
    }


def export_report(state, path, *, force=False, protected=()):
    if not state["results"]:
        raise ValueError("No current comparison (use: compare)")
    _require_current(state)
    target = Path(path).resolve()
    sources = {state["panel"]["path"]}
    for part in state["parts"]:
        sources.update(part["files"])
    sources.update(str(p) for p in protected)  # e.g. the project file
    if target.suffix.lower() != ".json" or target in {
        Path(p).resolve() for p in sources
    }:
        raise ValueError("Choose a .json path separate from the source files")
    report = {
        "panel": {k: state["panel"][k] for k in ("path", "sha256")},
        "parts": [
            {k: part[k] for k in ("number", "path", "files")}
            for part in state["parts"]
        ],
        "comparison": state["results"],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w" if force else "x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    return {"output": str(target), "bytes": target.stat().st_size}
