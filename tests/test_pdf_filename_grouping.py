"""Only byte-identical copies share a row without changing source inventory."""

from copy import deepcopy

import pytest

from comparison.pdf_choices import visible_pdf_choices


def candidate(path, score=100, **extra):
    return dict(
        path=path,
        score=score,
        reason='Model match',
        content_path=path,
        content_sha256=('b' if 'Rev B' in path else 'a') * 64,
        **extra
    )


@pytest.mark.parametrize('show_more', [False, True])
def test_filename_grouping_handles_windows_paths_and_keeps_revisions(show_more):
    candidates = [
        candidate(r'C:\Parts\switch.pdf'),
        candidate('//NAS/Library/SWITCH.PDF'),
        candidate(r'D:\Parts\switch Rev B.pdf'),
    ]
    before = deepcopy(candidates)
    choices = visible_pdf_choices(candidates, show_more=show_more)
    assert len(choices) == 2
    assert {i for i, _ in choices} == {0, 2}
    assert candidates == before


def test_pinned_path_wins_and_index_opens_that_original_source():
    candidates = [
        candidate(r'C:\Parts\switch.pdf', 110),
        candidate(r'D:\Library\switch.pdf', 20),
    ]
    choices = visible_pdf_choices(
        candidates, show_more=True, pinned=[candidates[1]['path']]
    )
    assert choices == [(1, candidates[1])]


def test_manual_addition_wins_over_automatic_same_name():
    candidates = [
        candidate(r'C:\Parts\switch.pdf', 110),
        candidate(r'D:\Library\switch.pdf', 0, manual=True),
    ]
    assert visible_pdf_choices(candidates, show_more=True) == [
        (1, candidates[1])
    ]
    assert visible_pdf_choices(candidates, pinned=[candidates[0]['path']]) == [
        (0, candidates[0])
    ]
