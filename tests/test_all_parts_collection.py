"""The complete parts workflow works on new projects without curated links."""

from copy import deepcopy
import json
from pathlib import Path
import queue
import sqlite3
import threading
import unicodedata
import zipfile

import pymupdf
import pytest

from comparison.all_parts import (
    _select_not_in_bom,
    availability,
    collect_parts,
    export_parts_bundle,
    find_all_parts,
    import_parts_pdf,
    read_parts_lists,
    reference_choices,
    review_status,
    validate_sources,
)
from comparison.all_parts_online import download_missing_pdfs, public_model_query
from input.bom_sources import prepare_bom
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from input.pdf_search import cached_identifier_paths, search_pdf_text
from test_bom_pdf_inventory import make_bom, make_pdf


def pdf_link_uris(document, page):
    return [
        document.xref_get_key(xref, 'A/URI')[1]
        for xref, kind, *_ in page.annot_xrefs()
        if kind == pymupdf.PDF_ANNOT_LINK
    ]


def make_table(path, *, count=3, incomplete=False, as_detailed=False):
    with pymupdf.open() as doc:
        page = doc.new_page(width=900, height=900)
        for left in (30, 460):
            page.insert_text((left + 150, 50), 'PARTS LIST')
            xs = [left, left + 30, left + 60, left + 190, left + 400]
            ys = [70 + n * 20 for n in range(count + 2)]
            for x in xs:
                page.draw_line((x, ys[0]), (x, ys[-1]))
            for y in ys:
                page.draw_line((xs[0], y), (xs[-1], y))
            for index, values in enumerate(
                [
                    ['ITEM', 'QTY', 'PART NUMBER', 'DESCRIPTION'],
                    *[
                        [
                            str(n),
                            '2',
                            'AS DETAILED' if as_detailed else f'91-845-{n:03}',
                            '' if incomplete and n == 1 else 'MOUNTING BRACKET',
                        ]
                        for n in range(1, count + 1)
                    ],
                ]
            ):
                for x, text in zip(xs, values):
                    page.insert_text((x + 2, ys[index] + 14), text, fontsize=7)
        doc.save(path)


@pytest.mark.parametrize('count', [30, 40])
def test_parts_lists_preserve_side_by_side_and_long_tables(tmp_path, count):
    path = tmp_path / 'enclosure.pdf'
    make_table(path, count=count)
    rows = read_parts_lists(path)
    assert len(rows) == count * 2
    assert sum(row['item'] == str(count) for row in rows) == 2
    assert {row['quantity'] for row in rows} == {'2'}


def test_incomplete_parts_list_is_not_silently_published(tmp_path):
    path = tmp_path / 'enclosure.pdf'
    make_table(path, incomplete=True)
    with pytest.raises(ValueError, match='Incomplete parts-list'):
        read_parts_lists(path)


def test_identical_boms_count_once_but_enclosure_occurrences_stay_separate(
    tmp_path,
):
    first, second, extra = (
        tmp_path / name for name in ('first.pdf', 'second.pdf', 'enclosure.pdf')
    )
    make_bom(first)
    make_bom(second)
    make_table(extra)
    result = collect_parts(prepare_bom([first, second]), parts_lists=[extra])
    assert len(result['records']) == 8
    assert len(result['duplicate_sources']) == 1
    assert len(result['sources']) == 3


@pytest.mark.parametrize('legacy', [False, True])
def test_cache_wide_lookup_finds_anonymously_named_pdf_and_rejects_foreign_bom(
    tmp_path, legacy
):
    library = tmp_path / 'library'
    library.mkdir()
    good, bad, outside = (
        parent / name
        for parent, name in (
            (library, '247843.pdf'),
            (library, 'other project.pdf'),
            (tmp_path, 'outside.pdf'),
        )
    )
    make_pdf(good, ['ABB CL-100R\nDimensions in mm'])
    make_pdf(bad, ['BILL OF MATERIALS\nABB CL-100R'])
    make_pdf(outside, ['ABB CL-100R'])
    cache = tmp_path / 'cache.sqlite'
    row = dict(
        bom=dict(part_number='W-100', manufacturer_info='ABB - CL-100R'),
        candidates=[],
    )
    search_pdf_text([row], [good, bad, outside], cache, allow_model_ocr=False)
    if legacy:
        with sqlite3.connect(cache) as db:
            db.execute(
                'UPDATE pdf_text SET pages=? WHERE path=?',
                (json.dumps(['ABB CL-100R']), str(good)),
            )
    found = cached_identifier_paths([row], [good, bad], cache)
    assert found == [good]


