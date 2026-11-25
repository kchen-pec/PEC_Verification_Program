"""Audit regressions from the real scattered Pompano supplier library."""

from copy import deepcopy
from pathlib import Path
import threading
import tkinter as tk
from unittest.mock import Mock

import pymupdf
import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_auto_compare import available_source, select_auto_pdf
from comparison.bom_measurement_checks import comparison_sources
from comparison.bom_pdf_inventory import build_bom_inventory, validate_inventory
from comparison.pdf_choices import recommended_pdf, visible_pdf_choices
from input.bom_lookup import candidate_matches, find_bom_pdfs, index_pdfs
from input.pdf_search import relevant_text_paths, search_pdf_text
from input.pdf_dimensions import PdfExtractionCancelled
from test_bom_pdf_inventory import make_bom, make_pdf, project_files


def item(number, vendor, description=""):
    return {
        "bom": {
            "part_number": number,
            "manufacturer_info": vendor,
            "description": description,
        },
        "candidates": [],
        "required": True,
    }


@pytest.mark.parametrize(
    "description,filename,rejected",
    [
        (
            "TERMINAL, OTTA 6, BOLT CONNECTION",
            "Phoenix Type OTTA 6 Terminal Block.pdf",
            "Phoenix Type OTTA 6-T Terminal Block.pdf",
        ),
        (
            "TERMINAL, RT 8, BOLT CONNECTION",
            "Phoenix Type RT-8 Terminal Block.pdf",
            "Phoenix Type RT-80 Terminal Block.pdf",
        ),
        (
            "PUSHBUTTON, TYPE MCBH-00",
            "ABB MCBH-00 Holder.pdf",
            "ABB MCBH-001 Holder.pdf",
        ),
        (
            "PUSHBUTTON, TYPE MCB-10",
            "ABB MCB-10 Contact.pdf",
            "ABB MCB-10-X Contact.pdf",
        ),
        (
            "END CLAMP, E/UK",
            "Phoenix Type E-UK End Clamp.pdf",
            "Phoenix Type E-UKX End Clamp.pdf",
        ),
    ],
)
def test_description_type_codes_find_precise_reviewable_drawings(
    description, filename, rejected
):
    row = item(
        "W-651-684",
        "PHOENIX CONTACT - 0790433"
        if filename.startswith("Phoenix")
        else "ABB - 1SFA611610R1001",
        description,
    )["bom"]
    candidates = candidate_matches(row, [Path(filename), Path(rejected)])
    assert [c["path"] for c in candidates] == [str(Path(filename))]
    assert candidates[0]["lookup_kind"] == "type_model"
    assert not recommended_pdf(candidates[0])
    assert visible_pdf_choices(candidates) == [(0, candidates[0])]
    assert available_source(
        {"bom": row, "candidates": candidates, "required": True}
    ) == (None, "CHECK MODEL")


@pytest.mark.parametrize(
    "supplier", ["ABB - CL-100R", "ABB : CL-100R", "ABB \u2013 CL-100R"]
)
def test_supplier_separator_spellings(supplier):
    candidates = candidate_matches(
        item("W-100", supplier)["bom"],
        [Path("ABB CL100R drawing.pdf"), Path("ABB CL100RX drawing.pdf")],
    )
    assert len(candidates) == 1 and candidates[0]["score"] == 100


def test_options_are_not_required_in_the_filename_or_approved_as_the_variant():
    candidates = candidate_matches(
        item("73-253-913-001", "ELECTRO SWITCH - 74202D W/010B-2X9P")["bom"],
        [Path("Electroswitch 74202D.pdf")],
    )
    assert len(candidates) == 1 and candidates[0]["lookup_kind"] == "type_model"
    assert not recommended_pdf(candidates[0])


