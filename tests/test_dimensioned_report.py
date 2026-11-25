"""Reports prefer dimensions and retain matched PDFs for manual review."""

from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import Mock

import pymupdf
import pytest

from comparison.all_parts import (
    collect_parts,
    database_pdf,
    export_parts_bundle,
    find_all_parts,
    report_reference,
    review_status,
)
from comparison.report_verification import report_jobs
from input.pdf_dimensions import file_digest
from test_bom_pdf_inventory import make_bom, make_pdf
from test_all_parts_collection import pdf_link_uris


@pytest.mark.parametrize('review', ['manual', 'approved'])
def test_report_skips_preferred_manual_without_dimensions_and_downloads(
    tmp_path, monkeypatch, review
):
    database = tmp_path / 'database'
    database.mkdir()
    candidates = []
    for name, dimensional in [
        ('manual.pdf', False),
        ('W-100 mounting.pdf', True),
        ('W-100 other.pdf', True),
    ]:
        path = database / name
        make_pdf(
            path, ['PANEL CUTOUT 12 mm' if dimensional else 'Instructions only']
        )
        candidates.append(
            dict(
                path=str(path),
                part_document=True,
                manual=not dimensional,
                dimensional_pdf=dimensional,
                content_sha256=file_digest(path),
            )
        )
    candidates[0].update(
        manual=review == 'manual', pdf_review={'status': review}
    )
    for folder in ['Downloads', 'online-pdfs']:
        candidates.insert(
            0,
            dict(
                path=str(tmp_path / folder / 'W-100.pdf'),
                manual=True,
                part_document=True,
                dimensional_pdf=True,
                score=999,
            ),
        )
    record = dict(id='1', bom=dict(part_number='W-100'), candidates=candidates)
    before = deepcopy(record)
    from input.pdf_dimensions import extract_pdf_dimensions

    read = Mock(wraps=extract_pdf_dimensions)
    monkeypatch.setattr('input.pdf_dimensions.extract_pdf_dimensions', read)
    chosen = report_reference(record, [str(database)])
    assert Path(chosen['path']).name == 'W-100 mounting.pdf'
    assert record == before
    assert all(
        Path(call.args[0]).is_relative_to(database)
        for call in read.call_args_list
    )


def test_report_native_screening_reuses_shared_pdf_but_respects_page_scope(
    tmp_path, monkeypatch
):
    pdf = tmp_path / 'shared.pdf'
    make_pdf(pdf, ['ALL DIMENSIONS IN INCHES\n.875 DIA.', 'Instructions only'])
    candidates = [
        dict(path=str(pdf), manual=True, part_document=True, pages_hint=[1])
    ]
    row = dict(id='1', bom=dict(part_number='W-100'), candidates=candidates)
    from input.pdf_dimensions import extract_pdf_dimensions

    read = Mock(wraps=extract_pdf_dimensions)
    monkeypatch.setattr('input.pdf_dimensions.extract_pdf_dimensions', read)
    cache = {}
    assert report_reference(row, [str(tmp_path)], screened=cache)
    assert report_reference(row, [str(tmp_path)], screened=cache)
    assert read.call_count == 1
    candidates[0]['pages_hint'] = [2]
    selected = report_reference(row, [str(tmp_path)], screened=cache)
    assert selected['dimension_review_required']
    assert selected['pages_hint'] == [2]
    assert not selected['dimensional_pdf']
    assert read.call_count == 2


