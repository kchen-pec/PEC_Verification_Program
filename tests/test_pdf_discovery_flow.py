"""PDF discovery includes every part without running measurement checks."""

from unittest.mock import patch
from copy import deepcopy
import ntpath
import json
import tkinter as tk
from pathlib import Path
import pytest

from comparison.bom_pdf_inventory import build_bom_inventory, add_pdf_candidate, validate_inventory
from comparison.pdf_choices import apply_part_exclusions
from test_bom_pdf_inventory import make_bom, make_pdf
from test_bom_workflow import workflow, connected_project, wait_ui


def test_discovery_keeps_relay_pdfs_and_restores_old_automatic_exclusions(
    tmp_path, monkeypatch
):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    library = tmp_path / 'library'
    library.mkdir()
    drawing = library / '73-123-001-001 relay.pdf'
    make_pdf(drawing, ['RELAY MOUNTING DRAWING'])
    row = {
        'item': '1',
        'part_number': '73-123-001-001',
        'description': 'RELAY',
        'manufacturer_info': '',
        'location': 'R1',
        'page': 1,
        'quantity': '1',
    }
    monkeypatch.setattr(
        'comparison.bom_pdf_inventory.read_bom_rows', lambda _: [row]
    )
    old = build_bom_inventory(bom, [library], automatic_text=False)
    assert old['items'][0]['candidates'] == []
    result = build_bom_inventory(
        bom,
        [library],
        previous=old,
        pdf_discovery_only=True,
        automatic_text=False,
    )
    assert result['items'][0]['required']
    assert result['items'][0]['candidates'][0]['path'] == str(drawing)
    apply_part_exclusions(result)
    assert result['items'][0]['candidates']
    manual = library / 'manual addition.pdf'
    make_pdf(manual, ['Alternate relay drawing'])
    add_pdf_candidate(result['items'][0], manual, include_excluded=True)
    assert len(result['items'][0]['candidates']) == 2
    validate_inventory(result)


def test_active_workflow_has_no_checks_or_automatic_comparison(workflow):
    root, frame = workflow
    assert len(frame.tabs.tabs()) == 2
    assert all(
        'Checks' not in frame.tabs.tab(tab, 'text') for tab in frame.tabs.tabs()
    )
    assert frame.pdfs.pdf_discovery_only
    assert not frame.pdfs.show_more_pdfs.get()
    assert 'comparison' in frame.pdfs.tree['displaycolumns']
    assert frame.pdfs.tree.heading('comparison', 'text') == 'Review'
    assert not frame.pdfs.compare_button.winfo_manager()
    assert not frame.pdfs.summary_button.winfo_manager()
    frame.pdfs.auto_compare.set(True)
    with patch.object(frame.pdfs, '_start') as start:
        frame.pdfs._queue_auto_compare(force=True)
        frame.pdfs._maybe_auto_compare()
        root.update()
    start.assert_not_called()


def test_same_filename_different_contents_remain_selectable_in_both_views(
    workflow, tmp_path
):
    root, frame = workflow
    item = frame.pdfs.project['items'][0]
    first = item['candidates'][0]
    alternate = tmp_path / 'another folder' / ntpath.basename(first['path'])
    alternate.parent.mkdir()
    make_pdf(alternate, ['Different content at another path'])
    item['candidates'].append(dict(first, path=str(alternate)))
    item['auto_pdf'] = {'path': str(alternate), 'pages': [1]}
    before = deepcopy(item['candidates'])
    frame.sync()
    root.update()
    rows = [
        (i, pi)
        for i, pi in frame.pdfs.locations.values()
        if i == 0
        and pi is not None
        and ntpath.basename(item['candidates'][pi]['path']) == alternate.name
    ]
    assert len(rows) == 2
    assert item['candidates'][rows[0][1]]['path'] == str(alternate)
    assert item['candidates'] == before
    matches = {}
    for kind, ni, ci, pi in frame.parts.tree_items.values():
        if kind == 'pdf':
            candidate = frame.parts.tree_data['nodes'][ni]['candidates'][ci]
            if (
                candidate.get('inventory_index') == 0
                and ntpath.basename(candidate['pdf_candidates'][pi]['path'])
                == alternate.name
            ):
                matches.setdefault((ni, ci), []).append(
                    candidate['pdf_candidates'][pi]['path']
                )
    assert matches and all(
        set(paths) == {first['path'], str(alternate)}
        for paths in matches.values()
    )


def test_details_toggles_controls_without_evidence_pane_or_changing_results(
    workflow,
):
    _, frame = workflow
    tab = frame.pdfs
    before = deepcopy(tab.project)
    rows = dict(tab.locations)
    assert not tab.switch_controls.winfo_manager()
    assert str(tab.evidence) not in tuple(map(str, tab.split.panes()))
    assert 'pdf' not in tab.tree['displaycolumns']
    tab.show_details.set(True)
    tab._toggle_details()
    assert tab.switch_controls.winfo_manager() == 'pack'
    assert str(tab.evidence) not in tuple(map(str, tab.split.panes()))
    assert 'pdf' in tab.tree['displaycolumns']
    tab.show_details.set(False)
    tab._toggle_details()
    assert str(tab.evidence) not in tuple(map(str, tab.split.panes()))
    assert tab.project == before
    assert tab.locations == rows


@pytest.mark.parametrize(
    'replacement', ['project', 'missing', 'unreadable', 'legacy']
)
def test_load_refreshes_saved_pdf_evidence_before_showing_results(
    workflow, tmp_path, replacement
):
    root, frame = workflow
    project = deepcopy(frame.pdfs.project)
    source = Path(project['items'][0]['candidates'][0]['path'])
    if replacement == 'legacy':
        for item in project['items']:
            for candidate in item['candidates']:
                candidate.pop('dimension_sha256', None)
    saved = tmp_path / 'saved-inventory.json'
    saved.write_text(json.dumps(project), encoding='utf-8')
    if replacement == 'project':
        make_pdf(
            source,
            ['ENGINEERING BILL OF MATERIALS\nUnrelated project reference'],
        )
    elif replacement == 'missing':
        source.unlink()
    elif replacement == 'unreadable':
        source.write_bytes(b'broken PDF')
    with patch(
        'bom_pdf_ui.filedialog.askopenfilename', return_value=str(saved)
    ):
        frame.load()
    assert frame.pdfs.running
    candidate = frame.pdfs.project['items'][0]['candidates'][0]
    assert not candidate['dimensional_pdf'] and not candidate['dimension_pages']
    wait_ui(root, lambda: not frame.pdfs.running)
    candidate = frame.pdfs.project['items'][0]['candidates'][0]
    shown = {
        frame.pdfs.project['items'][i]['candidates'][pi]['path']
        for i, pi in frame.pdfs.locations.values()
        if pi is not None
    }
    assert (str(source) in shown) == (replacement == 'legacy')
    assert candidate['dimensional_pdf'] == (replacement == 'legacy')
    assert len(frame.pdfs.project['items'][0]['candidates']) == len(
        project['items'][0]['candidates']
    )
    assert not frame.pdfs.project.get('automatic_comparison')
    for node in frame.parts.tree_data['nodes']:
        for model in node['candidates']:
            for pdf in model['pdf_candidates']:
                if pdf['path'] == str(source):
                    assert pdf['dimensional_pdf'] == (replacement == 'legacy')
