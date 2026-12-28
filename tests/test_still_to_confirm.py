from desktop_app import still_to_confirm

DETAIL = {
    'requirements_satisfied': True,
    'review_reasons': ['matching part measurements require review'],
}


def result(**comparison):
    return {
        'part': {'part_number': 'X-1'},
        'report_row': {},
        'comparison': comparison,
    }


def test_boxed_area_is_one_line():
    line = still_to_confirm(result(mounting_area={'page': 1}), DETAIL)
    assert line == (
        'Sizes match. Still to confirm: right model and placement; '
        'only the boxed area on page 1 was read.'
    )


def test_never_says_sizes_match_without_a_match():
    for detail, overview in (
        ({'requirements_satisfied': False}, False),
        ({**DETAIL, 'pending_review': {'measurements': [1]}}, False),
        ({**DETAIL, 'panel_quality': {'unresolved': [1]}}, False),
        (DETAIL, True),
        ({**DETAIL, 'review_reasons': ['panel sizes without a CUTOUT label']}, False),
    ):
        assert 'Sizes match' not in still_to_confirm(result(), detail, overview)


def test_unread_pages_and_unsettled_readings_are_named():
    detail = {
        'review_reasons': [
            'PDF part page coverage and applicability require review'
        ],
        'part_quality': {'unresolved': [1, 2]},
    }
    line = still_to_confirm(
        result(page_coverage={'omitted_pages': [2, 3]}), detail
    )
    assert 'PDF pages 2, 3 were not read' in line
    assert '2 other PDF readings are unsettled' in line


def test_no_count_of_zero_and_never_silent():
    detail = {
        'review_reasons': [
            'PDF part page coverage and applicability require review'
        ]
    }
    bare = {'part': {}, 'comparison': {}}
    assert still_to_confirm(bare, detail) == (
        'Still to confirm: this PDF covers the whole part.'
    )
