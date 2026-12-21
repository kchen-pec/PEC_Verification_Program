"""Disposable local evidence cache; source hashes remain checked by the worker."""

from functools import lru_cache
import hashlib
import importlib
from importlib.metadata import version, PackageNotFoundError
import json
import marshal
from pathlib import Path
from output.serialization import atomic_write


def cache_key(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


@lru_cache(maxsize=4)
def rules_fingerprint(kind):
    """Hash running code, including frozen modules, rather than a release label."""
    modules = [
        "input.part",
        "input.pdf_dimensions",
        "parsing.pdf_dimensions",
        "parsing.dimensions",
        "ocr.engine",
        "ocr.cache",
        "input.pdf_mounting",
        "input.bom_sources",
        "config",
    ]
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
        digest.update(marshal.dumps(module.__loader__.get_code(name), 2))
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
