"""Multiple shared/local search roots survive editing, searching and reload."""

import json
from pathlib import Path
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_pdf_inventory import build_bom_inventory
from input.bom_lookup import _plain_windows_path, index_pdfs
from input.pdf_dimensions import file_digest
from input.search_folders import format_search_folders, parse_search_folders
from part_discovery_ui import PartDiscoveryTab
from search_folders_ui import SearchFolderEditor
from test_bom_pdf_inventory import make_bom


@pytest.mark.parametrize(
    "value,expected",
    [
        ("", []),
        (" \n\r\n ; ", []),
        ("C:\\Parts\nD:\\Drawings", [r"C:\Parts", r"D:\Drawings"]),
        (
            "C:\\Parts; D:\\Drawings\r\nE:\\PDFs",
            [r"C:\Parts", r"D:\Drawings", r"E:\PDFs"],
        ),
        (
            r"\\Synology_NAS\Engineering\Phil's Files\PDF Files",
            [r"\\Synology_NAS\Engineering\Phil's Files\PDF Files"],
        ),
        (
            '"C:\\Parts; Final"; "D:\\Drawings"',
            [r"C:\Parts; Final", r"D:\Drawings"],
        ),
        (
            "C:\\Parts\\;c:/parts\nC:\\Parts\\.\nD:\\PDFs",
            ["C:\\Parts\\", r"D:\PDFs"],
        ),
        (
            "\\\\NAS\\Engineering\\; //nas/engineering\n\\\\NAS\\Other",
            ["\\\\NAS\\Engineering\\", r"\\NAS\Other"],
        ),
    ],
)
def test_paths_preserve_windows_names_and_deduplicate(value, expected):
    assert parse_search_folders(value) == expected
    assert parse_search_folders(format_search_folders(expected)) == expected


def test_searches_both_folders_recursively_and_continues_after_missing_root(
    tmp_path,
):
    first, second = tmp_path / "first", tmp_path / "second"
    (first / "subfolder").mkdir(parents=True)
    second.mkdir()
    a, b = first / "subfolder" / "part-a.pdf", second / "part-b.PDF"
    a.write_bytes(b"fixture")
    b.write_bytes(b"fixture")
    (second / "other.txt").write_text("not a drawing")
    paths = parse_search_folders(
        f"{first}\n{tmp_path / 'missing'}\n{second}\n{first / 'subfolder'}"
    )
    files, errors = index_pdfs(paths)
    assert set(files) == {a, b}
    assert len(files) == 2
    assert len(errors) == 1 and "missing" in errors[0]


@pytest.fixture
def window():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.mark.parametrize("parent_first", (True, False))
def test_overlapping_roots_scan_each_folder_once(
    tmp_path, monkeypatch, parent_first
):
    import os

    parent = tmp_path / "Engineering"
    child = parent / "Master File"
    other = parent / "Other Parts"
    child.mkdir(parents=True)
    other.mkdir()
    files = {child / "switch.pdf", other / "hmi.PDF"}
    for file in files:
        file.write_bytes(b"fixture")
    visited = []
    original_walk = os.walk

    def tracked_walk(root, **kwargs):
        for folder, directories, filenames in original_walk(root, **kwargs):
            visited.append(os.path.normcase(os.path.abspath(folder)))
            yield folder, directories, filenames

    monkeypatch.setattr("input.bom_lookup.os.walk", tracked_walk)
    roots = [parent, child] if parent_first else [child, parent]
    reports = []
    found, errors = index_pdfs(roots, root_reports=reports)
    assert set(found) == files and len(found) == 2 and not errors
    assert len(visited) == len(set(visited)) == 3
    assert sum(r["new_pdfs"] for r in reports) == 2
    if parent_first:
        assert reports[1]["covered_by"] == str(parent)


def test_partial_parent_search_still_retries_explicit_child(
    tmp_path, monkeypatch
):
    import os

    parent = tmp_path / "Engineering"
    child = parent / "Master File"
    child.mkdir(parents=True)
    file = child / "switch.pdf"
    file.write_bytes(b"fixture")
    original_walk = os.walk
    walked = []

    def partial_walk(root, **kwargs):
        normal_root = Path(_plain_windows_path(root))
        walked.append(normal_root)
        if normal_root == parent:
            yield str(parent), [], []
            kwargs["onerror"](PermissionError("Nested folder unavailable"))
        else:
            yield from original_walk(root, **kwargs)

    monkeypatch.setattr("input.bom_lookup.os.walk", partial_walk)
    reports = []
    found, errors = index_pdfs([parent, child], root_reports=reports)
    assert found == [file] and len(errors) == 1
    assert walked == [parent, child]
    assert reports[0]["status"] == "partial"
    assert reports[1]["status"] == "searched" and reports[1]["new_pdfs"] == 1


