"""Outline-only discovery preserves NP evidence and bounds scanned model work."""

from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest

from comparison.all_parts import (
    collect_parts,
    find_all_parts,
    reference_choices,
    scope_outline_parts,
)
from comparison.bom_outline import attach_outline_tree, outline_pdf_targets
from comparison.bom_pdf_inventory import build_bom_inventory
from comparison.material_bom import compare_rows
from comparison.part_discovery import build_part_tree
from input.bom_lookup import read_bom_rows
from input.pdf_dimensions import file_digest
from input.pdf_model_ocr import model_field_text
from input.pdf_search import search_scanned_text
from project_samples import write_bom
from test_bom_pdf_inventory import make_pdf
from test_complete_pdf_search import scan_pages
from test_bom_outline import pompano


@pytest.fixture
def outline_project(tmp_path):
    bom, outline, material = (
        tmp_path / name for name in ('bom.pdf', 'outline.pdf', 'material.pdf')
    )
    rows = [
        dict(
            item='1',
            quantity='1',
            description='CONTROL SWITCH OPEN CLOSE',
            part_number='73-151-146-001',
            location='01D2',
            manufacturer_info='ELECTROSWITCH - 74202AGP',
        ),
        dict(
            item='2',
            quantity='1',
            description='TERMINAL STRIP',
            part_number='TERM-200',
            location='TB1',
            manufacturer_info='ABB - TB200',
        ),
        dict(
            item='3',
            quantity='1',
            description='PILOT LIGHT RED',
            part_number='LAMP-300',
            location='L1',
            manufacturer_info='ABB - CL300R',
        ),
    ]
    write_bom(bom, rows)
    make_pdf(
        outline,
        [
            'NP8 01D2 OPEN CLOSE\nNP7 CIRCUIT BREAKER\nNP99 OPERATIONS COUNTER\nL1'
        ],
    )
    make_pdf(material, ['Issued material list'])
    rows = read_bom_rows(bom)
    materials = [
        dict(
            device=row['location'],
            description=row['description'],
            manufacturer_info=row['manufacturer_info'],
            confidence=1,
            source=dict(page=1, row=index),
        )
        for index, row in enumerate(rows)
    ]
    materials[1]['equipment_section'] = dict(
        text='CIRCUIT BREAKER', source=dict(page=1)
    )
    report = dict(
        actual_bom=dict(path=str(bom), sha256=file_digest(bom), rows=rows),
        material_list=dict(
            path=str(material), sha256=file_digest(material), pages=[1]
        ),
        results=compare_rows(materials, rows),
    )
    report['counts'] = {
        status: sum(r['status'] == status for r in report['results'])
        for status in ('MATCH', 'DIFFERENCE', 'NOT FOUND', 'REVIEW')
    }
    plate_data = dict(
        path=str(outline),
        sha256=file_digest(outline),
        page=1,
        plates=[
            dict(tag=tag, text=text, source=dict(page=1))
            for tag, text in (
                ('NP8', '01D2 OPEN CLOSE CONTROL SWITCH'),
                ('NP7', 'CIRCUIT BREAKER'),
                ('NP99', 'OPERATIONS COUNTER'),
                ('NP100', 'WARNING HIGH VOLTAGE'),
            )
        ],
        callouts=[dict(tag='L1', text='L1', source=dict(page=1), confidence=1)],
    )
    tree = build_part_tree(plate_data, report)
    library = tmp_path / 'Master File'
    library.mkdir()
    for row in rows:
        make_pdf(
            library / (row['part_number'] + '.pdf'),
            [row['part_number'] + '\n' + row['manufacturer_info']],
        )
    project = build_bom_inventory(
        bom,
        [library],
        material_report=report,
        pdf_discovery_only=True,
        defer_pdf_search=True,
    )
    project = attach_outline_tree(project, tree)
    return project, library, report


