"""The requested part outranks generic dimensional drawings in both views."""

from copy import deepcopy
from unittest.mock import patch

import pytest

from comparison.pdf_choices import part_number_match, visible_pdf_choices
from comparison.pdf_shortlist import shortlist_input_key
from test_bom_workflow import connected_project, workflow

BOM = {'part_number': '73-151-146-001', 'description': 'CONTROL SWITCH'}


def drawing(path, score=110, **extra):
    return dict(
        path=path,
        score=score,
        reason='Keyword: CONTROL SWITCH',
        dimensional_pdf=True,
        dimension_pages=[1],
        lookup_kind='keyword',
        **extra
    )


@pytest.mark.parametrize(
    'path,expected',
    [
        (r'C:\Parts\73-151-146-001 Instruction Manual.pdf', True),
        ('//NAS/Parts/73_151_146_001 Rev 02.pdf', True),
        ('73151146001 Mounting.pdf', True),
        ('73-151-146-0019 Mounting.pdf', False),
        ('73-151-146 Mounting.pdf', False),
        (r'C:\73-151-146-001\Control Switch Mounting.pdf', False),
    ],
)
def test_part_identifier_matches_filename_without_promoting_folder_or_prefix(
    path, expected
):
    assert part_number_match(drawing(path), BOM) == expected


@pytest.mark.parametrize('discovery', [False, True])
def test_exact_part_manual_is_first_even_when_generic_mounting_scores_higher(
    discovery,
):
    candidates = [
        drawing('73-251-753-01-01 Control Switch Mounting Panel.pdf', 150),
        drawing('73-251-638-001 Rev 02 Control Switch.pdf', 130),
        drawing('73-151-146-001 Instruction Manual.pdf', 20),
    ]
    before = deepcopy(candidates)
    choices = visible_pdf_choices(
        candidates, show_more=True, part_drawings_only=discovery, bom=BOM
    )
    assert choices[0] == (2, candidates[2])
    assert candidates == before


def test_exact_native_identifier_outranks_keywords_but_family_terms_do_not():
    generic = drawing('Control Switch Mounting.pdf', 150)
    exact = drawing(
        'Supplier Manual.pdf',
        80,
        evidence='native PDF text',
        matched_terms=[BOM['part_number']],
    )
    family = drawing(
        'Supplier Manual.pdf',
        80,
        evidence='native PDF text',
        matched_terms=['73-151-146'],
    )
    assert visible_pdf_choices(
        [generic, exact], part_drawings_only=True, bom=BOM
    )[0] == (1, exact)
    assert not part_number_match(family, BOM)


def test_exact_match_outside_saved_shortlist_is_visible_first():
    candidates = [
        drawing('Generic Switch Mounting.pdf'),
        drawing('Other Switch Mounting.pdf'),
        drawing('73-151-146-001 Instruction Manual.pdf', 20),
    ]
    profile = {
        'input_key': shortlist_input_key(candidates),
        'paths': [c['path'] for c in candidates[:2]],
    }
    choices = visible_pdf_choices(candidates, shortlist=profile, bom=BOM)
    assert len(choices) == 2 and choices[0] == (2, candidates[2])


def test_number_match_keeps_dimensional_filter_and_explicit_selection():
    generic = drawing('Generic Switch Mounting.pdf', 150)
    exact = drawing('73-151-146-001 Instruction Manual.pdf', 20)
    rejected = dict(
        exact,
        path='73-151-146-001 Project BOM.pdf',
        dimensional_pdf=False,
        drawing_rejection='Project document',
    )
    assert visible_pdf_choices(
        [generic, rejected], part_drawings_only=True, bom=BOM
    ) == [(0, generic)]
    assert visible_pdf_choices(
        [generic, exact],
        part_drawings_only=True,
        bom=BOM,
        pinned=[generic['path']],
    )[0] == (0, generic)


def test_same_filename_is_grouped_after_part_ranking_and_missing_number_keeps_order():
    candidates = [
        drawing('Generic Mounting.pdf', 150),
        drawing(r'C:\Parts\73-151-146-001 Manual.pdf', 20),
        drawing(r'D:\Parts\73-151-146-001 Manual.pdf', 20),
    ]
    choices = visible_pdf_choices(candidates, part_drawings_only=True, bom=BOM)
    assert [i for i, _ in choices] == [1, 2]
    assert [
        i
        for i, _ in visible_pdf_choices(
            candidates, part_drawings_only=True, bom=BOM, show_more=True
        )
    ] == [1, 2, 0]
    assert (
        visible_pdf_choices(candidates, part_drawings_only=True, bom={})[0][0]
        == 0
    )


def test_hmi_with_actual_number_chooses_that_manual_instead_of_generic_hmi():
    candidates = [
        drawing('Generic HMI Mounting.pdf', 150),
        drawing('73-151-146-001 Installation Manual.pdf', 20),
    ]
    assert visible_pdf_choices(
        candidates, part_drawings_only=True, bom=dict(BOM, description='HMI')
    ) == [(1, candidates[1])]


def test_both_discovery_views_put_requested_part_first_and_open_that_visible_pdf(
    workflow,
):
    root, frame = workflow
    item = frame.pdfs.project['items'][0]
    part = item['bom']['part_number']
    exact = item['candidates'][0]
    assert part in exact['path']
    generic = dict(
        exact,
        path='73-251-753-01-01 Control Switch Mounting.pdf',
        score=150,
        reason='Keyword: CONTROL SWITCH',
    )
    item['candidates'] = [generic, exact]
    item['confirmed_pdf'] = None
    item.pop('auto_pdf', None)
    frame.sync()
    root.update()
    assert [
        pi
        for i, pi in frame.pdfs.locations.values()
        if i == 0 and pi is not None
    ] == [1, 0]
    models = {}
    for kind, ni, ci, pi in frame.parts.tree_items.values():
        if kind == 'pdf':
            model = frame.parts.tree_data['nodes'][ni]['candidates'][ci]
            if model.get('inventory_index') == 0:
                models.setdefault((ni, ci), []).append(pi)
    assert models and all(indices == [1, 0] for indices in models.values())
    row = next(r for r, pos in frame.pdfs.locations.items() if pos == (0, 1))
    frame.pdfs.tree.selection_set(row)
    with patch('pdf_open_ui.os.startfile') as viewer:
        frame.pdfs._open()
    viewer.assert_called_once_with(exact['path'])