@pytest.mark.parametrize('kind', ['manual', 'approved', 'exact', 'catalogue'])
def test_report_keeps_matched_pdfs_without_dimensions_for_review(tmp_path, kind):
    bom, pdf = tmp_path / 'bom.pdf', tmp_path / 'manual.pdf'
    make_bom(bom)
    make_pdf(pdf, ['Supplier instructions only'])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    candidate = dict(
        path=str(pdf),
        manual=kind == 'manual',
        part_document=kind != 'catalogue',
        reference_only=kind == 'catalogue',
        identity_in_content=True,
        content_identifiers=[result['records'][0]['bom']['part_number']],
        dimensional_pdf=False,
        content_sha256=file_digest(pdf),
    )
    if kind == 'approved':
        candidate['pdf_review'] = dict(status='approved')
    result['records'][0]['candidates'] = [candidate]
    before = deepcopy(result)
    target = tmp_path / 'report.pdf'
    export_parts_bundle(result, target)
    assert result == before
    with pymupdf.open(target) as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        assert len(manifest['records']) == len(result['records'])
        row = manifest['records'][0]
        assert row['candidates'][0]['path'] == str(pdf)
        assert row['candidates'][0]['dimension_review_required']
        assert row['candidates'][0]['comparison_eligible'] is False
        assert not row['candidates'][0]['dimensional_pdf']
        assert row['report_skip_reason'] == ''
        assert review_status(row) == 'Needs review'
        assert any(page.get_links() for page in document)
        text = ' '.join(''.join(page.get_text() for page in document).split())
        assert 'Part reference; dimensions require manual review' in text
    jobs = report_jobs(target, tmp_path / 'imported')
    assert jobs[0]['report_status'] == 'NO DIMENSIONED PDF'
    assert jobs[1]['report_status'] == 'PDF MISSING'


@pytest.mark.parametrize(
    'field,value',
    [
        ('rejected', True),
        ('identity_in_content', False),
        ('project_document', True),
        ('verification_error', 'File unavailable'),
    ],
)
def test_review_fallback_still_rejects_unqualified_references(
    tmp_path, field, value
):
    candidate = dict(
        path=str(tmp_path / 'W-100.pdf'),
        part_document=True,
        identity_in_content=True,
    )
    candidate[field] = value
    record = dict(id='1', bom=dict(part_number='W-100'), candidates=[candidate])
    assert report_reference(record, [tmp_path]) is None


@pytest.mark.parametrize(
    'path,expected',
    [
        (r'\\Synology_NAS\Engineering\Master File\part.pdf', True),
        (r'\\?\UNC\Synology_NAS\Engineering\Master File\part.pdf', True),
        (r'\\synology_nas\engineering\master file\part.pdf', True),
        (r'\\Synology_NAS\Engineering\Master File Extra\part.pdf', False),
        (r'\\Synology_NAS\Engineering\Master File\..\part.pdf', False),
        (r'C:\Users\test\Downloads\part.pdf', False),
        (r'\\Synology_NAS\Engineering\Master File\Downloads\part.pdf', False),
    ],
)
def test_database_paths_are_bounded_and_accept_windows_aliases(path, expected):
    assert (
        database_pdf(
            dict(path=path), [r'\\Synology_NAS\Engineering\Master File']
        )
        is expected
    )


def test_legacy_download_reference_is_skipped_without_reading_it(
    tmp_path, monkeypatch
):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    target = tmp_path / 'report.pdf'
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        manifest['records'][0]['candidates'] = [
            dict(
                path=str(tmp_path / 'Downloads' / 'missing.pdf'),
                manual=True,
                part_document=True,
                dimensional_pdf=True,
                content_sha256='a' * 64,
            )
        ]
        document.embfile_del('PEC All Parts.json')
        document.embfile_add(
            'PEC All Parts.json', json.dumps(manifest).encode()
        )
        raw = document.tobytes()
    target.write_bytes(raw)
    real_digest = file_digest

    def checked_digest(path):
        assert 'Downloads' not in Path(path).parts
        return real_digest(path)

    monkeypatch.setattr('comparison.all_parts.file_digest', checked_digest)
    jobs = report_jobs(target, tmp_path / 'imported')
    assert jobs[0]['report_status'] == 'NO DIMENSIONED PDF'


