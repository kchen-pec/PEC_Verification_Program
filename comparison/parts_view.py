"""Parts-tree presentation keeps canonical BOM rows and all source references."""

import re
from pathlib import Path

from comparison.pdf_choices import discovery_review, discovery_status
from comparison.outline_locations import part_tags
from input.bom_sources import row_source

ISSUE_FILTERS = (
    'All',
    'Missing PDFs',
    'Unlinked items',
    'Needs review',
    'Failed measurements',
)
LABEL_ONLY_STATUS = 'Label only; no part PDF required'
LABEL_ONLY_NOTE = 'Reference label only. Check the nameplate mounting holes in Verification > Nameplate Rule.'


def unique_part_rows(references):
    rows = {}
    for reference in references:
        index = reference['index']
        key = (
            ('bom', index)
            if index is not None
            else (
                'material',
                reference.get('node_tag'),
                reference['result_index'],
            )
        )
        if key not in rows:
            rows[key] = dict(reference, evidence_references=[])
        if reference not in rows[key]['evidence_references']:
            rows[key]['evidence_references'].append(reference)
    return list(rows.values())


def reference_item(project, reference):
    """Read a part with its material/BOM warnings without changing source rows."""
    node = next(
        (
            node
            for node in project.get('outline_organization', {})
            .get('tree', {})
            .get('nodes', [])
            if node['tag'] == reference.get('node_tag')
        ),
        {},
    )
    candidate = next(
        (
            candidate
            for candidate in node.get('candidates', [])
            if candidate['result_index'] == reference.get('result_index')
        ),
        {},
    )
    item = (
        project['items'][reference['index']]
        if reference['index'] is not None
        else {
            'bom': dict(reference['material'], part_number=''),
            'candidates': candidate.get('pdf_candidates', []),
        }
    )
    if (
        candidate.get('bom_status') in {'DIFFERENCE', 'REVIEW', 'NOT FOUND'}
        or reference['index'] is None
    ):
        return dict(
            item,
            source_conflicts=[
                *item.get('source_conflicts', []),
                'Material/BOM relationship needs review',
            ],
        )
    return item


def description_tokens(value):
    return {
        word if word != 'CAMERAS' else 'CAMERA'
        for word in re.findall(r'[A-Z0-9]+', str(value).upper())
    }


def matches_device_tag(description, row):
    location = ' '.join(
        row.get(key, '') or '' for key in ('location', 'remarks', 'device')
    )
    tags = set(part_tags(description)) & set(part_tags(location))
    return any(
        re.search(r'[A-Z]', tag) and re.search(r'\d', tag) for tag in tags
    )


def bom_match_indexes(project, description):
    selected = description_tokens(description)
    if not selected:
        return []
    matches, exact, tagged = [], [], []
    for index, item in enumerate(project['items']):
        row = item['bom']
        text = row.get('description', '')
        remarks = row.get('remarks', '') + ' ' + row.get('location', '')
        material_texts = [
            result['material']['description']
            + ' '
            + result['material']['device']
            for result in (project.get('material_report') or {}).get(
                'results', []
            )
            if result.get('bom') == row
        ]
        if any(
            selected <= description_tokens(value)
            for value in [text + ' ' + remarks, *material_texts]
        ):
            matches.append(index)
            if selected == description_tokens(text):
                exact.append(index)
        if matches_device_tag(description, row):
            tagged.append(index)
    return exact or matches or tagged


def unlinked_status(project, description):
    matches = bom_match_indexes(project, description)
    if not matches:
        return (
            'Not found',
            'Choose BOM match to search all BOM items, or add the missing BOM.',
        )
    if len(matches) > 1:
        return (
            'Multiple possible matches',
            'Choose BOM match and compare manufacturer, model, remarks and source.',
        )
    return (
        'BOM match available',
        'Choose BOM match to review and link the matching item.',
    )


def bom_source_text(project, row):
    if row.get('bom_source'):
        return row_source(row)
    return f"{Path(project['bom']['path']).name} {row_source(row)}"


def item_issues(item, *, linked):
    issues = set()
    if discovery_status(item) != 'PDF available':
        issues.add('Missing PDFs')
    if not linked:
        issues.add('Unlinked items')
    result = item.get('measurement_comparison') or {}
    if result.get('status') == 'FAIL':
        issues.add('Failed measurements')
    if (
        issues
        or discovery_review(item)
        or item.get('validation_error')
        or not item.get('confirmed_pdf')
        or result.get('status') not in {'PASS', 'VALUES MATCH'}
        or result.get('quality_status') == 'REVIEW'
    ):
        issues.add('Needs review')
    return issues
