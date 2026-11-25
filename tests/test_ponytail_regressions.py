"""Reproductions for save, cache and page-selection failures found in review."""

from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_pdf_inventory import validate_inventory
from comparison.material_bom import read_material_list
from comparison.part_discovery import read_nameplates
from input.pdf_dimensions import file_digest, select_pages, extract_pdf_dimensions
from input.pdf_search import search_pdf_text
from test_bom_pdf_inventory import make_pdf, project_files
from test_pdf_search_audit import item


def test_outline_inputs_survive_save_before_grouping(project_files, tmp_path):
    from comparison.bom_pdf_inventory import build_bom_inventory

    bom, folder, _, _ = project_files
    project = build_bom_inventory(bom, [folder], automatic_text=False)
    root = tk.Tk()
    root.withdraw()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(value=str(bom)),
            panel_path=tk.StringVar(),
            roots=tk.StringVar(value=str(folder)),
            on_compare=Mock(),
        )
        tab.auto_compare.set(False)
        tab.project = project
        tab.outline_path.set(str(tmp_path / "outline.pdf"))
        tab.outline_page.set("12")
        saved = tmp_path / "inventory.json"
        with patch(
            "bom_pdf_ui.filedialog.asksaveasfilename", return_value=str(saved)
        ):
            tab._save()
        tab.outline_path.set("")
        tab.outline_page.set("1")
        with patch(
            "bom_pdf_ui.filedialog.askopenfilename", return_value=str(saved)
        ):
            tab._load()
        assert tab.outline_path.get() == str(tmp_path / "outline.pdf")
        assert tab.outline_page.get() == "12"
        assert "outline_organization" not in tab.project
    finally:
        root.destroy()


def test_wrong_cache_schema_does_not_hide_readable_pdf(tmp_path):
    cache = tmp_path / "cache.sqlite"
    with sqlite3.connect(cache) as db:
        db.execute("CREATE TABLE pdf_text (old_column TEXT)")
    pdf = tmp_path / "supplier.pdf"
    make_pdf(pdf, ["ABB CL-100R"])
    row = item("W-100", "ABB - CL-100R")
    report = {}
    errors = search_pdf_text([row], [pdf], cache, report=report)
    assert report["pdfs_read"] == 1 and report["unreadable_pdfs"] == 0
    assert row["candidates"][0]["path"] == str(pdf)
    assert any("cache unavailable" in error for error in errors)


def test_cache_write_failure_keeps_native_matches(tmp_path, monkeypatch):
    from input import pdf_search

    real_connect = sqlite3.connect

    class Cache:

        def __init__(self, *args, **kwargs):
            self.db = real_connect(*args, **kwargs)

        def execute(self, statement, *args):
            if statement.startswith("INSERT"):
                raise sqlite3.OperationalError("database is locked")
            return self.db.execute(statement, *args)

        def commit(self):
            return self.db.commit()

        def close(self):
            self.db.close()

    monkeypatch.setattr(pdf_search.sqlite3, "connect", Cache)
    paths = [tmp_path / f"supplier-{n}.pdf" for n in range(2)]
    for path in paths:
        make_pdf(path, ["ABB CL-100R"])
    row = item("W-100", "ABB - CL-100R")
    report = {}
    errors = search_pdf_text(
        [row], paths, tmp_path / "cache.sqlite", report=report
    )
    assert report["pdfs_read"] == 2 and report["unreadable_pdfs"] == 0
    assert {c["path"] for c in row["candidates"]} == set(map(str, paths))
    assert len(errors) == 1 and "cache unavailable" in errors[0]


def test_cached_pdf_changed_during_read_does_not_match(tmp_path, monkeypatch):
    from input import pdf_search

    pdf = tmp_path / "supplier.pdf"
    cache = tmp_path / "cache.sqlite"
    make_pdf(pdf, ["ABB CL-100R"])
    search_pdf_text([item("W-100", "ABB - CL-100R")], [pdf], cache)
    real_connect = sqlite3.connect

    class Cache:

        def __init__(self, *args, **kwargs):
            self.db = real_connect(*args, **kwargs)

        def execute(self, statement, *args):
            cursor = self.db.execute(statement, *args)
            if "WHERE path=" in statement:
                with pdf.open("ab") as stream:
                    stream.write(b"\nchanged after cache stat")
            return cursor

        def commit(self):
            return self.db.commit()

        def close(self):
            self.db.close()

    monkeypatch.setattr(pdf_search.sqlite3, "connect", Cache)
    row = item("W-100", "ABB - CL-100R")
    errors = search_pdf_text([row], [pdf], cache)
    assert not row["candidates"]
    assert "changed while searching" in errors[0]


