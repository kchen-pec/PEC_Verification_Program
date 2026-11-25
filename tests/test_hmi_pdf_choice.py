"""HMI discovery keeps all qualifying drawings with original source indices."""

from copy import deepcopy
import tkinter as tk

import pytest

from comparison.pdf_choices import visible_pdf_choices
from test_bom_workflow import workflow, connected_project


def choices():
    return [
        {
            'path': 'HMI mounting.pdf',
            'score': 100,
            'reason': 'Model lead',
            'dimensional_pdf': True,
            'dimension_pages': [1],
        },
        {
            'path': 'HMI cutout.pdf',
            'score': 110,
            'reason': 'Model lead',
            'dimensional_pdf': True,
            'dimension_pages': [2],
        },
        {
            'path': 'HMI manual.pdf',
            'score': 100,
            'reason': 'Model lead',
            'dimensional_pdf': True,
            'dimension_pages': [5],
        },
        {
            'path': 'Other Project HMI.pdf',
            'score': 120,
            'reason': 'Mentioned in project',
            'dimensional_pdf': False,
            'drawing_rejection': 'Project document',
        },
    ]


@pytest.mark.parametrize(
    'bom',
    [
        {'part_number': 'HMI', 'description': 'MULTI FUNCTION DISPLAY UNIT'},
        {'part_number': 'W-100', 'description': 'HMI DISPLAY'},
        {'part_number': 'W-100', 'description': 'HUMAN-MACHINE INTERFACE'},
        {'part_number': 'W-100', 'description': 'OPERATOR INTERFACE'},
    ],
)
def test_hmi_returns_all_filtered_ranked_pdfs_without_erasing_candidates(bom):
    candidates = choices()
    before = deepcopy(candidates)
    expected = visible_pdf_choices(candidates, part_drawings_only=True, all_matches=True)
    assert visible_pdf_choices(
        candidates, part_drawings_only=True, bom=bom, all_matches=True
    ) == expected
    assert (
        len(
            visible_pdf_choices(
                candidates, part_drawings_only=True, bom=bom, show_more=True
            )
        )
        == 3
    )
    assert [index for index, _ in expected] == [1, 0, 2]
    assert candidates == before


def test_explicit_hmi_selection_wins_and_missing_drawing_does_not_fall_back_to_project():
    candidates = choices()
    bom = {'part_number': 'HMI'}
    selected = visible_pdf_choices(
        candidates, part_drawings_only=True, bom=bom, pinned=['HMI manual.pdf'], all_matches=True
    )
    assert selected == [(2, candidates[2]), (1, candidates[1]), (0, candidates[0])]
    assert (
        visible_pdf_choices(candidates[-1:], part_drawings_only=True, bom=bom)
        == []
    )
    assert (
        len(
            visible_pdf_choices(
                candidates,
                part_drawings_only=True,
                bom={'part_number': 'SWITCH'},
                all_matches=True,
            )
        )
        == 3
    )


def test_hmi_alternatives_remain_selectable_in_both_workflow_views(workflow):
    root, frame = workflow
    item = frame.pdfs.project['items'][0]
    previous = deepcopy(item['bom'])
    item['bom'].update(part_number='HMI', description='HMI DISPLAY')
    item['candidates'] = choices()
    item['confirmed_pdf'] = None
    item.pop('auto_pdf', None)
    tree = frame.pdfs.project['outline_organization']['tree']
    for node in tree['nodes']:
        for candidate in node['candidates']:
            if candidate.get('bom') == previous:
                candidate['bom'] = deepcopy(item['bom'])
    frame.material.report = None
    frame.sync()
    root.update()
    assert [
        pi
        for i, pi in frame.pdfs.locations.values()
        if i == 0 and pi is not None
    ] == [1]
    groups = list(frame.pdfs.deferred_pdfs.pending)
    assert groups
    for group in groups:
        frame.pdfs.tree.focus(group)
        frame.pdfs.tree.event_generate('<<TreeviewOpen>>')
    assert [pi for i, pi in frame.pdfs.locations.values() if i == 0 and pi is not None] == [1, 0, 2]
    assert len(item['candidates']) == 4
    frame.pdfs.show_more_pdfs.set(True)
    frame.parts.show_more_pdfs.set(True)
    frame.sync()
    root.update()
    assert [
        pi
        for i, pi in frame.pdfs.locations.values()
        if i == 0 and pi is not None
    ] == [1, 0, 2]
    by_part = {}
    for kind, ni, ci, pi in frame.parts.tree_items.values():
        if kind == 'pdf':
            candidate = frame.parts.tree_data['nodes'][ni]['candidates'][ci]
            if candidate.get('inventory_index') == 0:
                by_part.setdefault((ni, ci), []).append(pi)
    assert by_part and all(indices == [1, 0, 2] for indices in by_part.values())
    assert len(item['candidates']) == 4
