"""Double-click opens the clicked model's PDF without approving or changing it."""

from copy import deepcopy
from types import SimpleNamespace
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from bom_pdf_ui import BomPdfTab
from comparison.bom_pdf_inventory import build_bom_inventory
from comparison.part_discovery import build_part_tree
from part_discovery_ui import PartDiscoveryTab
from pdf_open_ui import model_pdf_path, open_pdf
from test_bom_pdf_inventory import make_pdf, project_files
from test_part_discovery import _inputs


@pytest.fixture
def window():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def drawings(tmp_path):
    paths = [tmp_path / "Model A.pdf", tmp_path / "Model B.pdf"]
    for path in paths:
        make_pdf(path, ["Mounting drawing"])
    return paths


def candidate(path, score=100):
    return {"path": str(path), "score": score, "reason": "Full model"}


def click(tab, row, *, region="cell"):
    with patch.object(
        tab.tree, "identify_region", return_value=region
    ), patch.object(tab.tree, "identify_row", return_value=row):
        return tab._double_click(SimpleNamespace(x=20, y=40))


def bom_tab(window, project_files, drawings):
    project = build_bom_inventory(project_files[0], [])
    for index, path in enumerate(drawings):
        project["items"][index]["candidates"] = [candidate(path)]
    tab = BomPdfTab(
        window,
        bom_path=tk.StringVar(value=str(project_files[0])),
        panel_path=tk.StringVar(),
        roots=tk.StringVar(),
        on_compare=Mock(),
    )
    tab.auto_compare.set(False)
    tab.project = project
    tab._populate()
    return tab


def part_tab(window, drawings):
    outline, report, _ = _inputs()
    tab = PartDiscoveryTab(
        window, material_tab=SimpleNamespace(report=report), on_compare=Mock()
    )
    tab.tree_data = build_part_tree(outline, report)
    tab.tree_data["nodes"][0]["candidates"][0]["pdf_candidates"] = [
        candidate(p) for p in drawings
    ]
    tab._populate()
    return tab


def test_model_resolution_uses_unique_match_or_reviewed_choice_without_guessing(
    drawings,
):
    candidates = [candidate(drawings[0]), candidate(drawings[1], 40)]
    assert model_pdf_path(candidates) == str(drawings[0])
    assert model_pdf_path(candidates, {"path": str(drawings[1])}) == str(
        drawings[1]
    )
    assert model_pdf_path([candidate(p) for p in drawings]) is None
    assert model_pdf_path([]) is None
    assert model_pdf_path([candidate(drawings[0], 40)]) is None
    assert model_pdf_path([candidates[0], candidates[0]]) == str(drawings[0])


def test_double_click_bom_model_opens_correct_file_despite_stale_selection(
    window, project_files, drawings
):
    tab = bom_tab(window, project_files, drawings)
    rows = tab.tree.get_children()
    tab.tree.selection_set(rows[0])
    before = deepcopy(tab.project)
    assert tab.tree.bind("<Double-1>")
    with patch("pdf_open_ui.os.startfile") as viewer:
        assert click(tab, rows[1]) == "break"
    viewer.assert_called_once_with(str(drawings[1]))
    assert tab.project == before


def test_bom_multiple_revisions_expand_until_an_explicit_pdf_is_clicked(
    window, project_files, drawings
):
    tab = bom_tab(window, project_files, drawings)
    tab.project["items"][0]["candidates"] = [candidate(p) for p in drawings]
    tab._populate()
    row = tab.tree.get_children()[0]
    with patch("pdf_open_ui.os.startfile") as viewer:
        assert click(tab, row) == "break"
        viewer.assert_not_called()
        assert tab.tree.item(row, "open")
        pdf = tab.tree.get_children(f"{row}:choices")[1]
        assert click(tab, pdf) == "break"
    viewer.assert_called_once_with(str(drawings[1]))
    assert not tab.project["items"][0]["confirmed_pdf"]
    assert "auto_pdf" not in tab.project["items"][0]