def test_shared_drawing_family_is_a_lead_and_never_searches_w_number():
    path = Path("73-153-002-01-02 COMBIFLEX COMPONENTS.pdf")
    matches = candidate_matches(
        item("73-153-002-006", "ABB - 5619 483-A")["bom"],
        [path, Path("73-153-0029.pdf")],
    )
    assert len(matches) == 1 and matches[0]["lookup_kind"] == "drawing_family"
    assert not recommended_pdf(matches[0])
    assert (
        candidate_matches(
            item("W-153-002-006", "")["bom"], [Path("W-153-002-01.pdf")]
        )
        == []
    )


def test_default_search_finds_exact_model_inside_supplier_catalog(
    project_files, tmp_path
):
    bom, root, catalog, _ = project_files
    project = build_bom_inventory(
        bom, [root], cache_path=tmp_path / "cache.sqlite"
    )
    candidate = project["items"][0]["candidates"][0]
    assert candidate["path"] == str(catalog) and candidate["pages_hint"] == [1]
    assert candidate["evidence"] == "native PDF text"
    assert project["text_search_coverage"]["mode"] == "all"
    assert project["text_search_coverage"]["pdfs_read"] == 1
    assert not project["items"][0]["confirmed_pdf"]


def test_supplier_model_is_also_searched_for_long_internal_number(tmp_path):
    bom = tmp_path / "bom.pdf"
    make_bom(bom, [("73-153-002-006", "ABB - 5619 483-A")])
    library = tmp_path / "library"
    library.mkdir()
    pdf = library / "73-153-002-01-02 COMBIFLEX COMPONENTS.pdf"
    make_pdf(pdf, ["ABB 5619 483-A\nALL DIMENSIONS IN INCHES\n.875 DIA."])
    result = build_bom_inventory(
        bom, [library], cache_path=tmp_path / "text.sqlite"
    )
    found = result["items"][0]["candidates"][0]
    assert found["evidence"] == "native PDF text" and found["pages_hint"] == [1]
    assert "5619 483-A" in found["matched_terms"]


def test_w_internal_number_is_searched_inside_pdf_without_supplier_name(tmp_path):
    pdf = tmp_path / 'mounting dimensions.pdf'
    make_pdf(pdf, ['W-654-852\nALL DIMENSIONS IN INCHES\n.22 DIA.'])
    row = item('W-654-852', 'C3CONTROLS - MRL125DLA-MPLLAR')
    search_pdf_text([row], [pdf], cache_path=tmp_path / 'search.sqlite')
    assert row['candidates']
    assert 'W-654-852' in row['candidates'][0]['matched_terms']
    assert row['candidates'][0]['pages_hint'] == [1]


def test_normal_and_explicit_full_search_both_cover_generic_files(tmp_path):
    bom = tmp_path / "bom.pdf"
    make_bom(bom, [("W-100", "ABB - CL-100R")])
    library = tmp_path / "library"
    library.mkdir()
    generic = library / "unnamed reference.pdf"
    make_pdf(generic, ["ABB CL-100R\nMounting drawing"])
    targeted = build_bom_inventory(
        bom, [library], cache_path=tmp_path / "text.sqlite"
    )
    assert targeted["items"][0]["candidates"][0]["path"] == str(generic)
    assert targeted["text_search_coverage"]["pdfs_requested"] == 1
    full = build_bom_inventory(
        bom, [library], search_text=True, cache_path=tmp_path / "text.sqlite"
    )
    assert full["items"][0]["candidates"][0]["path"] == str(generic)
    assert full["text_search_coverage"]["mode"] == "all"
    supplier_folder = library / "ABB" / "rev A"
    supplier_folder.mkdir(parents=True)
    generic.rename(supplier_folder / generic.name)
    assert relevant_text_paths(
        targeted["items"], [supplier_folder / generic.name]
    ) == [supplier_folder / generic.name]


def test_text_queries_use_exact_w_number_but_reject_wrong_brand_model_only(tmp_path):
    paths = [tmp_path / "reference.pdf", tmp_path / "other.pdf"]
    make_pdf(paths[0], ["ABB W-100 CL-100RX"])
    make_pdf(paths[1], ["OTHER CL-100R"])
    row = item("W-100", "ABB - CL-100R")
    assert search_pdf_text([row], paths, tmp_path / "text.sqlite") == []
    assert [c['path'] for c in row['candidates']] == [str(paths[0])]
    assert row['candidates'][0]['matched_terms'] == ['W-100']