def test_full_search_rechecks_cache_leads_and_keeps_every_source_row(
    tmp_path, monkeypatch
):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    library = tmp_path / 'library'
    library.mkdir()
    pdf = library / 'numbers-only.pdf'
    make_pdf(pdf, ['ABB CL-100R\nDimensions in mm'])
    cache = tmp_path / 'cache.sqlite'
    item = dict(
        bom=dict(part_number='W-100', manufacturer_info='ABB - CL-100R'),
        candidates=[],
    )
    search_pdf_text([item], [pdf], cache, allow_model_ocr=False)
    monkeypatch.setattr(
        'ocr.engine.run_ocr',
        lambda *a, **k: pytest.fail(
            'Native-only PDFs must not start OCR'
        ),
    )
    result = find_all_parts(
        bom, [library], cache_path=cache, directory=tmp_path / 'index'
    )
    assert len(result['records']) == 2
    assert [availability(r) for r in result['records']] == [
        'PDF available',
        'No PDF found',
    ]
    assert review_status(result['records'][0]) == ''
    repeated = find_all_parts(
        bom, [library], cache_path=cache, directory=tmp_path / 'index'
    )
    assert repeated['reused_lookups'] == 4
    assert repeated['records'] == result['records']
    make_pdf(pdf, ['Different component'])
    changed = find_all_parts(
        bom, [library], cache_path=cache, directory=tmp_path / 'index'
    )
    assert all(availability(r) == 'No PDF found' for r in changed['records'])


def test_shared_family_drawing_does_not_replace_the_individual_part(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('91-845-123-003', '')])
    library = tmp_path / 'library'
    library.mkdir()
    make_pdf(
        library / '91-845-123-002.pdf',
        ['Shared drawing\nDimensions in mm\nMounting 12 mm'],
    )
    result = find_all_parts(
        bom,
        [library],
        cache_path=tmp_path / 'cache.sqlite',
        directory=tmp_path / 'index',
    )
    record = result['records'][0]
    assert availability(record) == 'No PDF found'
    assert record['candidates'] == []


def test_whole_cache_search_reuses_negatives_and_reads_new_supplier_pdfs(tmp_path):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    library.mkdir()
    unrelated = library / 'ABB unrelated datasheet.pdf'
    make_pdf(unrelated, ['ABB\nA different product'])
    cache = tmp_path / 'text.sqlite'
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    assert not search_pdf_text(result['records'], [unrelated], cache)
    good = library / 'ABB CL-100R datasheet.pdf'
    make_pdf(good, ['ABB CL-100R'])
    options = dict(cache_path=cache, directory=tmp_path / 'index')
    found = find_all_parts(bom, [library], **options)
    assert [c['path'] for c in found['records'][0]['candidates']] == [str(good)]
    assert found['text_search']['cached_documents_checked'] == 1
    assert found['text_search']['pdfs_requested'] == 2
    refreshed = find_all_parts(bom, [library], refresh=True, **options)
    assert refreshed['text_search']['pdfs_requested'] == 2