def test_content_lookup_keeps_mounting_drawings_first(tmp_path):
    paths = [
        tmp_path / name
        for name in ("ABB CL-100R A reference.pdf", "ABB CL-100R mounting.pdf")
    ]
    for path in paths:
        make_pdf(path, ["ABB CL-100R"])
    row = item("W-100", "ABB - CL-100R")
    search_pdf_text([row], paths, tmp_path / "cache.sqlite")
    assert row["candidates"][0]["path"] == str(paths[1])


def test_page_range_rejected_before_allocating(monkeypatch):
    from input import pdf_dimensions

    def guarded_range(*args):
        assert args[-1] <= 5, "Invalid range allocated before validation"
        return range(*args)

    monkeypatch.setattr(pdf_dimensions, "range", guarded_range, raising=False)
    with pytest.raises(ValueError):
        select_pages("1-999999999999999", 4)


@pytest.mark.parametrize("reader", ["outline", "material", "detail"])
@pytest.mark.parametrize(
    "contents",
    [
        [],
        {"items": "broken"},
        {"items": [{"text": "DEVICE", "bbox": {"x0": "bad"}}]},
    ],
)
def test_malformed_ocr_cache_is_recomputed(tmp_path, reader, contents):
    from test_part_discovery import _item

    path = tmp_path / "source.pdf"
    make_pdf(path, ["Drawing"])
    digest = file_digest(path)
    cache = tmp_path / "cache"
    cache.mkdir()
    saved = deepcopy(contents)
    if isinstance(saved, dict):
        saved["source_digest"] = digest
    if reader == "outline":
        cache_file = cache / f"{digest}-outline-v1-page-1.json"
        cache_file.write_text(json.dumps(saved))
        recognize = Mock(
            return_value=[
                _item("DEVICE NAMEPLATES", 80, 80),
                _item("CONTROL SWITCH", 100, 175),
                _item("NP1", 105, 210),
            ]
        )
        result = read_nameplates(
            path, page_number=1, cache_dir=cache, recognize=recognize
        )
        assert result["plates"][0]["tag"] == "NP1"
    elif reader == "material":
        cache_file = cache / f"{digest}-material-v2-page-1.json"
        cache_file.write_text(json.dumps(saved))
        data = json.loads(
            (
                Path(__file__).parent
                / "fixtures/part_discovery/pompano_ocr.json"
            ).read_text()
        )
        recognize = Mock(return_value=data["material_items"])
        result = read_material_list(path, cache_dir=cache, recognize=recognize)
        assert len(result["rows"]) == 103
    else:
        from comparison.part_discovery import refine_outline_locations

        outline = {
            "path": str(path),
            "sha256": digest,
            "page": 1,
            "plates": [],
            "callouts": [
                {
                    "tag": "R1-1",
                    "source": {
                        "bbox": {"x0": 100, "y0": 100, "x1": 120, "y1": 115}
                    },
                }
            ],
        }
        report = {"results": [{"material": {"device": "R1-1,R2-1"}}]}
        recognize = Mock(return_value=[])
        # Seed the cache filename using the real geometry calculation.
        refine_outline_locations(
            outline, report, cache_dir=cache, recognize=recognize
        )
        cache_file = next(cache.glob("*.json"))
        cache_file.write_text(json.dumps(saved))
        recognize.reset_mock()
        result = refine_outline_locations(
            outline, report, cache_dir=cache, recognize=recognize
        )
        assert result["callouts"] == outline["callouts"]
    recognize.assert_called_once()


def test_unreadable_dimension_cache_does_not_block_extraction(
    tmp_path, monkeypatch
):
    pdf = tmp_path / "part.pdf"
    make_pdf(
        pdf,
        [
            "ALL DIMENSIONS IN INCHES\n.47\n"
            + "NOTES " * 8
            + ("\n" + "NOTES " * 8) * 11
        ],
    )
    cache = tmp_path / "cache"
    first = extract_pdf_dimensions(pdf, "P", ocr_mode="never", cache_dir=cache)
    cache_file = next(cache.glob("*/page-1.json"))
    real_read = Path.read_text

    def read(path, *args, **kwargs):
        if path == cache_file:
            raise PermissionError("Cache entry is temporarily locked")
        return real_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    second = extract_pdf_dimensions(pdf, "P", ocr_mode="never", cache_dir=cache)
    assert second["unresolved_dimensions"] == first["unresolved_dimensions"]
    assert not second["pages"][0].get("cache_hit")