def test_mixed_supplier_library_includes_pdfs_named_only_by_document_id(
    tmp_path,
):
    rows = [item("W-100", "ABB - CL-100R"), item("W-200", "STEGO - 01170.9-00")]
    paths = [
        tmp_path / name
        for name in ("ABB Type.pdf", "STEGO Thermostat.pdf", "1HDG818014.pdf")
    ]
    assert relevant_text_paths(rows, paths) == paths
    other = tmp_path / "project" / "unrelated drawing.pdf"
    assert relevant_text_paths(rows, [*paths, other]) == paths
    make_pdf(paths[0], ["ABB different model"])
    make_pdf(paths[1], ["STEGO different model"])
    make_pdf(paths[2], ["ABB CL-100R"])
    search_pdf_text(
        rows, relevant_text_paths(rows, paths), tmp_path / "text.sqlite"
    )
    assert rows[0]["candidates"][0]["path"] == str(paths[2])
    assert rows[1]["candidates"] == []


def test_type_mentions_in_unrelated_drawings_do_not_auto_compare(tmp_path):
    pdf = tmp_path / "unrelated panel.pdf"
    make_pdf(pdf, ["ABB\nAccessories: MCB-10"])
    row = item(
        "W-666-999-012", "ABB - 1SFA611610R1001", "PUSHBUTTON TYPE MCB-10"
    )
    search_pdf_text([row], [pdf], tmp_path / "text.sqlite")
    assert row["candidates"][0]["evidence"] == "native type/model text"
    assert not row["candidates"][0]["comparison_eligible"]
    assert comparison_sources(row)[0] == []


def test_corrupt_sqlite_cache_falls_back_and_does_not_erase_matches(tmp_path):
    cache = tmp_path / "broken.sqlite"
    cache.write_bytes(b"not a SQLite database")
    pdf = tmp_path / "ABB catalog.pdf"
    make_pdf(pdf, ["ABB CL-100R"])
    row = item("W-100", "ABB - CL-100R")
    errors = search_pdf_text([row], [pdf], cache)
    assert "cache unavailable" in errors[0]
    assert row["candidates"][0]["path"] == str(pdf)
    assert cache.read_bytes() == b"not a SQLite database"


def test_empty_and_broken_pdfs_report_incomplete_native_text_coverage(tmp_path):
    blank, broken, good = [
        tmp_path / name
        for name in ("ABB blank.pdf", "ABB broken.pdf", "ABB catalog.pdf")
    ]
    make_pdf(blank, [""])
    broken.write_bytes(b"invalid PDF")
    make_pdf(good, ["ABB CL-100R"])
    row = item("W-100", "ABB - CL-100R")
    report = {}
    errors = search_pdf_text(
        [row], [blank, broken, good], tmp_path / "text.sqlite", report=report
    )
    assert report["without_native_text"] == 1 and report["unreadable_pdfs"] == 1
    assert report["pdfs_read"] == 2 and len(errors) == 1
    assert row["candidates"][0]["path"] == str(good)


def test_changed_pdf_during_text_read_is_not_cached_or_matched(
    tmp_path, monkeypatch
):
    pdf = tmp_path / "ABB catalog.pdf"
    make_pdf(pdf, ["ABB CL-100R"])
    original = pymupdf.Page.get_text

    def changed(page, *args, **kwargs):
        text = original(page, *args, **kwargs)
        with pdf.open("ab") as stream:
            stream.write(b"\nchanged during read")
        return text

    monkeypatch.setattr(pymupdf.Page, "get_text", changed)
    row = item("W-100", "ABB - CL-100R")
    errors = search_pdf_text([row], [pdf], tmp_path / "text.sqlite")
    assert "changed while searching" in errors[0] and not row["candidates"]


