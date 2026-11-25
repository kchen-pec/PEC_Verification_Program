"""Availability follows matching PDFs rather than grouping or dimensional approval."""

from copy import deepcopy
import tkinter as tk
import pytest

from comparison.pdf_choices import discovery_status
from comparison.bom_auto_compare import available_source
from comparison.bom_outline import bind_bom_item
from test_bom_workflow import connected_project, workflow


def test_empty_pdf_search_is_not_found_and_unverified_candidates_are_available():
    item = {
        'bom': {'part_number': 'W-123-456', 'manufacturer_info': ''},
        'candidates': [],
    }
    assert discovery_status(item) == 'No PDF found'
    item['candidates'] = [{'path': 'Generic mounting.pdf', 'score': 30}]
    assert discovery_status(item) == 'PDF available'
    item['candidates'][0]['rejected'] = True
    assert discovery_status(item) == 'Rejected'
    item['candidates'].append({'path': 'Another PDF.pdf', 'score': 20})
    assert discovery_status(item) == 'PDF available'
    assert discovery_status(item, candidate=item['candidates'][0]) == 'Rejected'


def test_missing_parts_and_their_device_groups_say_not_found(workflow):
    _, frame = workflow
    tab = frame.pdfs
    for item in tab.project['items']:
        item['candidates'] = []
    tab._populate()
    for row, (index, candidate) in tab.locations.items():
        if candidate is None:
            assert tab.tree.set(row, 'status') == 'No PDF found'
            assert (
                tab.tree.set(tab.tree.parent(row), 'status') == 'No PDF found'
            )


def test_device_part_and_pdf_labels_follow_matching_files_without_approving_checks(
    workflow,
):
    _, frame = workflow
    tab = frame.pdfs
    original = deepcopy(tab.project)
    tab._populate()
    rows = [row for row, pos in tab.locations.items() if pos == (0, None)]
    assert rows
    for row in rows:
        assert tab.tree.set(row, 'status') == 'PDF available'
        parent = tab.tree.parent(row)
        assert tab.tree.set(parent, 'status') == 'PDF available'
        for child in tab.tree.get_children(row):
            if child in tab.locations:
                assert tab.tree.set(child, 'status') == 'PDF available'
    assert tab.project == original
    for candidate in tab.project['items'][0]['candidates']:
        candidate.update(
            dimensional_pdf=False,
            part_document=False,
            drawing_rejection='Unable to read part drawing',
        )
    tab._populate()
    for row, (index, pi) in tab.locations.items():
        if index == 0 and pi is None:
            assert tab.tree.set(row, 'status') == 'PDF available'
            assert (
                tab.tree.set(tab.tree.parent(row), 'status') == 'PDF available'
            )


def test_generic_pdf_availability_does_not_approve_identity_or_measurements():
    item = {
        'bom': {
            'part_number': 'W-123-456',
            'manufacturer_info': 'ABB - CL-100R',
        },
        'candidates': [
            {
                'path': 'Generic control switch mounting.pdf',
                'reason': 'Type match',
                'dimensional_pdf': True,
                'part_document': True,
                'dimension_pages': [1],
            }
        ],
    }
    original = deepcopy(item)
    assert discovery_status(item) == 'PDF available'
    assert item == original
    item['candidates'][0]['path'] = 'ABB CL-100R datasheet.pdf'
    item['candidates'][0]['dimensional_pdf'] = False
    assert discovery_status(item) == 'PDF available'
    assert not item.get('confirmed_pdf') and not item.get(
        'measurement_comparison'
    )


def test_partial_equipment_and_device_groups_say_pdf_available(workflow):
    _, frame = workflow
    tab = frame.pdfs
    missing = deepcopy(tab.project['items'][0])
    missing['id'] = 'missing-pdf'
    missing['bom'].update(item='999', part_number='W-999-999')
    missing['candidates'] = []
    tab.project['items'].append(missing)
    tag = next(
        node['tag']
        for node in tab.project['outline_organization']['tree']['nodes']
        if node['kind'] == 'nameplate'
    )
    for index in (0, 1):
        bind_bom_item(tab.project, tag, index, 'Test equipment association')
    original = deepcopy(tab.project)
    tab._populate()
    assert tab.tree.set(f'outline:{tag}', 'status') == 'PDF available'
    mixed = [
        row
        for row, context in tab.group_locations.items()
        if context.get('kind') == 'device' and set(context['indexes']) == {0, 1}
    ]
    assert mixed
    assert all(tab.tree.set(row, 'status') == 'PDF available' for row in mixed)
    assert tab.project == original


@pytest.mark.parametrize(
    'part_number',
    [
        '73-254-081-001',
        '73-254-084-001',
        '73-254-080-001',
    ],
)
def test_correct_switch_reference_is_available_despite_source_model_warning(
    part_number,
):
    pdf = {
        'path': part_number + ' Rev 01 Control Switch.pdf',
        'part_document': True,
        'score': 110,
        'reason': 'Exact part number',
    }
    item = {
        'bom': {'part_number': part_number, 'description': 'CONTROL SWITCH'},
        'candidates': [pdf],
        'source_conflicts': ['Drawing uses an abbreviated model.'],
        'required': True,
        'confirmed_pdf': None,
    }
    original = deepcopy(item)
    assert discovery_status(item) == 'PDF available'
    assert discovery_status(item, candidate=pdf) == 'PDF available'
    assert available_source(item) == (None, 'SOURCE CONFLICT')
    assert item == original


def test_source_warning_does_not_override_available_labels_in_switch_tree(
    workflow,
):
    _, frame = workflow
    tab = frame.pdfs
    item = tab.project['items'][0]
    warning = 'Drawing model and BOM order code differ; check source fields.'
    item['source_conflicts'] = [warning]
    original = deepcopy(tab.project)
    tab._populate()
    parts = [
        row for row, position in tab.locations.items() if position == (0, None)
    ]
    assert parts
    for part in parts:
        assert tab.tree.set(part, 'status') == 'PDF available'
        assert tab.tree.set(part, 'comparison') == 'Needs review'
        assert tab.tree.set(tab.tree.parent(part), 'status') == 'PDF available'
        assert (
            tab.tree.set(tab.tree.parent(part), 'comparison') == 'Needs review'
        )
        for child in tab.tree.get_children(part):
            if child in tab.locations:
                assert tab.tree.set(child, 'status') == 'PDF available'
                assert tab.tree.set(child, 'comparison') == 'Needs review'
        tab.tree.selection_set(part)
        tab._selected(None)
        assert warning in tab.details.get('1.0', 'end')
    assert tab.project == original


def test_outline_label_without_part_number_is_not_a_missing_pdf():
    from comparison.all_parts import OUTLINE_LABEL, availability

    label = {
        'origin': 'Outline nameplate',
        'bom': {'part_number': '', 'manufacturer_info': ''},
        'candidates': [],
    }
    assert availability(label) == OUTLINE_LABEL
    assert availability(label, [{'path': 'Linked.pdf'}]) == 'PDF available'
    part = dict(label, origin='BOM', bom={'part_number': 'W-1', 'manufacturer_info': ''})
    assert availability(part) == 'No PDF found'
    assert availability(dict(label, origin='Outline component callout')) == OUTLINE_LABEL
    named = dict(label, bom={'part_number': '', 'manufacturer_info': 'ACME 123'})
    assert availability(named) == 'No PDF found'
