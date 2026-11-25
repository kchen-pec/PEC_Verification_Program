"""Identity belongs to the requested part, not a filename or assembly mention."""

from copy import deepcopy
from unittest.mock import patch
import queue
import threading

import pymupdf
import pytest

from all_parts_ui import AllPartsWindow
from comparison.all_parts import collect_parts, export_parts_bundle, find_all_parts, reference_choices
from comparison.pdf_choices import discovery_review, recommended_pdf, visible_pdf_choices
from input.pdf_search import inspect_part_drawings
from input.pdf_dimensions import file_digest
from test_bom_pdf_inventory import make_bom, make_pdf

ROW = dict(part_number='W-100', manufacturer_info='ABB - CL-100R')


@pytest.mark.parametrize(
    'name,pages,expected',
    [
        (
            'ABB CL-100R datasheet.pdf',
            ['ABB CL-100G\nPANEL CUTOUT 22 mm'],
            False,
        ),
        ('ABB CL-100R datasheet.pdf', [''], False),
        ('W-100.pdf', ['ABB\nUnrelated model'], False),
        ('numbers.pdf', ['ABB CL-100R\nTechnical datasheet'], True),
        ('numbers.pdf', ['ABB CL-100R2\nPANEL CUTOUT 22 mm'], False),
        ('numbers.pdf', ['ABB CL-100R\nPANEL CUTOUT 22 mm'], True),
        (
            'numbers.pdf',
            ['Cover', 'ENGINEERING BILL OF MATERIAL\nABB CL-100R'],
            False,
        ),
        ('numbers.pdf', ['STOCK INVENTORY\nABB CL-100R'], False),
        ('numbers.pdf', ['STOCK LIST\nABB CL-100R'], False),
        ('numbers.pdf', ['PURCHASE ORDER\nABB CL-100R'], False),
        ('numbers.pdf', ['PANEL LAYOUT\nABB CL-100R\nCUTOUT 22 mm'], False),
        (
            'Unrelated Assembly.pdf',
            ['ASSEMBLY NO: ASM-200\nPARTS LIST\nPART NO: CL-100R'],
            False,
        ),
        (
            'unknown.pdf',
            ['ASSEMBLY DRAWING\nDRAWING NO: ASM-200\nPARTS LIST\nABB CL-100R'],
            False,
        ),
        (
            'Part Assembly.pdf',
            ['ASSEMBLY NO: W-100\nPARTS LIST\nOther components'],
            True,
        ),
        (
            'Part Assembly.pdf',
            ['MODEL: CL-100R\nPARTS LIST\nOther components'],
            True,
        ),
        (
            'Part Assembly.pdf',
            ['PARTS LIST\nOther components\nDRAWING NO: W-100'],
            True,
        ),
        (
            'ABB guide.pdf',
            [
                'CONTENTS\nBILL OF MATERIALS\nASSEMBLY',
                'MODEL CL-100R\nInstructions',
            ],
            True,
        ),
    ],
)
def test_content_and_purpose_both_qualify_each_automatic_reference(
    tmp_path, name, pages, expected
):
    path = tmp_path / name
    make_pdf(path, pages)
    candidate = dict(
        path=str(path),
        score=100,
        evidence='native PDF text',
        matched_terms=['CL-100R'],
    )
    item = dict(bom=deepcopy(ROW), candidates=[candidate])
    assert not inspect_part_drawings([item], tmp_path / 'text.sqlite')
    assert candidate['identity_in_content'] is expected
    assert (
        bool(
            visible_pdf_choices(
                item['candidates'], part_drawings_only=True, bom=ROW
            )
        )
        is expected
    )
    assert bool(reference_choices(item)) is expected
    if expected:
        assert candidate['identity_pages']
        assert candidate['content_identifiers']
    else:
        assert candidate['identity_rejection']
        assert not recommended_pdf(candidate)
        assert discovery_review(item, candidate=candidate) == 'Needs review'
    assert candidate in item['candidates']


def test_one_document_is_read_once_but_identity_is_checked_for_each_bom_row(
    tmp_path,
):
    path = tmp_path / 'shared datasheet.pdf'
    make_pdf(path, ['ABB CL-100R'])
    rows = [
        dict(
            bom=dict(ROW, manufacturer_info=f'ABB - {model}'),
            candidates=[dict(path=str(path), score=100)],
        )
        for model in ['CL-100R', 'CL-100G']
    ]
    from input.pdf_search import _read_pages

    with patch('input.pdf_search._read_pages', wraps=_read_pages) as read:
        inspect_part_drawings(rows, tmp_path / 'text.sqlite')
    assert read.call_count == 1
    assert [r['candidates'][0]['identity_in_content'] for r in rows] == [
        True,
        False,
    ]