def test_cancellation_inside_flat_folder_stops_indexing(tmp_path, monkeypatch):
    cancel = threading.Event()

    def filenames():
        yield "first.pdf"
        cancel.set()
        yield "second.pdf"

    monkeypatch.setattr(
        "input.bom_lookup.os.walk",
        lambda *a, **k: [(str(tmp_path), [], filenames())],
    )
    reports = []
    paths, _ = index_pdfs([tmp_path], cancel=cancel, root_reports=reports)
    assert [p.name for p in paths] == ["first.pdf"]
    assert reports[0]["status"] == "cancelled"
    with pytest.raises(PdfExtractionCancelled):
        search_pdf_text(
            [item("W-100", "ABB - CL-100R")],
            paths,
            tmp_path / "text.sqlite",
            cancel=cancel,
        )


def test_lookup_window_retains_more_than_eight_candidates(project_files):
    bom, folder, _, _ = project_files
    for n in range(12):
        make_pdf(folder / f"ABB CL-100R Rev {n}.pdf", ["model drawing"])
    rows, _, _ = find_bom_pdfs(bom, [folder])
    assert len(rows[0]["candidates"]) == 12


def test_rescan_with_different_roots_keeps_explicit_choice_valid(
    project_files, tmp_path
):
    bom, folder, catalog, _ = project_files
    prior = build_bom_inventory(
        bom, [folder], cache_path=tmp_path / "text.sqlite"
    )
    select_auto_pdf(prior["items"][0], str(catalog), "1")
    other = tmp_path / "other"
    other.mkdir()
    refreshed = build_bom_inventory(
        bom, [other], previous=prior, cache_path=tmp_path / "text.sqlite"
    )
    validate_inventory(refreshed)
    assert available_source(refreshed["items"][0])[0]["path"] == str(catalog)
    assert refreshed["items"][0]["candidates"][0]["manual"]


@pytest.mark.parametrize("change", ["none", "bom", "folders", "mode"])
def test_ui_rejects_stale_completed_search(project_files, tmp_path, change):
    bom, folder, _, panel = project_files
    project = build_bom_inventory(
        bom, [folder], cache_path=tmp_path / "text.sqlite"
    )
    root = tk.Tk()
    root.withdraw()
    tab = BomPdfTab(
        root,
        bom_path=tk.StringVar(value=str(bom)),
        panel_path=tk.StringVar(value=str(panel)),
        roots=tk.StringVar(value=str(folder)),
        on_compare=Mock(),
    )
    tab.auto_compare.set(False)
    try:
        tab.running = True
        if change == "bom":
            tab.bom_path.set(str(tmp_path / "other.pdf"))
        if change == "folders":
            tab.roots.set(str(tmp_path / "different"))
        if change == "mode":
            tab.search_text.set(True)
        tab.events.put(("done", "search", deepcopy(project)))
        tab._poll()
        assert bool(tab.project) == (change == "none")
        if change != "none":
            assert "Search inputs changed" in tab.status.get()
        assert not tab.running
    finally:
        root.destroy()


def test_strong_model_does_not_hide_mounting_family_pdf_from_numeric_check():
    row = item("X-001-070", "SEL - 2411A1A3A3A3A3A0440")
    row["candidates"] = candidate_matches(
        row["bom"],
        [
            Path("SEL 2411A1A3A3A3A3A0440 processor.pdf"),
            Path("SEL 2411 mounting plate.pdf"),
            Path("SEL 2411 Instruction Manual.pdf"),
        ],
    )
    sources, _ = comparison_sources(row)
    assert {Path(s["path"]).name for s in sources} == {
        "SEL 2411A1A3A3A3A3A0440 processor.pdf",
        "SEL 2411 mounting plate.pdf",
    }
    row["auto_pdf"] = {"path": "SEL 2411 mounting plate.pdf", "pages": [1]}
    assert [s["path"] for s in comparison_sources(row)[0]] == [
        "SEL 2411 mounting plate.pdf"
    ]