def test_np_components_and_printed_callouts_exclude_equipment_internals(
    outline_project,
):
    project, _, report = outline_project
    original = deepcopy(project)
    targets = outline_pdf_targets(project)
    assert targets[0][0] == 'NP8'
    assert not any(
        c.get('bom', {}).get('part_number') == 'TERM-200' for _, c in targets
    )
    result = collect_parts(project['bom']['path'], material_report=report)
    scope_outline_parts(result, project)
    assert result['search_scope']['kind'] == 'outline'
    assert not any(
        r['bom']['part_number'] == 'TERM-200' for r in result['records']
    )
    assert {r['bom']['part_number'] for r in result['records']} >= {
        '73-151-146-001',
        'LAMP-300',
    }
    assert result['records'][0]['outline_tags'] == ['NP8']
    assert any(
        r['bom']['location'] == 'NP99' and r['bom_comparison'] == 'NOT FOUND'
        for r in result['records']
    )
    assert not any(r['bom']['location'] == 'NP100' for r in result['records'])
    assert project == original


def test_report_searches_only_outline_parts_and_keeps_all_bom_rows(
    outline_project, tmp_path, monkeypatch
):
    from comparison import all_parts

    project, library, report = outline_project
    original = deepcopy(project)
    match = Mock(wraps=all_parts.candidate_matches)
    monkeypatch.setattr(all_parts, 'candidate_matches', match)
    result = find_all_parts(
        project['bom']['path'],
        [library],
        project=project,
        material_report=report,
        cache_path=tmp_path / 'text.sqlite',
        directory=tmp_path / 'index',
    )
    assert match.call_args_list[0].args[0]['part_number'] == '73-151-146-001'
    assert not any(
        c.args[0]['part_number'] == 'TERM-200' for c in match.call_args_list
    )
    assert reference_choices(result['records'][0])
    assert any(r['bom']['location'] == 'NP99' for r in result['records'])
    assert project == original


def test_already_found_outline_pdfs_are_reused_without_changing_review_state(
    outline_project, tmp_path, monkeypatch
):
    from comparison import all_parts

    project, library, report = outline_project
    first = find_all_parts(
        project['bom']['path'],
        [library],
        project=project,
        material_report=report,
        cache_path=tmp_path / 'text.sqlite',
        directory=tmp_path / 'index',
    )
    for item in project['items']:
        record = next(
            (
                r
                for r in first['records']
                if r['origin'] == 'BOM' and r['bom'] == item['bom']
            ),
            None,
        )
        if record:
            item['candidates'] = deepcopy(record['candidates'])
    text = Mock(wraps=all_parts.search_pdf_text)
    monkeypatch.setattr(all_parts, 'search_pdf_text', text)
    repeated = find_all_parts(
        project['bom']['path'],
        [library],
        project=project,
        material_report=report,
        cache_path=tmp_path / 'text.sqlite',
        directory=tmp_path / 'new-index',
    )
    found = {'73-151-146-001', 'LAMP-300'}
    assert not any(
        r['bom']['part_number'] in found
        for call in text.call_args_list
        for r in call.args[0]
    )
    assert reference_choices(repeated['records'][0])
    assert not any(
        c.get('manual') for r in repeated['records'] for c in r['candidates']
    )


def test_inventory_search_preserves_unsearched_pdf_choices(
    outline_project, tmp_path, monkeypatch
):
    from comparison import bom_pdf_inventory

    project, library, report = outline_project
    terminal = next(
        i for i in project['items'] if i['bom']['part_number'] == 'TERM-200'
    )
    terminal['candidates'] = [
        dict(
            path=str(library / 'TERM-200.pdf'),
            score=110,
            reason='Previous match',
        )
    ]
    match = Mock(wraps=bom_pdf_inventory.candidate_matches)
    monkeypatch.setattr(bom_pdf_inventory, 'candidate_matches', match)
    result = build_bom_inventory(
        project['bom']['path'],
        [library],
        previous=project,
        material_report=report,
        pdf_discovery_only=True,
        cache_path=tmp_path / 'text.sqlite',
        folder_index_directory=tmp_path / 'index',
    )
    assert len(result['items']) == len(project['items'])
    assert not any(
        c.args[0]['part_number'] == 'TERM-200' for c in match.call_args_list
    )
    kept = next(
        i for i in result['items'] if i['bom']['part_number'] == 'TERM-200'
    )
    assert kept['candidates'] == terminal['candidates']