def test_explicitly_selected_unconfirmed_pdf_stays_visible_for_manual_review(
    tmp_path,
):
    path = tmp_path / 'my drawing.pdf'
    make_pdf(path, ['ABB CL-100G\nPANEL CUTOUT 22 mm'])
    candidate = dict(path=str(path), score=100)
    item = dict(bom=ROW, candidates=[candidate])
    inspect_part_drawings([item], tmp_path / 'text.sqlite')
    assert not reference_choices(item)
    assert visible_pdf_choices(
        item['candidates'], pinned=[str(path)], part_drawings_only=True, bom=ROW
    ) == [(0, candidate)]
    assert discovery_review(item, candidate=candidate) == 'Needs review'


def test_repeat_search_saves_content_identity_and_changed_pdf_requires_new_evidence(
    tmp_path,
):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    library.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    good = library / 'ABB CL-100R.pdf'
    make_pdf(good, ['ABB CL-100R'])
    options = dict(
        cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index'
    )
    first = find_all_parts(bom, [library], **options)
    second = find_all_parts(bom, [library], **options)
    assert first['records'] == second['records']
    assert second['records'][0]['candidates'][0]['identity_in_content'] is True
    make_pdf(good, ['ABB CL-100G'])
    changed = find_all_parts(bom, [library], **options)
    assert not changed['records'][0]['candidates']


def test_report_links_to_the_page_with_native_identity_without_changing_measurement_pages(
    tmp_path,
):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'part.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    make_pdf(
        reference,
        ['Cover', 'ABB CL-100R\nTechnical datasheet', 'PANEL CUTOUT 12 mm'],
    )
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = [dict(path=str(reference), score=100)]
    inspect_part_drawings(result['records'], tmp_path / 'text.sqlite')
    candidate = result['records'][0]['candidates'][0]
    assert candidate['identity_pages'] == [2]
    assert not candidate.get('pages_hint') and candidate['dimension_pages'] == [
        3
    ]
    target = tmp_path / 'report.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        uris = [
            document.xref_get_key(xref, 'A/URI')[1]
            for page in document
            for xref, kind, *_ in page.annot_xrefs()
            if kind == pymupdf.PDF_ANNOT_LINK
        ]
        assert reference.as_uri() + '#page=2' in uris


def test_imported_older_report_cannot_restore_a_filename_only_match(
    tmp_path, monkeypatch
):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'ABB CL-100R.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    make_pdf(
        reference, ['ABB CL-100G\nTechnical datasheet\nPANEL CUTOUT 12 mm']
    )
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = [
        dict(
            path=str(reference),
            content_sha256=file_digest(reference),
            part_document=True,
        )
    ]
    target = tmp_path / 'older-report.pdf'
    export_parts_bundle(result, target)
    monkeypatch.setattr(
        'all_parts_ui.default_index_directory', lambda: tmp_path / 'index'
    )
    events = queue.Queue()
    AllPartsWindow._worker(
        'import', dict(path=str(target)), events, threading.Event()
    )
    message = list(events.queue)[-1]
    assert message[:2] == ('done', 'import'), list(events.queue)
    imported = message[2]
    assert len(imported['records']) == 1
    assert not reference_choices(imported['records'][0])
    assert (
        imported['records'][0]['candidates'][0]['identity_in_content'] is False
    )


def test_project_title_at_end_of_large_drawing_page_is_excluded():
    from input.pdf_search import _project_document
    from pathlib import Path

    body = 'ABB CL-100R\nOther component descriptions and specifications\n' * 75
    assert _project_document(
        Path('995D2758-01B.pdf'),
        [body + 'LIST OF MATERIALS\nELEMENTARY DIAGRAM'],
    )
    assert not _project_document(
        Path('catalogue.pdf'), ['ABB Engineering Catalogue\n' + body]
    )


@pytest.mark.parametrize('name',['LCC-LA Salle.pdf','Combined Comments (02-22-2023).pdf','MCS-1303 Rev 002 Redmarked.pdf'])
def test_project_comment_packages_do_not_become_part_references(name):
    from input.pdf_search import _project_document
    from pathlib import Path

    assert _project_document(Path(name), ['ABB CL-100R\nPANEL CUTOUT 22 mm'])