def test_incomplete_cache_lookup_falls_back_without_reusing_partial_negatives(tmp_path, monkeypatch):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    library.mkdir()
    good = library / 'ABB datasheet.pdf'
    make_pdf(good, ['ABB CL-100R'])

    def failed_lookup(*args, **kwargs):
        raise sqlite3.DatabaseError('partial cache read')

    monkeypatch.setattr('comparison.all_parts.cached_identifier_paths', failed_lookup)
    result = find_all_parts(bom, [library], cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index')
    assert availability(result['records'][0]) == 'PDF available'
    assert result['text_search']['pdfs_requested'] == 1
    assert any('partial cache read' in error for error in result['errors'])


@pytest.mark.parametrize('diagnostics', [False, True])
def test_individual_pdf_search_skips_project_mentions_and_finds_later_datasheet(
    tmp_path, monkeypatch, diagnostics
):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    library.mkdir()
    for n in range(6):
        make_pdf(library / f'opaque-{n}.pdf', [
            'ENGINEERING BILL OF MATERIAL\nW-100\nABB CL-100R',
        ])
    for name, title in [
        ('W-100 Bill_Material.pdf', 'Electrical materials'),
        ('W-100 Summarized Inventory.pdf', 'Inventory'),
        ('W-100 Riverside GIS SPEC.pdf', 'Project specifications'),
        ('anonymous.pdf', 'LIST OF MATERIALS'),
    ]:
        make_pdf(library / name, [title + '\nW-100\nABB CL-100R'])
    part_folder = library / 'Other Project BOM'
    part_folder.mkdir()
    good = part_folder / 'ABB CL-100R datasheet.pdf'
    make_pdf(good, ['ABB CL-100R\nMounting 22 mm'])
    make_pdf(library / 'ABB CL-200G datasheet.pdf', ['ABB CL-200G\nPilot light'])
    if diagnostics:
        def warning(location):
            raise ValueError(f'PDF {location} needs review: font diagnostics')
        monkeypatch.setattr('input.pdf_search.check_pdf_diagnostics', warning)
    options = dict(cache_path=tmp_path / 'cache.sqlite', directory=tmp_path / 'index')
    result = find_all_parts(bom, [library], **options)
    assert [c['path'] for c in result['records'][0]['candidates']] == [str(good)]
    assert not result['records'][0]['candidates'][0]['project_document']
    repeated = find_all_parts(bom, [library], **options)
    assert repeated['records'] == result['records']
    good.unlink()
    missing = find_all_parts(bom, [library], **options)
    assert availability(missing['records'][0]) == 'No PDF found'


@pytest.mark.parametrize('count', [0, 1, 5])
def test_reference_choices_keep_all_readable_pdfs_without_changing_inventory(count):
    candidates = [
        dict(path=f'CL-100R part-{n}.pdf', part_document=True, score=n)
        for n in range(count)
    ]
    record = dict(bom=dict(manufacturer_info='ABB - CL-100R'), candidates=candidates)
    before = deepcopy(record)
    choices = reference_choices(record)
    assert len(choices) == count
    assert choices == list(reversed(candidates))
    assert record == before


@pytest.mark.parametrize('extension', ['pdf', 'zip'])
@pytest.mark.parametrize('review', [None, 'manual', 'approved'])
def test_report_keeps_all_distinct_qualified_database_pdfs(
    tmp_path, extension, review
):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    names = [
        'generic.pdf',
        'ABB CL-100R.pdf',
        'W-100 mounting.pdf',
        'another.pdf',
        'rejected W-100.pdf',
    ]
    candidates = []
    for name in names:
        path = tmp_path / name
        make_pdf(path, [name + '\nPANEL CUTOUT 12 mm'])
        candidates.append(
            dict(
                path=str(path),
                content_path=str(path),
                content_sha256=file_digest(path),
                part_document=True,
                score=100,
            )
        )
    candidates[-1]['rejected'] = True
    if review == 'manual':
        candidates[0]['manual'] = True
    elif review == 'approved':
        candidates[0]['pdf_review'] = dict(status='approved')
    duplicate = tmp_path / 'W-100 duplicate.pdf'
    duplicate.write_bytes(Path(candidates[2]['path']).read_bytes())
    candidates.insert(
        3,
        dict(candidates[2], path=str(duplicate), content_path=str(duplicate)),
    )
    result['records'][0]['candidates'] = candidates
    before = deepcopy(result)
    target = tmp_path / f'All Parts.{extension}'
    export_parts_bundle(result, target)
    if extension == 'zip':
        with zipfile.ZipFile(target) as bundle:
            manifest = json.loads(bundle.read('manifest.json'))
            assert len(
                [p for p in bundle.namelist() if p.startswith('PDFs/')]
            ) == (3 if review else 2)
            pdf = bundle.read('All Parts.pdf')
    else:
        with pymupdf.open(target) as document:
            manifest = json.loads(document.embfile_get('PEC All Parts.json'))
            assert document.embfile_names() == ['PEC All Parts.json']
            actual = {
                uri.split('#', 1)[0]
                for page in document
                for uri in pdf_link_uris(document, page)
            }
        restored = import_parts_pdf(target, tmp_path / 'restored')
        assert len(restored['records'][0]['candidates']) == (3 if review else 2)
        pdf = target.read_bytes()
    selected = manifest['records'][0]['candidates']
    expected = ([candidates[0]['path']] if review else []) + [
        candidates[2]['path'], candidates[1]['path']
    ]
    assert [c['path'] for c in selected] == expected
    assert len(manifest['records']) == len(result['records'])
    assert manifest['records'][1]['candidates'] == []
    assert result == before
    if extension == 'pdf':
        assert actual == {Path(p).as_uri() for p in expected}
    with pymupdf.open(stream=pdf, filetype='pdf') as document:
        text = '\n'.join(page.get_text() for page in document)
        assert 'another.pdf' not in text
        assert 'rejected W-100.pdf' not in text


def test_bundle_contains_every_row_deduplicates_pdf_bytes_and_checks_changes(
    tmp_path,
):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R'), ('W-200', 'ABB - CL-100R')])
    library = tmp_path / 'library'
    library.mkdir()
    pdf = library / 'ABB CL-100R.pdf'
    make_pdf(pdf, ['ABB CL-100R\nPANEL CUTOUT 12 mm'])
    result = find_all_parts(
        bom,
        [library],
        cache_path=tmp_path / 'cache.sqlite',
        directory=tmp_path / 'index',
    )
    target = tmp_path / 'all.zip'
    export_parts_bundle(result, target)
    with zipfile.ZipFile(target) as bundle:
        assert bundle.testzip() is None
        assert len([p for p in bundle.namelist() if p.startswith('PDFs/')]) == 1
        assert (
            len([p for p in bundle.namelist() if p.startswith('Sources/')]) == 1
        )
        assert len(json.loads(bundle.read('manifest.json'))['records']) == 2
        with pymupdf.open(
            stream=bundle.read('All Parts.pdf'), filetype='pdf'
        ) as doc:
            assert 'W-100' in '\n'.join(p.get_text() for p in doc)
    previous = target.read_bytes()
    make_pdf(pdf, ['Changed'])
    with pytest.raises(ValueError, match='changed'):
        export_parts_bundle(result, target)
    assert target.read_bytes() == previous


def test_linked_pdf_stays_small_and_moves_without_changing_reference_locations(tmp_path):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    library.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R'), ('W-200', 'ABB - CL-100R')])
    reference = library / 'ABB CL-100R.pdf'
    make_pdf(reference, ['ABB CL-100R\nPANEL CUTOUT 12 mm'])
    result = find_all_parts(bom, [library], cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index')
    target = tmp_path / 'All Parts.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        names = document.embfile_names()
        assert names == ['PEC All Parts.json']
        assert all(row['bom']['part_number'] in ''.join(p.get_text() for p in document) for row in result['records'])
        actions = [document.xref_get_key(xref, 'A')[1] for page in document for xref, kind, *_ in page.annot_xrefs() if kind == pymupdf.PDF_ANNOT_LINK]
        assert len(actions) >= 2
        assert all('/S/URI' in action.replace(' ', '') for action in actions)
        assert all(uri.split('#', 1)[0] == reference.as_uri() for page in document for uri in pdf_link_uris(document, page))
        assert 'ABB CL-100R\n' not in '\n'.join(p.get_text() for p in document)
        assert target.stat().st_size < 100_000
    moved = tmp_path / 'moved'
    moved.mkdir()
    report = moved / target.name
    target.rename(report)
    imported = import_parts_pdf(report, tmp_path / 'restored')
    assert len(imported['records']) == 2
    validate_sources(imported)
    for row in imported['records']:
        candidate = row['candidates'][0]
        assert Path(candidate['path']) == reference
        assert file_digest(candidate['path']) == candidate['content_sha256']
        assert candidate['verified'] is False
        assert candidate['comparison_eligible'] is False
    export_parts_bundle(imported, moved / 'reexport.pdf')
    reference.unlink()
    with pytest.raises(OSError):
        import_parts_pdf(report, tmp_path / 'restored')


def test_portable_export_preserves_previous_report_on_change_or_cancellation(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    target = tmp_path / 'All Parts.pdf'
    export_parts_bundle(result, target)
    previous = target.read_bytes()
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        export_parts_bundle(result, target, cancel=cancel)
    assert target.read_bytes() == previous
    with pytest.raises(ValueError, match='separate'):
        export_parts_bundle(result, bom)
    make_pdf(bom, ['Changed source'])
    with pytest.raises(ValueError, match='changed'):
        export_parts_bundle(result, target)
    assert target.read_bytes() == previous


def test_reference_links_open_each_rows_source_page_without_including_drawings(tmp_path):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'reference.pdf'
    make_bom(bom, [('W-100', 'Maker - ModelA'), ('W-200', 'Maker - ModelB')])
    make_pdf(reference, ['OMITTED_FIRST_PAGE', 'MODEL_A_PAGE_TWO', 'MODEL_B_PAGE_THREE', 'OMITTED_LAST_PAGE'])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    digest = file_digest(reference)
    for number, row in enumerate(result['records'], 2):
        row['candidates'] = [dict(path=str(reference), content_sha256=digest, part_document=True, dimensional_pdf=True, manual=True, pages_hint=[number])]
    report = tmp_path / 'report.pdf'
    export_parts_bundle(result, report)
    with pymupdf.open(report) as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        assert manifest['pec_all_parts_version'] == 2
        assert document.embfile_names() == ['PEC All Parts.json']
        text = '\n'.join(page.get_text() for page in document)
        assert all(marker not in text for marker in ['OMITTED_FIRST_PAGE', 'MODEL_A_PAGE_TWO', 'MODEL_B_PAGE_THREE', 'OMITTED_LAST_PAGE'])
        destinations = set(pdf_link_uris(document, document[1]))
        assert destinations == {reference.as_uri() + '#page=2', reference.as_uri() + '#page=3'}


def test_catalogue_filename_link_opens_the_drawing_page_not_the_cover(tmp_path):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'reference.pdf'
    make_bom(bom)
    make_pdf(reference, ['COVER', 'NOTES', 'CUTOUT_PAGE'])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = [dict(
        path=str(reference), content_sha256=file_digest(reference), part_document=True,
        dimensional_pdf=True, manual=True, pages_hint=None, dimension_pages=[3])]
    target = tmp_path / 'report.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        uris = [uri for page in document for uri in pdf_link_uris(document, page)]
    assert uris and all(uri == reference.as_uri() + '#page=3' for uri in uris)


@pytest.mark.parametrize('hints', [None, [], [0, -1, 99, '2', True]])
def test_reference_without_valid_page_hints_opens_the_first_page(tmp_path, hints):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'reference.pdf'
    make_bom(bom)
    make_pdf(reference, ['FIRST_REFERENCE_PAGE', 'SECOND_REFERENCE_PAGE'])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = [dict(
        path=str(reference), content_sha256=file_digest(reference),
        part_document=True, dimensional_pdf=True, manual=True, pages_hint=hints, dimension_pages=None,
    )]
    target = tmp_path / 'report.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        text = '\n'.join(page.get_text() for page in document)
        assert 'FIRST_REFERENCE_PAGE' not in text and 'SECOND_REFERENCE_PAGE' not in text
        assert all(uri.endswith('#page=1') for page in document for uri in pdf_link_uris(document, page))


def make_legacy_embedded_report(result, target):
    bundle_path = target.with_suffix('.zip')
    export_parts_bundle(result, bundle_path)
    with zipfile.ZipFile(bundle_path) as bundle:
        manifest = json.loads(bundle.read('manifest.json'))
        manifest['pec_all_parts_version'] = 1
        with pymupdf.open(stream=bundle.read('All Parts.pdf'), filetype='pdf') as document:
            for name in bundle.namelist():
                if name.startswith(('Sources/', 'PDFs/')):
                    document.embfile_add(name, bundle.read(name))
            document.embfile_add('PEC All Parts.json', json.dumps(manifest).encode())
            document.save(target)


def test_older_embedded_report_still_imports_without_original_files(tmp_path):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'part.pdf'
    make_bom(bom)
    make_pdf(reference, ['Original part reference\nPANEL CUTOUT 12 mm'])
    original = reference.read_bytes()
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = [dict(
        path=str(reference), content_sha256=file_digest(reference), part_document=True, manual=True,
    )]
    report = tmp_path / 'legacy.pdf'
    make_legacy_embedded_report(result, report)
    bom.unlink()
    reference.unlink()
    restored = import_parts_pdf(report, tmp_path / 'restored')
    assert Path(restored['records'][0]['candidates'][0]['path']).read_bytes() == original


def test_import_of_changed_linked_reference_requires_another_search(tmp_path):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'part.pdf'
    make_bom(bom)
    make_pdf(reference, ['Original part reference\nPANEL CUTOUT 12 mm'])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = [dict(
        path=str(reference), content_sha256=file_digest(reference), part_document=True, manual=True,
    )]
    report = tmp_path / 'linked.pdf'
    export_parts_bundle(result, report)
    make_pdf(reference, ['Changed part reference'])
    with pytest.raises(ValueError, match='Linked PDF changed'):
        import_parts_pdf(report, tmp_path / 'restored')


def test_shared_document_id_opens_the_same_file_named_in_the_catalogue(tmp_path):
    bom, first, copy = tmp_path / 'bom.pdf', tmp_path / 'first.pdf', tmp_path / 'copy.pdf'
    make_bom(bom, [('W-100', 'Maker - A'), ('W-200', 'Maker - B')])
    make_pdf(first, ['Shared part reference\nPANEL CUTOUT 12 mm'])
    copy.write_bytes(first.read_bytes())
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    for row, path in zip(result['records'], [first, copy]):
        row['candidates'] = [dict(path=str(path), content_sha256=file_digest(path), part_document=True, manual=True)]
    report = tmp_path / 'linked.pdf'
    export_parts_bundle(result, report)
    with pymupdf.open(report) as document:
        assert all(uri == first.as_uri() + '#page=1' for page in document for uri in pdf_link_uris(document, page))
        text = '\n'.join(page.get_text() for page in document)
        text = unicodedata.normalize('NFKC', text)
        assert 'first.pdf' in text and 'copy.pdf' not in text


@pytest.mark.parametrize('target_path', ['relative.pdf', 'C:/bad.exe', 'https://example.test/part.pdf'])
def test_external_reference_links_reject_non_pdf_and_relative_locations(tmp_path, target_path):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'part.pdf'
    make_bom(bom)
    make_pdf(reference, ['Part reference'])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['candidates'] = [dict(
        path=str(reference), original_path=target_path,
        content_sha256=file_digest(reference), part_document=True, manual=True,
    )]
    with pytest.raises(ValueError, match='absolute PDF file location'):
        export_parts_bundle(result, tmp_path / 'linked.pdf')


@pytest.mark.parametrize('filename', [
    "\\\\Synology_NAS\\Engineering\\Owner's Files\\part #1 \u03b2.pdf",
    "C:\\Drawings\\Owner's Files\\part #1 \u03b2.pdf",
])
def test_external_file_action_preserves_unc_and_unicode_paths_in_pdfium(filename):
    import ctypes
    import pypdfium2
    import pypdfium2.raw as raw
    from comparison.all_parts_report import link_reference_files

    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_link(dict(kind=pymupdf.LINK_URI, **{'from': pymupdf.Rect(10, 10, 60, 40)}, uri='PDFs/ref.pdf'))
        rows = [dict(references=[dict(path=filename, bundle_path='PDFs/ref.pdf', page_count=1)])]
        link_reference_files(document, rows)
        data = document.tobytes()
    with pypdfium2.PdfDocument(data) as document:
        page = document[0]
        try:
            position, link = ctypes.c_int(0), raw.FPDF_LINK()
            assert raw.FPDFLink_Enumerate(page.raw, ctypes.byref(position), ctypes.byref(link))
            action = raw.FPDFLink_GetAction(link)
            assert raw.FPDFAction_GetType(action) == raw.PDFACTION_URI
            size = raw.FPDFAction_GetURIPath(document.raw, action, None, 0)
            buffer = ctypes.create_string_buffer(size)
            raw.FPDFAction_GetURIPath(document.raw, action, buffer, size)
            assert buffer.value.decode('utf-8') == Path(filename).as_uri() + '#page=1'
        finally:
            page.close()


@pytest.mark.parametrize('damage', ['missing', 'changed', 'traversal'])
def test_import_rejects_missing_damaged_or_unsafe_embedded_references(tmp_path, damage):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    target = tmp_path / 'report.pdf'
    make_legacy_embedded_report(collect_parts(bom), target)
    with pymupdf.open(target) as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        name = manifest['sources'][0]['bundle_path']
        if damage == 'missing':
            document.embfile_del(name)
        elif damage == 'changed':
            document.embfile_del(name)
            document.embfile_add(name, b'Changed reference')
        else:
            manifest['sources'][0]['bundle_path'] = '../../outside.pdf'
            document.embfile_del('PEC All Parts.json')
            document.embfile_add('PEC All Parts.json', json.dumps(manifest).encode())
        raw = document.tobytes()
    target.write_bytes(raw)
    with pytest.raises(ValueError):
        import_parts_pdf(target, tmp_path / 'restored')
    assert not (tmp_path / 'outside.pdf').exists()


@pytest.mark.parametrize('extension', ['.pdf', '.zip'])
def test_report_matches_landscape_tables_and_document_catalogue(tmp_path, extension):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    library.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R'), ('W-200', 'ABB - CL-100R')])
    reference = library / 'ABB CL-100R.pdf'
    make_pdf(reference, ['ABB CL-100R\nPANEL CUTOUT 12 mm'])
    result = find_all_parts(bom, [library], cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index')
    result['report_title'] = 'Project & <North> - All Parts'
    result['outline_nodes'] = [dict(tag='NP1', kind='nameplate', description='Relay & fuse', source=dict(page=7))]
    result['records'][1]['candidates'] = []
    target = tmp_path / ('report' + extension)
    export_parts_bundle(result, target)
    if extension == '.zip':
        with zipfile.ZipFile(target) as bundle:
            raw = bundle.read('All Parts.pdf')
            html = bundle.read('All Parts.html').decode('utf-8')
            assert '<table>' in html and '<thead>' in html
            assert 'Project &amp; &lt;North&gt;' in html
    else:
        raw = target.read_bytes()
    with pymupdf.open(stream=raw, filetype='pdf') as document:
        inventory_pages = len(document)
        assert all(page.rect.width == 842 and page.rect.height == 595 for page in list(document)[:inventory_pages])
        text = unicodedata.normalize('NFKC', '\n'.join(page.get_text() for page in list(document)[:inventory_pages]))
        assert 'Project & <North> - All Parts' in document[0].get_text()
        assert '2 source entries; 1 reference PDFs' in document[0].get_text()
        for label in ['W-100', 'W-200', 'No PDF found', 'Outline tag index', 'NP1', 'Reference PDF catalogue', 'D001', 'Source files and coverage']:
            assert label in text
        assert text.count(reference.name) == 1
        assert document[1].search_for('W-100')[0].y0 < document[1].search_for('PILOT LIGHT')[0].y0
        for number, page in enumerate(list(document)[:inventory_pages], 1):
            assert f'Page {number} of {inventory_pages}' in page.get_text()
        assert any(
            any(c and all(abs(a-b) < .005 for a,b in zip(c, (143/255, 176/255, 194/255)))
                for c in (drawing.get('fill'), drawing.get('color')))
            for drawing in document[1].get_drawings()
        )


def test_import_of_ordinary_pdf_explains_missing_inventory(tmp_path):
    target = tmp_path / 'ordinary.pdf'
    make_pdf(target, ['An ordinary drawing'])
    with pytest.raises(ValueError, match='no parts inventory'):
        import_parts_pdf(target, tmp_path / 'restored')


def test_public_queries_never_include_stock_numbers_tags_or_project_descriptions():
    row = dict(
        part_number='W-111-999',
        manufacturer_info='ABB - CL-100R',
        description='Secret project Westport',
        location='NP10',
    )
    assert public_model_query(row) == 'ABB "CL-100R" datasheet PDF'
    row['manufacturer_info'] = 'Internal - W-111-999'
    assert public_model_query(row) is None


def test_online_search_reads_whole_catalog_and_never_approves(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    with pymupdf.open() as doc:
        for n in range(45):
            doc.new_page().insert_text(
                (40, 50), 'ABB CL-100R' if n == 44 else 'Catalogue'
            )
        raw = doc.tobytes()
    url = 'https://manufacturer.example/catalog.pdf'
    calls = []

    def fetch(link):
        calls.append(link)
        return link, raw

    updated = download_missing_pdfs(
        result,
        tmp_path / 'downloads',
        tmp_path / 'cache.sqlite',
        search=lambda q: ['https://127.0.0.1/private.pdf', url],
        fetch=fetch,
    )
    assert calls == [url]
    assert availability(updated['records'][0]) == 'PDF available'
    assert updated['records'][0]['candidates'][0]['pages_hint'] == [45]
    assert updated['records'][0]['candidates'][0]['verified'] is False
    assert result['records'][0]['candidates'] == []


def test_cancel_before_search_publishes_no_partial_results(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        collect_parts(bom, cancel=cancel)


def test_repeat_preserves_source_rows_without_linking_the_enclosure_bom(tmp_path):
    bom, extra = tmp_path / 'bom.pdf', tmp_path / 'enclosure.pdf'
    make_bom(bom)
    make_table(extra, as_detailed=True)
    original = extra.read_bytes()
    with pymupdf.open(stream=original, filetype='pdf') as doc, pymupdf.open(
        stream=original, filetype='pdf'
    ) as copy:
        doc.insert_pdf(copy)
        raw = doc.tobytes()
    extra.write_bytes(raw)
    library = tmp_path / 'library'
    library.mkdir()
    kwargs = dict(
        parts_lists=[extra],
        cache_path=tmp_path / 'cache.sqlite',
        directory=tmp_path / 'index',
    )
    first = find_all_parts(bom, [library], **kwargs)
    second = find_all_parts(bom, [library], **kwargs)
    assert first['records'] == second['records']
    for record in second['records']:
        if record['origin'] == 'Enclosure parts list':
            assert record['candidates'] == []
    assert {r['bom']['page'] for r in second['records'] if r['origin'] == 'Enclosure parts list'} == {1, 2}


def test_reference_diagnostics_never_become_strict_dimension_evidence(
    tmp_path, monkeypatch
):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    library.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    pdf = library / 'ABB CL-100R.pdf'
    make_pdf(pdf, ['ABB CL-100R\nMounting 12 mm'])

    def diagnostic(location):
        raise ValueError(f'PDF {location} needs review: font diagnostics')

    monkeypatch.setattr('input.pdf_search.check_pdf_diagnostics', diagnostic)
    cache = tmp_path / 'cache.sqlite'
    result = find_all_parts(
        bom, [library], cache_path=cache, directory=tmp_path / 'index'
    )
    record = result['records'][0]
    assert availability(record) == 'PDF available'
    assert review_status(record) == 'Needs review'
    assert not record['candidates'][0]['dimensional_pdf']
    strict = dict(bom=record['bom'], candidates=[])
    assert search_pdf_text([strict], [pdf], cache, allow_model_ocr=False)
    assert not strict['candidates']
    repeated = find_all_parts(
        bom, [library], cache_path=cache, directory=tmp_path / 'index'
    )
    assert repeated['records'] == result['records']


def test_public_search_filters_unrelated_results_and_decodes_redirects():
    from comparison.all_parts_online import search_public_pdfs

    body = b'<html><a href="https://unrelated.example/random.pdf">Unrelated catalogue</a><a href="/url?q=https%3A%2F%2Fmaker.example%2FCL-100R.pdf">ABB CL-100R Datasheet</a></html>'

    def fetch(url):
        return 'https://www.google.com/search', body

    assert search_public_pdfs('ABB "CL-100R" datasheet PDF', fetch=fetch) == [
        'https://maker.example/CL-100R.pdf'
    ]


def test_public_search_says_blocked_when_no_engine_returns_results():
    from comparison.all_parts_online import search_public_pdfs

    captcha = b'<html><body>Please verify you are human</body></html>'

    def fetch(url):
        return url, captcha

    with pytest.raises(ValueError, match='may be blocking'):
        search_public_pdfs('ABB "CL-100R" datasheet PDF', fetch=fetch)


def test_public_search_says_blocked_when_every_search_fails():
    from comparison.all_parts_online import search_public_pdfs

    def fetch(url):
        raise OSError('HTTP Error 429')

    with pytest.raises(ValueError, match='may be blocking.*429'):
        search_public_pdfs('ABB "CL-100R" datasheet PDF', fetch=fetch)


def test_public_search_says_no_match_when_results_exist_but_none_fit():
    from comparison.all_parts_online import search_public_pdfs

    body = b'<html><a href="https://other.example/x.pdf">Some other catalogue</a></html>'

    def fetch(url):
        return url, body

    with pytest.raises(ValueError, match='none mention this model') as caught:
        search_public_pdfs('ABB "CL-100R" datasheet PDF', fetch=fetch)
    assert 'blocking' not in str(caught.value)


def test_complete_search_respects_saved_pdf_rejections(tmp_path):
    from comparison.pdf_match_memory import reject_bom_pdf

    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    library.mkdir()
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    pdf = library / 'ABB CL-100R.pdf'
    make_pdf(pdf, ['ABB CL-100R\nPANEL CUTOUT 12 mm'])
    options = dict(
        cache_path=tmp_path / 'cache.sqlite', directory=tmp_path / 'index'
    )
    first = find_all_parts(bom, [library], **options)
    reject_bom_pdf(
        first['records'][0],
        pdf,
        'Wrong revision',
        project_key=file_digest(bom),
        store=tmp_path / 'reviewed-pdfs.sqlite',
    )
    repeated = find_all_parts(bom, [library], **options)
    assert availability(repeated['records'][0]) == 'No PDF found'
    assert review_status(repeated['records'][0]) == 'Needs review'


def test_export_resolves_repeated_reference_paths_once(tmp_path, monkeypatch):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    unused = tmp_path / 'unrelated.pdf'
    make_pdf(unused, ['Unrelated model'])
    result['records'] *= 200
    for record in result['records']:
        record['candidates'] = [dict(path=str(unused), rejected=True)]
    original = Path.resolve
    resolved = []

    def track(path, *args, **kwargs):
        resolved.append(str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'resolve', track)
    export_parts_bundle(result, tmp_path / 'report.pdf')
    assert resolved.count(str(unused)) == 1


@pytest.mark.parametrize('extension', ['.pdf', '.zip'])
def test_export_omits_outline_material_rows_without_changing_workflow_data(
    tmp_path, extension
):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    outline_pdf = tmp_path / 'outline-only-reference.pdf'
    make_pdf(outline_pdf, ['OUTLINE-ONLY-MODEL\nPANEL CUTOUT 12 mm'])
    outline = deepcopy(result['records'][0])
    outline.update(id='2', origin='Outline material list')
    outline['bom']['part_number'] = 'OUTLINE-ONLY-PART'
    outline['bom']['description'] = 'UNIQUE OUTLINE MATERIAL DESCRIPTION'
    outline['candidates'] = [
        dict(
            path=str(outline_pdf),
            manual=True,
            part_document=True,
            content_sha256=file_digest(outline_pdf),
        )
    ]
    enclosure = deepcopy(result['records'][0])
    enclosure.update(id='3', origin='Enclosure parts list')
    enclosure['bom']['part_number'] = 'ENCLOSURE-PART'
    result['records'].extend([outline, enclosure])
    before = deepcopy(result)
    target = tmp_path / ('report' + extension)
    export_parts_bundle(result, target)
    assert result == before
    if extension == '.zip':
        with zipfile.ZipFile(target) as bundle:
            manifest = json.loads(bundle.read('manifest.json'))
            pdf = bundle.read('All Parts.pdf')
            for name in ['All Parts.html', 'All Parts.csv']:
                assert 'Outline material list' not in bundle.read(name).decode(
                    'utf-8-sig'
                )
                assert 'OUTLINE-ONLY-PART' not in bundle.read(name).decode(
                    'utf-8-sig'
                )
            assert not any(name.startswith('PDFs/') for name in bundle.namelist())
    else:
        pdf = target.read_bytes()
        with pymupdf.open(stream=pdf, filetype='pdf') as document:
            manifest = json.loads(document.embfile_get('PEC All Parts.json'))
    assert {r['origin'] for r in manifest['records']} == {
        'BOM',
        'Enclosure parts list',
    }
    assert [r['id'] for r in manifest['records']] == ['1', '3']
    with pymupdf.open(stream=pdf, filetype='pdf') as document:
        text = '\n'.join(page.get_text() for page in document)
        assert 'Outline material list' not in text
        assert 'OUTLINE-ONLY-PART' not in text
        assert 'UNIQUE OUTLINE MATERIAL DESCRIPTION' not in text
        assert 'outline-only-reference.pdf' not in text
        assert 'W-100' in text and 'ENCLOSURE-PART' in text
        assert '2 source entries; 0 reference PDFs' in document[0].get_text()
    if extension == '.pdf':
        imported = import_parts_pdf(target, directory=tmp_path / 'imported')
        assert [r['origin'] for r in imported['records']] == [
            'BOM', 'Enclosure parts list'
        ]


def test_lettered_and_decimal_item_numbers_are_not_dropped(tmp_path):
    path = tmp_path / 'items.pdf'
    items = ['1', '2A', '3.1', 'NOTE']
    with pymupdf.open() as doc:
        page = doc.new_page(width=900, height=900)
        page.insert_text((180, 50), 'PARTS LIST')
        xs = [30, 60, 90, 220, 430]
        ys = [70 + n * 20 for n in range(len(items) + 2)]
        for x in xs:
            page.draw_line((x, ys[0]), (x, ys[-1]))
        for y in ys:
            page.draw_line((xs[0], y), (xs[-1], y))
        rows = [['ITEM', 'QTY', 'PART NUMBER', 'DESCRIPTION']] + [
            [item, '2', f'PN-{n}', 'BRACKET'] for n, item in enumerate(items)
        ]
        for index, values in enumerate(rows):
            for x, text in zip(xs, values):
                page.insert_text((x + 2, ys[index] + 14), text, fontsize=7)
        doc.save(path)
    assert [row['item'] for row in read_parts_lists(path)] == ['1', '2A', '3.1']


@pytest.mark.parametrize(
    'location, tags',
    [('CT9', ['CT9']), ('R2-1', None), ('R2-1, CT9', ['CT9'])],
)
def test_a_material_row_is_kept_only_for_devices_not_in_the_bom(
    tmp_path, location, tags
):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])  # lists device R2-1 only
    records = collect_parts(bom)['records']
    material = deepcopy(records[0])
    material.update(id='2', origin='Outline material list')
    material['bom']['location'] = location
    records += [material, dict(deepcopy(material), id='3')]  # printed twice
    selected = {}
    nodes = {t: dict(nameplate=dict(text='COUNTER')) for t in ('R2-1', 'CT9')}
    _select_not_in_bom(records, nodes, selected, {})
    assert list(selected) == (['2'] if tags else [])
    assert not tags or (material['outline_tags'], material['not_in_bom']) == (
        tags, True)


def test_export_keeps_a_marked_material_row(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    material = deepcopy(result['records'][0])
    material.update(id='2', origin='Outline material list', candidates=[],
                    not_in_bom=True)
    result['records'].append(material)
    export_parts_bundle(result, tmp_path / 'report.pdf')
    with pymupdf.open(tmp_path / 'report.pdf') as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        text = ' '.join(page.get_text() for page in document)
    assert [r['id'] for r in manifest['records']] == ['1', '2']
    assert 'Not in BOM' in text


def test_a_shared_model_does_not_list_a_device_in_the_bom(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])  # lists device R2-1 only
    records = collect_parts(bom)['records']
    listed = records[0]
    # The material list's same model tagged the BOM row for both devices.
    listed['outline_tags'] = ['R2-1', 'CT9']
    material = deepcopy(listed)
    material.update(id='2', origin='Outline material list',
                    linked_bom=deepcopy(listed['bom']))
    material['bom']['location'] = 'R2-1, CT9'
    selected = {listed['id']: listed}
    nodes = {t: dict(nameplate=dict(text='COUNTER')) for t in ('R2-1', 'CT9')}
    _select_not_in_bom([*records, material], nodes, selected, {})
    assert listed['outline_tags'] == ['R2-1']
    assert material['outline_tags'] == ['CT9'] and material['not_in_bom']
