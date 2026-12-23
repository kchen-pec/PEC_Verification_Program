"""Disposable local evidence cache; source hashes remain checked by the worker."""

import dis
from functools import lru_cache
import hashlib
import importlib
from importlib.metadata import version, PackageNotFoundError
from importlib.util import find_spec
import json
import marshal
from pathlib import Path
import sys
from output.serialization import atomic_write

LIBRARIES = {"cv2", "ezdxf", "numpy", "paddleocr", "pymupdf"}
# What a reading module may import without its code counting as reading rules.
# Any other name from these modules, or any other module, counts.
CANNOT_CHANGE_A_READING = {
    # This file: builds the cache keys; it reads no drawing.
    "comparison.bom_check_cache": {"cache_key", "rules_fingerprint"},
    # DXF part drawings only, which are never saved as PDF readings.
    "grouping.details": {"extract_detail_measurements"},
    "input.dxf": {"extract_dxf"},
    # Where saved files live and how they are written.
    "input.pdf_folder_index": {"app_cache_root", "write_snapshot"},
    "output.serialization": {"atomic_write", "save_progress"},
    # Applies a person's decisions after the reading is loaded.
    "output.pdf_review": {"apply_pdf_review"},
}


def module_code(name):
    return importlib.import_module(name).__loader__.get_code(name)


def imported_names(code):
    """Yield (module, names) for every import, also inside functions.

    Read from bytecode because the packaged app has no .py files.
    """
    steps = [
        step for step in dis.get_instructions(code)
        if step.opname != "EXTENDED_ARG"
    ]
    for index, step in enumerate(steps):
        if step.opname == "IMPORT_NAME":
            # The instruction before it loads the names after "import".
            yield step.argval, set(steps[index - 1].argval or ())
    for constant in code.co_consts:
        if hasattr(constant, "co_code"):
            yield from imported_names(constant)


def with_imports(modules):
    """The modules plus every project module they import, in a stable order."""
    found = list(modules)
    for name in found:  # grows while it runs
        for module, names in imported_names(module_code(name)):
            if module.split(".")[0] in LIBRARIES | sys.stdlib_module_names:
                continue
            if names and names <= CANNOT_CHANGE_A_READING.get(module, set()):
                continue
            package = hasattr(importlib.import_module(module), "__path__")
            for imported in [module] + [
                f"{module}.{n}" for n in sorted(names)
                if package and find_spec(f"{module}.{n}")
            ]:
                if imported not in found:
                    found.append(imported)
    return found


def cache_key(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


@lru_cache(maxsize=4)
def rules_fingerprint(kind):
    """Hash running code, including frozen modules, rather than a release label."""
    # Imports are added by with_imports. These stay listed because their order
    # is part of the hash, and a new hash discards every saved reading.
    modules = with_imports([
        "input.part",
        "input.pdf_dimensions",
        "parsing.pdf_dimensions",
        "parsing.dimensions",
        "ocr.engine",
        "ocr.cache",
        "input.pdf_mounting",
        "input.bom_sources",
        "config",
    ])
    if kind == "comparison":
        modules += [
            "comparison.bom_auto_compare",
            "comparison.bom_measurement_checks",
            "comparison.detail_part",
            "comparison.compatibility_scope",
            "comparison.measurements",
            "grouping.details",
            "input.dxf",
            "input.annotations",
            "grouping.ownership",
            "grouping.view_detector",
        ]
    digest = hashlib.sha256(b"bom-check-cache-v2")
    import pymupdf
    import ezdxf

    digest.update(
        f"PyMuPDF:{pymupdf.VersionBind};ezdxf:{ezdxf.__version__}".encode()
    )
    for name in modules:
        module = importlib.import_module(name)
        # Version 2 has no back-references, so the bytes do not depend on refcounts.
        digest.update(marshal.dumps(module_code(name), 2))
        # Include loaded functions if source files were edited before a restart.
        for value in vars(module).values():
            function = getattr(value, "__wrapped__", value)
            if getattr(function, "__module__", None) == name and hasattr(
                function, "__code__"
            ):
                digest.update(marshal.dumps(function.__code__, 2))
    for name in ("PyMuPDF", "ezdxf", "paddleocr", "paddlepaddle"):
        try:
            digest.update(f"{name}:{version(name)}".encode())
        except PackageNotFoundError:
            digest.update(f"{name}:absent".encode())
    return digest.hexdigest()


class BomCheckCache:

    def __init__(self, directory):
        self.directory = Path(directory) if directory else None

    def read(self, kind, key):
        data = self._load(kind, key)
        if data is not None:
            # Reading counts as use, so the monthly prune keeps checks still in use.
            try:
                (self.directory / kind / f"{key}.json").touch()
            except OSError:
                pass
        return data

    def _load(self, kind, key):
        if self.directory is None:
            return None
        try:
            saved = json.loads(
                (self.directory / kind / f"{key}.json").read_text(
                    encoding="utf-8"
                )
            )
            data = saved["data"]
            if (
                saved.get("key") == key
                and saved.get("kind") == kind
                and isinstance(data, dict)
                and saved["sha256"] == cache_key(data)
            ):
                if (
                    kind == "extractions"
                    and data.get("purpose") == "part_measurements"
                    and all(
                        isinstance(data.get(k), list)
                        and all(isinstance(v, dict) for v in data[k])
                        for k in (
                            "measurements",
                            "unresolved_dimensions",
                            "pages",
                        )
                    )
                ):
                    return data
                if (
                    kind == "results"
                    and data.get("quality_status") == "REVIEW"
                    and isinstance(
                        data.get("comparison", {}).get("results"), dict
                    )
                    and isinstance(data.get("measurements"), list)
                    and isinstance(data.get("matched_details"), list)
                    and data.get("status")
                    in {
                        "PASS",
                        "FAIL",
                        "NO DIMENSIONS",
                        "NEEDS OCR",
                        "POSSIBLE MATCH",
                        "PARTIAL MATCH",
                        "NO MATCH / REVIEW",
                    }
                ):
                    return data
        except (
            OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError,
        ):
            pass
        return None

    def write(self, kind, key, data):
        if self.directory is None:
            return
        try:
            directory = self.directory / kind
            directory.mkdir(parents=True, exist_ok=True)
            encoded = json.dumps(
                {
                    "key": key,
                    "kind": kind,
                    "sha256": cache_key(data),
                    "data": data,
                },
                allow_nan=False,
            )
            atomic_write(
                directory / f"{key}.json",
                lambda stream: stream.write(encoded),
                mode="w",
                encoding="utf-8",
            )
        except (OSError, ValueError, TypeError):
            pass  # Cache failure must not hide parts or prevent a fresh check.