def test_bom_opens_previously_chosen_pdf_from_the_model_row(
    window, project_files, drawings
):
    tab = bom_tab(window, project_files, drawings)
    item = tab.project["items"][0]
    item["candidates"] = [candidate(p) for p in drawings]
    item["auto_pdf"] = {"path": str(drawings[1]), "pages": [1]}
    tab._populate()
    with patch("pdf_open_ui.os.startfile") as viewer:
        click(tab, tab.tree.get_children()[0])
    viewer.assert_called_once_with(str(drawings[1]))


@pytest.mark.parametrize(
    "region,row",
    [
        ("heading", "ignored"),
        ("separator", "ignored"),
        ("nothing", ""),
        ("cell", ""),
    ],
)
def test_header_and_blank_double_clicks_do_not_open_the_previous_selection(
    window, project_files, drawings, region, row
):
    tab = bom_tab(window, project_files, drawings)
    tab.tree.selection_set(tab.tree.get_children()[0])
    with patch("pdf_open_ui.os.startfile") as viewer:
        assert click(tab, row, region=region) is None
    viewer.assert_not_called()


def test_missing_model_pdf_shows_next_step_without_opening_another_file(
    window, project_files, drawings
):
    tab = bom_tab(window, project_files, drawings)
    tab.project["items"][1]["candidates"] = []
    tab._populate()
    with patch("pdf_open_ui.os.startfile") as viewer:
        click(tab, tab.tree.get_children()[1])
    viewer.assert_not_called()
    assert "Add PDF" in tab.status.get()


def test_part_tree_pdf_double_click_opens_clicked_pdf_and_keeps_groups_expandable(
    window, drawings
):
    tab = part_tab(window, drawings)
    pdfs = [
        row for row, position in tab.tree_items.items() if position[0] == "pdf"
    ]
    tab.tree.selection_set(pdfs[0])
    before = deepcopy(tab.tree_data)
    assert tab.tree.bind("<Double-1>")
    with patch("pdf_open_ui.os.startfile") as viewer:
        assert click(tab, pdfs[1]) == "break"
    viewer.assert_called_once_with(str(drawings[1]))
    assert tab.tree_data == before
    equipment = tab.tree.get_children()[0]
    with patch("pdf_open_ui.os.startfile") as viewer:
        assert click(tab, equipment) is None
    viewer.assert_not_called()


def test_part_tree_model_opens_single_full_match_but_does_not_guess_a_revision(
    window, drawings
):
    tab = part_tab(window, drawings[:1])
    row = next(
        row
        for row, position in tab.tree_items.items()
        if position[0] == "candidate"
    )
    with patch("pdf_open_ui.os.startfile") as viewer:
        click(tab, row)
    viewer.assert_called_once_with(str(drawings[0]))
    tab.tree_data["nodes"][0]["candidates"][0]["pdf_candidates"].append(
        candidate(drawings[1])
    )
    tab._populate()
    row = next(
        row
        for row, position in tab.tree_items.items()
        if position[0] == "candidate"
    )
    with patch("pdf_open_ui.os.startfile") as viewer:
        click(tab, row)
    viewer.assert_not_called()
    assert tab.tree.item(row, "open")


def test_part_tree_device_part_row_opens_its_pdf_without_selecting_the_child(
    window, drawings
):
    tab = part_tab(window, drawings[:1])
    node = next(
        n for n in tab.tree_data["nodes"] if n.get("kind") == "device_part"
    )
    node["candidates"][0]["pdf_candidates"] = [candidate(drawings[0])]
    tab._populate()
    index = tab.tree_data["nodes"].index(node)
    row = next(
        r
        for r, position in tab.tree_items.items()
        if position == ("plate", index, None, None)
    )
    with patch("pdf_open_ui.os.startfile") as viewer:
        assert click(tab, row) == "break"
    viewer.assert_called_once_with(str(drawings[0]))