def test_changed_outline_cannot_silently_reuse_its_search_scope(
    outline_project,
):
    project, _, _ = outline_project
    with Path(project['outline_organization']['tree']['outline']['path']).open(
        'ab'
    ) as stream:
        stream.write(b'changed')
    with pytest.raises(ValueError, match='Outline PDF changed'):
        outline_pdf_targets(project)


def test_pompano_keeps_np7_and_np8_without_searching_the_entire_bom(pompano):
    from comparison.pdf_choices import is_excluded_part

    project, tree, _, _ = pompano
    project = attach_outline_tree(project, tree)
    targets = outline_pdf_targets(project)
    parts = {(c.get('bom') or {}).get('part_number') for _, c in targets} - {
        None
    }
    assert len(project['items']) == 63
    assert len(parts) == 11
    assert any(
        tag == 'NP7'
        and (c.get('bom') or {}).get('part_number') == '73-253-913-001'
        for tag, c in targets
    )
    assert any(
        tag == 'NP8'
        and (c.get('bom') or {}).get('part_number') == '73-151-146-001'
        for tag, c in targets
    )
    assert all(not is_excluded_part(c.get('bom')) for _, c in targets)


def test_outline_export_names_np_parts_and_states_its_scope(
    outline_project, tmp_path
):
    import pymupdf
    from comparison.all_parts import export_parts_bundle

    project, library, report = outline_project
    result = find_all_parts(
        project['bom']['path'],
        [library],
        project=project,
        material_report=report,
        cache_path=tmp_path / 'text.sqlite',
        directory=tmp_path / 'index',
    )
    target = tmp_path / 'outline-parts.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        text = '\n'.join(page.get_text() for page in document)
    assert 'Outline components' in text and 'NP8' in text
    assert 'NP99' in text
    assert 'All collected BOM items' not in text


def test_ocr_checks_two_candidates_instead_of_every_pdf(tmp_path, monkeypatch):
    paths = [tmp_path / f'W-100 rev{i}.pdf' for i in range(5)]
    for path in paths:
        scan_pages(path, ['unreadable'])
    item = dict(
        bom=dict(part_number='W-100', manufacturer_info='ABB - CL100R'),
        candidates=[dict(path=str(p), score=110) for p in paths],
    )
    read = Mock(return_value=[])
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', read)
    report = {}
    assert not search_scanned_text(
        [item], paths, tmp_path / 'text.sqlite', report=report
    )
    assert read.call_count == 2
    assert all(
        call.kwargs['full_document'] is False for call in read.call_args_list
    )
    assert report['ocr_pdfs_read'] == 2


def test_long_scan_reads_only_two_pages_and_progress_shows_that_limit(
    tmp_path, monkeypatch
):
    path = tmp_path / 'W-100.pdf'
    scan_pages(path, ['W-100 ABB CL100R'] * 20)
    read = Mock(
        return_value=[dict(text='DRAWING W-100 ABB CL100R', confidence=0.99)]
    )
    monkeypatch.setattr('ocr.engine.create_ocr', lambda: object())
    monkeypatch.setattr('ocr.engine.run_ocr', read)
    messages = []
    fields = model_field_text(
        path,
        [''] * 20,
        file_digest(path),
        tmp_path / 'ocr',
        [],
        progress=messages.append,
    )
    assert fields and max(f['page'] for f in fields) == 2
    assert read.call_count <= 8
    assert all(
        '/2' in m
        for m in messages
        if m.startswith('Reading scanned model field:')
    )
