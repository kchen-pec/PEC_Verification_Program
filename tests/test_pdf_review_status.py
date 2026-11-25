"""PDF availability survives identity conflicts and failed verification."""

from copy import deepcopy
import tkinter as tk

import pytest

from comparison.pdf_choices import discovery_review, discovery_status
from comparison.parts_view import item_issues
from test_bom_workflow import connected_project, workflow


@pytest.mark.parametrize(
    'pdf,extra,expected',
    [
        ({'path': 'W-123-456.pdf'}, {}, ''),
        ({'path': 'W-123-4560.pdf'}, {}, 'Needs review'),
        ({'path': 'W-123-456-A.pdf'}, {}, 'Needs review'),
        ({'path': 'W-123-457.pdf'}, {}, 'Needs review'),
        ({'path': 'MAKER ABC123 datasheet.pdf'}, {}, ''),
        ({'path': 'MAKER ABC1234 datasheet.pdf'}, {}, 'Needs review'),
        ({'path': 'Generic mounting.pdf'}, {}, 'Needs review'),
        (
            {
                'path': 'W-123-456.pdf',
                'drawing_rejection': 'No readable mounting or cutout dimensions found',
            },
            {},
            '',
        ),
        (
            {
                'path': 'W-123-456.pdf',
                'drawing_rejection': 'Unable to read part drawing',
            },
            {},
            'Needs review',
        ),
        (
            {'path': 'W-123-456.pdf'},
            {'source_conflicts': ['Different manufacturer model']},
            'Needs review',
        ),
        (
            {'path': 'W-123-456.pdf'},
            {'validation_error': 'PDF changed'},
            'Needs review',
        ),
        (
            {'path': 'W-123-456.pdf'},
            {'measurement_comparison': {'status': 'FAIL'}},
            'Needs review',
        ),
        (
            {'path': 'W-123-456.pdf'},
            {
                'measurement_comparison': {
                    'status': 'PASS',
                    'quality_status': 'REVIEW',
                }
            },
            'Needs review',
        ),
        (
            {'path': 'W-123-456.pdf'},
            {'measurement_comparison': {'status': 'PASS'}},
            '',
        ),
        (
            {
                'path': 'Supplier.pdf',
                'evidence': 'native PDF text',
                'matched_terms': ['ABC123'],
            },
            {},
            '',
        ),
        (
            {
                'path': 'Supplier.pdf',
                'evidence': 'OCR model field',
                'matched_terms': ['ABC123'],
            },
            {},
            'Needs review',
        ),
    ],
)
def test_review_is_separate_from_availability_and_optional_printed_number(
    pdf, extra, expected
):
    item = dict(
        bom={'part_number': 'W-123-456', 'manufacturer_info': 'MAKER - ABC123'},
        candidates=[pdf],
        **extra,
    )
    original = deepcopy(item)
    assert discovery_status(item) == 'PDF available'
    assert discovery_review(item) == expected
    assert discovery_review(item, candidate=pdf) == expected
    assert item == original


def test_source_conflict_still_needs_review_without_a_pdf_or_after_confirmation():
    item = dict(
        bom={'part_number': 'W-123-456'},
        candidates=[],
        required=True,
        source_conflicts=['Different part number'],
        measurement_comparison={'status': 'PASS'},
        confirmed_pdf={'path': 'W-123-456.pdf'},
    )
    assert discovery_status(item) == 'No PDF found'
    assert discovery_review(item) == 'Needs review'
    assert 'Needs review' in item_issues(item, linked=True)


def test_a_valid_selection_is_separate_from_an_incorrect_alternative():
    correct = {'path': 'W-123-456.pdf'}
    wrong = {'path': 'W-123-457.pdf'}
    item = dict(
        bom={'part_number': 'W-123-456'},
        candidates=[correct, wrong],
        confirmed_pdf={'path': correct['path']},
    )
    assert discovery_review(item) == ''
    assert discovery_review(item, candidate=wrong) == 'Needs review'
    item['confirmed_pdf']['path'] = 'Missing from candidates.pdf'
    assert discovery_review(item) == 'Needs review'


@pytest.mark.parametrize('problem', ['part_number', 'material', 'measurement'])
def test_review_is_visible_on_parts_and_groups_and_updates_without_losing_availability(
    workflow,
    problem,
):
    _, frame = workflow
    tab = frame.pdfs
    item = tab.project['items'][0]
    assert 'comparison' in tab.tree['displaycolumns']
    assert tab.tree.heading('comparison', 'text') == 'Review'
    if problem == 'part_number':
        item['source_conflicts'] = ['Part numbers do not match']
    elif problem == 'material':
        item['confirmed_pdf'] = {'path': item['candidates'][0]['path']}
        item['measurement_comparison'] = {'status': 'PASS'}
        for node in tab.project['outline_organization']['tree']['nodes']:
            for candidate in node['candidates']:
                candidate['bom_status'] = 'DIFFERENCE'
    else:
        item['measurement_comparison'] = {'status': 'FAIL'}
    original = deepcopy(tab.project)
    tab._refresh_live_checks({0})
    rows = [
        row for row, position in tab.locations.items() if position == (0, None)
    ]
    assert rows
    for row in rows:
        assert tab.tree.set(row, 'status') == 'PDF available'
        assert tab.tree.set(row, 'comparison') == 'Needs review'
        parent = tab.tree.parent(row)
        assert tab.tree.set(parent, 'status') == 'PDF available'
        assert tab.tree.set(parent, 'comparison') == 'Needs review'
    assert tab.project == original
    assert 'Needs review' in tab._item_issue_flags[item['id']]
    tab.issue_filter.set('Needs review')
    assert any(position == (0, None) for position in tab.locations.values())