def test_cancel_flushes_completed_text_cache_entries(tmp_path):
    import threading
    from input.pdf_dimensions import PdfExtractionCancelled

    paths = [tmp_path / f"supplier-{n}.pdf" for n in range(2)]
    for path in paths:
        make_pdf(path, ["ABB CL-100R"])
    cancel = threading.Event()

    def progress(message):
        if "2/2" in message:
            cancel.set()

    cache = tmp_path / "cache.sqlite"
    with pytest.raises(PdfExtractionCancelled):
        search_pdf_text(
            [item("W-100", "ABB - CL-100R")],
            paths,
            cache,
            cancel=cancel,
            progress=progress,
        )
    with sqlite3.connect(cache) as db:
        assert db.execute("SELECT path FROM pdf_text").fetchall() == [
            (str(paths[0]),)
        ]


@pytest.mark.parametrize(
    "value",
    [
        None,
        [],
        {"path": "outline.pdf", "page": 0},
        {"path": "outline.pdf", "page": True},
        {"path": "outline.pdf", "page": "12"},
        {"path": [], "page": 12},
    ],
)
def test_invalid_saved_outline_inputs_are_rejected(project_files, value):
    from comparison.bom_pdf_inventory import build_bom_inventory

    bom, folder, _, _ = project_files
    project = build_bom_inventory(bom, [folder], automatic_text=False)
    project["outline_input"] = value
    with pytest.raises(ValueError, match="outline input"):
        validate_inventory(project)


def test_rescan_retains_saved_outline_inputs(project_files):
    from comparison.bom_pdf_inventory import build_bom_inventory

    bom, folder, _, _ = project_files
    previous = build_bom_inventory(bom, [folder], automatic_text=False)
    previous["outline_input"] = {"path": "outline.pdf", "page": 12}
    refreshed = build_bom_inventory(
        bom, [folder], automatic_text=False, previous=previous
    )
    assert refreshed["outline_input"] == previous["outline_input"]
    assert refreshed["outline_input"] is not previous["outline_input"]


def test_failed_save_keeps_previous_inventory(
    project_files, tmp_path, monkeypatch
):
    from comparison.bom_pdf_inventory import build_bom_inventory

    bom, folder, _, _ = project_files
    root = tk.Tk()
    root.withdraw()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(value=str(bom)),
            panel_path=tk.StringVar(),
            roots=tk.StringVar(value=str(folder)),
            on_compare=Mock(),
        )
        tab.project = build_bom_inventory(bom, [folder], automatic_text=False)
        saved = tmp_path / "inventory.json"
        saved.write_text("previous project")
        monkeypatch.setattr(
            Path,
            "replace",
            Mock(side_effect=PermissionError("Destination is locked")),
        )
        with patch(
            "bom_pdf_ui.filedialog.asksaveasfilename", return_value=str(saved)
        ), patch("bom_pdf_ui.messagebox.showerror") as error:
            tab._save()
        assert saved.read_text() == "previous project"
        error.assert_called_once()
        assert list(tmp_path.glob("*.tmp")) == []
    finally:
        root.destroy()


def test_save_cannot_overwrite_source_pdf(project_files):
    from comparison.bom_pdf_inventory import build_bom_inventory

    bom, folder, pdf, _ = project_files
    original = pdf.read_bytes()
    root = tk.Tk()
    root.withdraw()
    try:
        tab = BomPdfTab(
            root,
            bom_path=tk.StringVar(value=str(bom)),
            panel_path=tk.StringVar(),
            roots=tk.StringVar(value=str(folder)),
            on_compare=Mock(),
        )
        tab.project = build_bom_inventory(bom, [folder], automatic_text=False)
        with patch(
            "bom_pdf_ui.filedialog.asksaveasfilename", return_value=str(pdf)
        ), patch("bom_pdf_ui.messagebox.showerror") as error:
            tab._save()
        assert pdf.read_bytes() == original
        error.assert_called_once()
    finally:
        root.destroy()


def test_missing_legend_error_identifies_selected_page(tmp_path):
    from test_part_discovery import _item

    pdf = tmp_path / "outline.pdf"
    make_pdf(pdf, ["Material list", "Outline"])
    with pytest.raises(ValueError, match=r"PDF page 2:.*Label page"):
        read_nameplates(
            pdf,
            page_number=2,
            cache_dir=tmp_path / "cache",
            recognize=lambda _: [_item("NOTES", 20, 20)],
        )