@pytest.mark.parametrize('preference', ['auto_pdf', 'confirmed_pdf'])
def test_discovery_bom_row_opens_visible_manual_instead_of_hidden_preference(
    window, project_files, drawings, preference
):
    tab = bom_tab(window, project_files, drawings)
    tab.pdf_discovery_only = True
    item = tab.project['items'][0]
    item['candidates'] = [
        dict(candidate(drawings[0], 110), dimensional_pdf=False, drawing_rejection='Project document'),
        dict(candidate(drawings[1]), dimensional_pdf=True, dimension_pages=[1]),
    ]
    item[preference] = {'path': str(drawings[0]), 'pages': [1]}
    tab._populate()
    assert [(i, pi) for i, pi in tab.locations.values() if i == 0 and pi is not None] == [(0, 1)]
    before = deepcopy(tab.project)
    row = next(r for r, location in tab.locations.items() if location == (0, None))
    with patch('pdf_open_ui.os.startfile') as viewer:
        click(tab, row)
    viewer.assert_called_once_with(str(drawings[1]))
    assert tab.project == before


@pytest.mark.parametrize('preference', ['auto_pdf', 'confirmed_pdf'])
def test_discovery_part_row_opens_visible_manual_instead_of_hidden_preference(
    window, drawings, preference
):
    tab = part_tab(window, drawings)
    tab.pdf_discovery_only = True
    model = tab.tree_data['nodes'][0]['candidates'][0]
    model['pdf_candidates'] = [
        dict(candidate(drawings[0], 110), dimensional_pdf=False, drawing_rejection='Project document'),
        dict(candidate(drawings[1]), dimensional_pdf=True, dimension_pages=[1]),
    ]
    model[preference] = {'path': str(drawings[0]), 'pages': [1]}
    tab._populate()
    row = next(r for r, pos in tab.tree_items.items() if pos == ('candidate', 0, 0, None))
    before = deepcopy(tab.tree_data)
    with patch('pdf_open_ui.os.startfile') as viewer:
        click(tab, row)
    viewer.assert_called_once_with(str(drawings[1]))
    assert tab.tree_data == before


def test_discovery_hmi_resolution_opens_only_displayed_first_pdf(drawings):
    candidates = [dict(candidate(path), dimensional_pdf=True) for path in drawings]
    bom = {'part_number': 'HMI', 'description': 'HMI'}
    assert model_pdf_path(candidates, part_drawings_only=True, bom=bom) == str(drawings[0])
    assert model_pdf_path(candidates, part_drawings_only=True) is None
    assert model_pdf_path([], {'path': str(drawings[0])}, part_drawings_only=True) is None


def test_discovery_bom_open_follows_displayed_hmi_with_historical_pass_pin(window, project_files, drawings):
    tab = bom_tab(window, project_files, drawings)
    tab.pdf_discovery_only = True
    item = tab.project['items'][0]
    item['bom']['description'] = 'HMI'
    item['candidates'] = [dict(candidate(path), dimensional_pdf=True, dimension_pages=[1]) for path in drawings]
    item.pop('pdf_shortlist', None)
    item['candidate_comparisons'] = [{
        'status': 'PASS', 'source_pdf': {'path': str(drawings[1]), 'pages': [1]},
        'comparison': {'results': {}},
    }]
    tab._populate()
    assert [pi for i, pi in tab.locations.values() if i == 0 and pi is not None] == [1]
    row = next(r for r, pos in tab.locations.items() if pos == (0, None))
    with patch('pdf_open_ui.os.startfile') as viewer:
        click(tab, row)
    viewer.assert_called_once_with(str(drawings[1]))


@pytest.mark.parametrize("fault", ["missing", "viewer", "not-pdf"])
def test_open_failure_is_reported_without_launching_another_file(
    window, drawings, fault
):
    path = drawings[0]
    if fault == "missing":
        path = path.with_name("missing.pdf")
    elif fault == "not-pdf":
        path = path.with_suffix(".exe")
        path.write_text("do not launch")
    with patch(
        "pdf_open_ui.os.startfile",
        side_effect=OSError("Viewer unavailable")
        if fault == "viewer"
        else None,
    ) as viewer, patch("pdf_open_ui.messagebox.showerror") as error:
        open_pdf(str(path), window)
    error.assert_called_once()
    assert viewer.call_count == (1 if fault == "viewer" else 0)