def test_similar_folder_names_are_not_treated_as_subfolders(tmp_path):
    first, second = tmp_path / "Engineering", tmp_path / "Engineering Archive"
    first.mkdir()
    second.mkdir()
    files = {first / "a.pdf", second / "b.pdf"}
    for file in files:
        file.write_bytes(b"fixture")
    found, errors = index_pdfs([first, second])
    assert set(found) == files and not errors


def test_editor_paste_sync_add_remove_and_trace_cleanup(window):
    variable = tk.StringVar(value=r"C:\Parts; D:\PDFs")
    first = SearchFolderEditor(window, variable)
    second = SearchFolderEditor(window, variable)
    assert first.text.get("1.0", "end-1c") == "C:\\Parts\nD:\\PDFs"
    first.text.delete("1.0", "end")
    first.text.insert("1.0", "\\\\NAS\\Engineering\nC:\\Local PDFs")
    window.update()
    assert second.text.get("1.0", "end-1c") == variable.get()
    with patch(
        "search_folders_ui.filedialog.askdirectory",
        return_value=r"D:\Parts; Final",
    ):
        second.add_button.invoke()
    assert parse_search_folders(variable.get()) == [
        r"\\NAS\Engineering",
        r"C:\Local PDFs",
        r"D:\Parts; Final",
    ]
    with patch(
        "search_folders_ui.filedialog.askdirectory",
        return_value="//nas/engineering/",
    ):
        first.add_button.invoke()
    assert len(parse_search_folders(variable.get())) == 3
    first.text.tag_add("sel", "2.0", "3.0")
    first.remove_button.invoke()
    assert parse_search_folders(variable.get()) == [
        r"\\NAS\Engineering",
        r"D:\Parts; Final",
    ]
    second.text.mark_set("insert", "2.0")
    second.remove_button.invoke()
    assert parse_search_folders(variable.get()) == [r"\\NAS\Engineering"]
    with patch("search_folders_ui.filedialog.askdirectory", return_value=""):
        first.add_button.invoke()
    assert parse_search_folders(variable.get()) == [r"\\NAS\Engineering"]
    assert len(variable.trace_info()) == 2
    first.destroy()
    assert len(variable.trace_info()) == 1
    variable.set(r"E:\Replacement")
    assert second.text.get("1.0", "end-1c") == r"E:\Replacement"


def test_search_tabs_share_folders_and_pass_both_roots_to_workers(
    window, tmp_path
):
    bom = tmp_path / "bom.pdf"
    make_bom(bom)
    outline, panel = tmp_path / "outline.pdf", tmp_path / "panel.dxf"
    outline.touch()
    panel.touch()
    material = SimpleNamespace(
        report={
            "material_list": {"sha256": file_digest(outline)},
            "actual_bom": {"sha256": file_digest(bom)},
        },
        material_path=tk.StringVar(value=str(outline)),
    )
    tree = PartDiscoveryTab(window, material_tab=material, on_compare=Mock())
    tree.outline_path.set(str(outline))
    tree.panel_path.set(str(panel))
    tab = BomPdfTab(
        window,
        bom_path=tk.StringVar(value=str(bom)),
        panel_path=tree.panel_path,
        roots=tree.roots,
        on_compare=Mock(),
    )
    folders = [r"\\NAS\Engineering\Master File", r"C:\Local Parts"]
    tab.folder_editor.text.delete("1.0", "end")
    tab.folder_editor.text.insert("1.0", format_search_folders(folders))
    window.update()
    assert tree.folder_editor.text.get(
        "1.0", "end-1c"
    ) == format_search_folders(folders)
    with patch.object(tab, "_start") as start:
        tab._find()
    assert start.call_args.args[1]["roots"] == folders
    with patch("part_discovery_ui.threading.Thread") as worker:
        tree._start()
    assert worker.call_args.kwargs["args"][4] == folders


def test_inventory_save_load_preserves_current_folders_and_updates_shared_editor(
    window, tmp_path
):
    bom = tmp_path / "bom.pdf"
    make_bom(bom)
    roots = tk.StringVar()
    other = SearchFolderEditor(window, roots)
    tab = BomPdfTab(
        window,
        bom_path=tk.StringVar(value=str(bom)),
        panel_path=tk.StringVar(),
        roots=roots,
        on_compare=Mock(),
    )
    tab.auto_compare.set(False)
    tab.project = build_bom_inventory(bom, [])
    paths = [r"\\NAS\Engineering\Phil's Files\PDF Files", r"C:\Parts; Final"]
    roots.set(format_search_folders(paths))
    saved = tmp_path / "inventory.json"
    with patch(
        "bom_pdf_ui.filedialog.asksaveasfilename", return_value=str(saved)
    ):
        tab._save()
    assert json.loads(saved.read_text())["search_folders"] == paths
    roots.set(r"D:\Other")
    with patch(
        "bom_pdf_ui.filedialog.askopenfilename", return_value=str(saved)
    ):
        tab._load()
    assert parse_search_folders(roots.get()) == paths
    assert other.text.get("1.0", "end-1c") == format_search_folders(paths)