def test_reference_without_dimensions_stops_discovery_and_stays_in_review(
    tmp_path, monkeypatch
):
    phil, master = tmp_path / 'Phil', tmp_path / 'Master'
    phil.mkdir()
    master.mkdir()
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    make_pdf(phil / 'ABB CL-100R.pdf', ['ABB CL-100R\nInstructions only'])
    drawing = master / 'ABB CL-100R Mounting.pdf'
    make_pdf(drawing, ['ABB CL-100R\nPANEL CUTOUT 12 mm'])
    monkeypatch.setattr(
        'input.search_folders.staged_search_folders',
        lambda roots: [
            ('Phil', [str(phil)]),
            ('Master', [str(master)]),
        ],
    )
    result = find_all_parts(
        bom,
        [phil, master],
        cache_path=tmp_path / 'text.sqlite',
        directory=tmp_path / 'index',
    )
    assert [stage['parts_searched'] for stage in result['search_stages']] == [
        1,
    ]
    assert [stage['parts_found'] for stage in result['search_stages']] == [1]
    reference = report_reference(result['records'][0], result['report_roots'])
    assert reference['path'] == str(phil / 'ABB CL-100R.pdf')
    assert reference['dimension_review_required']


def test_export_keeps_unreadable_alternatives_and_rechecks_their_hashes(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    drawing, instructions = tmp_path / 'mounting.pdf', tmp_path / 'manual.pdf'
    make_pdf(drawing, ['ABB CL-100R\nPANEL CUTOUT 22 mm'])
    make_pdf(instructions, ['ABB CL-100R\nSupplier instructions only'])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = [
        dict(path=str(path), manual=True, part_document=True,
             content_sha256=file_digest(path), content_path=str(path))
        for path in (instructions, drawing)
    ]
    before = deepcopy(result)
    target = tmp_path / 'all-references.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
    candidates = manifest['records'][0]['candidates']
    assert [c['path'] for c in candidates] == [str(drawing), str(instructions)]
    assert candidates[1]['dimension_review_required']
    assert candidates[1]['comparison_eligible'] is False
    assert review_status(manifest['records'][0]) == 'Needs review'
    assert result == before
    original = target.read_bytes()
    make_pdf(instructions, ['Changed instructions'])
    with pytest.raises(ValueError, match='PDF changed'):
        export_parts_bundle(result, target)
    assert target.read_bytes() == original


def test_all_page_scopes_for_one_pdf_are_linked_in_the_same_part_row(tmp_path):
    bom, pdf = tmp_path / 'bom.pdf', tmp_path / 'catalogue.pdf'
    make_bom(bom)
    make_pdf(pdf, ['PANEL CUTOUT 22 mm', 'MOUNTING 30 mm'])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = [
        dict(path=str(pdf), content_path=str(pdf),
             content_sha256=file_digest(pdf), manual=True,
             part_document=True, dimensional_pdf=True, pages_hint=[page])
        for page in (1, 2, 1)
    ]
    target = tmp_path / 'page-scopes.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        links = {uri for page in document for uri in pdf_link_uris(document, page)}
    assert [c['pages_hint'] for c in manifest['records'][0]['candidates']] == [[1], [2]]
    assert {pdf.as_uri() + '#page=1', pdf.as_uri() + '#page=2'} <= links


def test_many_review_references_stay_linked_without_repeated_warning_clutter(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    paths = [tmp_path / f'manual-{number:02}.pdf' for number in range(50)]
    for number, path in enumerate(paths):
        make_pdf(path, [f'ABB CL-100R\nSupplier instructions edition {number}'])
        result['records'][0]['candidates'].append(dict(
            path=str(path), content_path=str(path), content_sha256=file_digest(path),
            manual=True, part_document=True,
        ))
    target = tmp_path / 'many-references.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        links = {uri.split('#', 1)[0] for page in document for uri in pdf_link_uris(document, page)}
        text = ' '.join(''.join(page.get_text() for page in document).split())
    assert len(manifest['records'][0]['candidates']) == 50
    assert {path.as_uri() for path in paths} <= links
    assert text.count('Part reference; dimensions require manual review.') == 1
