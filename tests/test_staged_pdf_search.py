"""Exact files arrive before content searches for unresolved BOM rows."""

import json
import csv
import queue
import threading
from unittest.mock import Mock

import pymupdf
import pytest

from all_parts_ui import AllPartsWindow
from comparison.all_parts import collect_parts, export_parts_bundle, find_all_parts, reference_choices
from comparison.all_parts_online import download_missing_pdfs
from comparison.bom_pdf_inventory import build_bom_inventory
from comparison.pdf_match_memory import reject_bom_pdf
from input.bom_lookup import DEFAULT_SEARCH_ROOTS
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from input.search_folders import staged_search_folders
from test_bom_pdf_inventory import make_bom, make_pdf
from test_pdf_accuracy_memory import scanned_pdf


def test_standard_order_omits_broad_archive_and_keeps_custom_folders():
    phil, master = DEFAULT_SEARCH_ROOTS
    engineering = r'\\Synology_NAS\Engineering'
    assert staged_search_folders([master, engineering, phil]) == [
        ("Phil's PDF folder", [phil]),
        ('Master File', [master]),
    ]
    assert staged_search_folders([engineering, 'C:/Extra PDFs'])[-1] == (
        'Other configured folders',
        ['C:/Extra PDFs'],
    )
    assert staged_search_folders(['C:/Parts']) == [
        ('Configured folders', ['C:/Parts'])
    ]
    assert staged_search_folders([phil.lower() + '\\'])[0][1] == [phil]


def test_np8_scanned_master_file_arrives_before_any_broad_content_search(
    libraries, tmp_path, monkeypatch
):
    from copy import deepcopy
    from pathlib import Path
    from comparison.all_parts import review_status

    bom, phil, master, _, _, _, text = libraries
    row = next(
        row
        for row in json.loads(
            (
                Path(__file__).parent
                / 'fixtures/part_discovery/pompano_ocr.json'
            ).read_text()
        )['bom_rows']
        if row['part_number'] == '73-151-146-001'
    )
    make_bom(
        bom,
        [
            (row['part_number'], row['manufacturer_info']),
            ('W-300', 'ABB - CL-300B'),
        ],
    )
    make_pdf(
        phil / 'Electroswitch catalogue.pdf',
        [row['manufacturer_info'] + '\nPANEL CUTOUT 22 mm'],
    )
    nested = master / '73-151-XXX DRAWINGS' / 'another level'
    nested.mkdir(parents=True)
    pdf = nested / '73-151-146-001 Rev 04 Control Switch (Open Close).pdf'
    scanned_pdf(pdf)
    recognize = Mock(
        return_value=[
            dict(
                page=1,
                region=[0, 0, 100, 100],
                text='DRAWING NO: 73-151-146-001\nELECTROSWITCH 74202AGP',
            )
        ]
    )
    monkeypatch.setattr('input.pdf_model_ocr.model_field_text', recognize)
    updates = []

    def broad_search(*args, **kwargs):
        assert any(
            reference_choices(update['records'][0]) for update in updates
        )
        assert all(
            item['bom']['part_number'] != row['part_number'] for item in args[0]
        )
        return text(*args, **kwargs)

    monkeypatch.setattr('comparison.all_parts.search_pdf_text', broad_search)
    options = dict(
        cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index'
    )
    result = find_all_parts(
        bom,
        DEFAULT_SEARCH_ROOTS,
        on_result=lambda result: updates.append(deepcopy(result)),
        **options
    )
    record = result['records'][0]
    candidate = reference_choices(record)[0]
    assert candidate['path'] == str(pdf)
    assert candidate['evidence'] == 'OCR model field'
    assert candidate['comparison_eligible'] is False
    assert review_status(record) == 'Needs review'
    assert result['search_stages'][0]['parts_searched'] == 1
    recognize.reset_mock()
    repeated = find_all_parts(bom, DEFAULT_SEARCH_ROOTS, **options)
    assert reference_choices(repeated['records'][0])[0]['path'] == str(pdf)
    recognize.assert_not_called()
    updates.clear()
    picker = build_bom_inventory(
        bom,
        DEFAULT_SEARCH_ROOTS,
        pdf_discovery_only=True,
        cache_path=options['cache_path'],
        folder_index_directory=options['directory'],
        on_result=lambda result: updates.append(
            dict(records=deepcopy(result['items']))
        ),
    )
    assert reference_choices(picker['items'][0])[0]['path'] == str(pdf)
    assert not picker['items'][0]['confirmed_pdf']
    recognize.assert_not_called()


@pytest.fixture
def libraries(tmp_path, monkeypatch):
    phil, master = tmp_path / 'Phil PDFs', tmp_path / 'Master File'
    phil.mkdir()
    master.mkdir()
    groups = [
        ("Phil's PDF folder", [str(phil)]),
        ('Master File', [str(master)]),
    ]
    monkeypatch.setattr(
        'input.search_folders.staged_search_folders', lambda roots: groups
    )
    bom = tmp_path / 'bom.pdf'
    make_bom(
        bom,
        [
            ('W-100', 'ABB - CL-100R'),
            ('W-200', 'ABB - CL-200G'),
            ('W-300', 'ABB - CL-300B'),
        ],
    )
    first, second = phil / 'ABB CL-100R.pdf', master / 'ABB CL-200G.pdf'
    make_pdf(first, ['ABB CL-100R\nPANEL CUTOUT 12 mm'])
    make_pdf(second, ['ABB CL-200G\nPANEL CUTOUT 12 mm'])
    make_pdf(master / 'W-100 ABB CL-100R.pdf', ['W-100\nABB CL-100R'])
    from comparison import all_parts

    scan = Mock(wraps=all_parts.indexed_pdfs)
    text = Mock(wraps=all_parts.search_pdf_text)
    monkeypatch.setattr(all_parts, 'indexed_pdfs', scan)
    monkeypatch.setattr(all_parts, 'search_pdf_text', text)
    return bom, phil, master, first, second, scan, text


def test_master_excludes_resolved_rows_and_preserves_every_source_row(
    libraries, tmp_path
):
    bom, phil, master, first, second, scan, text = libraries
    options = dict(
        cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index'
    )
    result = find_all_parts(bom, DEFAULT_SEARCH_ROOTS, **options)
    assert [call.args[0] for call in scan.call_args_list] == [
        [str(phil)],
        [str(master)],
    ]
    assert [
        [r['bom']['part_number'] for r in call.args[0]]
        for call in text.call_args_list
    ] == [
        ['W-200', 'W-300'],
        ['W-200', 'W-300'],
    ]
    assert [s['parts_searched'] for s in result['search_stages']] == [2, 2]
    assert [s['parts_found'] for s in result['search_stages']] == [0, 1]
    assert len(result['records']) == 3
    assert reference_choices(result['records'][0])[0]['path'] == str(
        master / 'W-100 ABB CL-100R.pdf'
    )
    assert reference_choices(result['records'][1])[0]['path'] == str(second)
    assert not reference_choices(result['records'][2])
    repeated = find_all_parts(bom, DEFAULT_SEARCH_ROOTS, **options)
    assert [s['parts_found'] for s in repeated['search_stages']] == [0, 1]
    assert reference_choices(repeated['records'][0])[0]['path'] == str(
        master / 'W-100 ABB CL-100R.pdf'
    )


@pytest.mark.parametrize('dimensional', [False, True])
def test_each_layer_and_ocr_receive_only_parts_without_a_qualified_pdf(
    libraries, tmp_path, monkeypatch, dimensional
):
    from input import pdf_search

    bom, _, master, first, second, _, text = libraries
    (master / 'W-100 ABB CL-100R.pdf').unlink()
    make_pdf(
        first,
        [
            'ABB CL-100R\n'
            + ('PANEL CUTOUT 12 mm' if dimensional else 'Datasheet')
        ],
    )
    make_pdf(second, ['ABB CL-200G\nDatasheet'])
    ocr = Mock(wraps=pdf_search._search_pdf_text)
    monkeypatch.setattr(pdf_search, '_search_pdf_text', ocr)
    options = dict(
        cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index'
    )
    result = find_all_parts(bom, DEFAULT_SEARCH_ROOTS, **options)
    assert [
        [r['bom']['part_number'] for r in call.args[0]]
        for call in text.call_args_list
    ] == [['W-100', 'W-200', 'W-300'], ['W-200', 'W-300']]
    assert [r['bom']['part_number'] for r in ocr.call_args.args[0]] == ['W-300']
    assert reference_choices(result['records'][0])[0]['path'] == str(first)
    assert reference_choices(result['records'][1])[0]['path'] == str(second)
    assert not reference_choices(result['records'][1])[0]['dimensional_pdf']
    assert not result['records'][1].get('confirmed_pdf')
    assert not reference_choices(result['records'][2])
    assert [s['parts_searched'] for s in result['search_stages']] == [3, 2]
    assert [s['parts_found'] for s in result['search_stages']] == [1, 1]
    searched = text.call_count
    repeated = find_all_parts(bom, DEFAULT_SEARCH_ROOTS, **options)
    assert text.call_count == searched
    assert reference_choices(repeated['records'][0])[0]['path'] == str(first)
    assert reference_choices(repeated['records'][1])[0]['path'] == str(second)


def test_all_resolved_in_phil_skips_broad_master_search_and_public_requests(
    libraries, tmp_path
):
    bom, phil, master, first, _, scan, text = libraries
    (master / 'W-100 ABB CL-100R.pdf').unlink()
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    result = find_all_parts(
        bom,
        DEFAULT_SEARCH_ROOTS,
        cache_path=tmp_path / 'text.sqlite',
        directory=tmp_path / 'index',
    )
    assert [call.args[0] for call in scan.call_args_list] == [
        [str(phil)],
        [str(master)],
    ]
    assert text.call_count == 1
    no_web = Mock(
        side_effect=AssertionError(
            'Resolved parts must not reach public search'
        )
    )
    downloads = tmp_path / 'downloads'
    downloads.mkdir()
    (downloads / 'unused.pdf').write_bytes(b'not opened for resolved parts')
    downloaded = download_missing_pdfs(
        result,
        tmp_path / 'downloads',
        tmp_path / 'text.sqlite',
        search=no_web,
        fetch=no_web,
    )
    no_web.assert_not_called()
    assert downloaded['online_search']['cached_pdfs'] == 0
    assert downloaded['search_stages'][-1]['parts_searched'] == 0
    assert reference_choices(downloaded['records'][0])[0]['path'] == str(first)


@pytest.mark.parametrize(
    'fault',
    ['identity', 'changed', 'project', 'assembly', 'rejected', 'offline'],
)
def test_unqualified_or_unavailable_phil_reference_falls_back(
    libraries, tmp_path, fault
):
    bom, phil, master, first, _, scan, _ = libraries
    (master / 'W-100 ABB CL-100R.pdf').rename(
        master / 'ABB CL-100R fallback.pdf'
    )
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    if fault == 'changed':
        find_all_parts(
            bom,
            DEFAULT_SEARCH_ROOTS,
            cache_path=tmp_path / 'text.sqlite',
            directory=tmp_path / 'index',
        )
        scan.reset_mock()
        make_pdf(first, ['ABB CL-100G'])
    elif fault == 'identity':
        make_pdf(first, ['ABB CL-100G'])
    elif fault == 'project':
        make_pdf(first, ['ENGINEERING BILL OF MATERIAL\nABB CL-100R'])
    elif fault == 'assembly':
        make_pdf(first, ['ASSEMBLY NO: OTHER-200\nPARTS LIST\nABB CL-100R'])
    elif fault == 'offline':
        first.unlink()
        phil.rmdir()
    else:
        row = collect_parts(bom)['records'][0]
        row['candidates'] = [dict(path=str(first))]
        reject_bom_pdf(
            row,
            first,
            'Wrong revision',
            project_key=file_digest(bom),
            store=tmp_path / 'reviewed-pdfs.sqlite',
        )
    result = find_all_parts(
        bom,
        DEFAULT_SEARCH_ROOTS,
        cache_path=tmp_path / 'text.sqlite',
        directory=tmp_path / 'index',
    )
    assert len(scan.call_args_list) == 2
    assert reference_choices(result['records'][0])[0]['path'].startswith(
        str(master)
    )
    assert result['search_stages'][0]['parts_found'] == 0
    if fault == 'rejected':
        assert any(
            c.get('rejected') for c in result['records'][0]['candidates']
        )


def test_cancellation_between_stages_does_not_start_broad_master_search(
    libraries, tmp_path
):
    bom, phil, master, _, _, scan, text = libraries
    cancel = threading.Event()

    def progress(message):
        if (
            message.startswith("Phil's PDF folder:")
            and 'parts found' in message
        ):
            cancel.set()

    with pytest.raises(PdfExtractionCancelled):
        find_all_parts(
            bom,
            DEFAULT_SEARCH_ROOTS,
            cache_path=tmp_path / 'text.sqlite',
            directory=tmp_path / 'index',
            progress=progress,
            cancel=cancel,
        )
    assert [call.args[0] for call in scan.call_args_list] == [
        [str(phil)],
        [str(master)],
    ]
    assert text.call_count == 1


def test_bom_picker_uses_stages_instead_of_a_preliminary_broad_scan(
    libraries, tmp_path, monkeypatch
):
    bom, phil, master, first, second, scan, text = libraries
    monkeypatch.setattr(
        'comparison.bom_pdf_inventory.index_pdfs',
        Mock(side_effect=AssertionError('Broad scan must not run')),
    )
    result = build_bom_inventory(
        bom,
        DEFAULT_SEARCH_ROOTS,
        pdf_discovery_only=True,
        cache_path=tmp_path / 'text.sqlite',
        folder_index_directory=tmp_path / 'index',
    )
    assert [call.args[0] for call in scan.call_args_list] == [
        [str(phil)],
        [str(master)],
    ]
    assert [s['parts_searched'] for s in result['search_stages']] == [2, 2]
    assert reference_choices(result['items'][0])[0]['path'] == str(
        master / 'W-100 ABB CL-100R.pdf'
    )
    assert reference_choices(result['items'][1])[0]['path'] == str(second)
    assert len(result['items']) == 3
    searched = text.call_count
    report_result = find_all_parts(
        bom,
        DEFAULT_SEARCH_ROOTS,
        cache_path=tmp_path / 'text.sqlite',
        directory=tmp_path / 'index',
    )
    assert text.call_count == searched
    assert report_result['reused_lookups'] == 7


def test_staged_bom_search_preserves_and_checks_engineering_catalogue_links(
    libraries, tmp_path
):
    from comparison.drawing_catalogue import FIELDS, import_drawing_list

    bom, _, _, _, _, _, _ = libraries
    reference = tmp_path / 'unrecognizable.pdf'
    make_pdf(reference, ['ABB CL-300B\nDatasheet'])
    path = tmp_path / 'links.csv'
    with path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow(
            dict(
                part_number='W-300',
                manufacturer_info='ABB - CL-300B',
                path=str(reference),
                pages='1',
                revision='A',
                document_type='Part drawing',
                review_note='Engineering reference',
            )
        )
    store = tmp_path / 'reviewed-pdfs.sqlite'
    import_drawing_list(path, store, file_digest(bom))
    result = build_bom_inventory(
        bom,
        DEFAULT_SEARCH_ROOTS,
        pdf_discovery_only=True,
        cache_path=tmp_path / 'text.sqlite',
        folder_index_directory=tmp_path / 'index',
    )
    candidate = reference_choices(result['items'][2])[0]
    assert candidate['path'] == str(reference)
    assert candidate['identity_in_content'] is True
    assert candidate['catalogue_link']['revision'] == 'A'
    assert not result['items'][2]['confirmed_pdf']
    assert [s['parts_searched'] for s in result['search_stages']] == [2, 1]


def test_staged_rerun_keeps_the_users_reviewed_pdf_choice(libraries, tmp_path):
    from comparison.bom_pdf_inventory import add_pdf_candidate, confirm_bom_pdf

    bom, _, master, _, _, _, _ = libraries
    options = dict(
        pdf_discovery_only=True,
        cache_path=tmp_path / 'text.sqlite',
        folder_index_directory=tmp_path / 'index',
    )
    first = build_bom_inventory(bom, DEFAULT_SEARCH_ROOTS, **options)
    chosen = master / 'W-100 ABB CL-100R.pdf'
    add_pdf_candidate(first['items'][0], chosen, include_excluded=True)
    confirm_bom_pdf(
        first['items'][0], chosen, '1', 'User checked this revision'
    )
    second = build_bom_inventory(
        bom, DEFAULT_SEARCH_ROOTS, previous=first, **options
    )
    assert (
        second['items'][0]['confirmed_pdf']
        == first['items'][0]['confirmed_pdf']
    )
    assert any(
        c['path'] == str(chosen) for c in second['items'][0]['candidates']
    )


@pytest.mark.parametrize('kind', ['workflow', 'search'])
def test_workflow_uses_database_without_automatic_downloads(
    libraries, tmp_path, monkeypatch, kind
):
    bom, _, master, first, second, _, _ = libraries
    source = tmp_path / 'manufacturer.pdf'
    make_pdf(source, ['ABB CL-300B\nManufacturer datasheet'])
    raw = source.read_bytes()
    requests = []

    def search(query):
        requests.append(query)
        return ['https://manufacturer.example/CL-300B.pdf']

    monkeypatch.setattr(
        'all_parts_ui.default_index_directory', lambda: tmp_path / 'index'
    )
    monkeypatch.setattr(
        'all_parts_ui.download_missing_pdfs',
        lambda *a, **kw: download_missing_pdfs(
            *a, **kw, search=search, fetch=lambda url: (url, raw)
        ),
    )
    events = queue.Queue()
    AllPartsWindow._worker(
        kind,
        dict(
            bom_path=str(bom),
            roots=list(DEFAULT_SEARCH_ROOTS),
            material_input=None,
        ),
        events,
        threading.Event(),
    )
    message = list(events.queue)[-1]
    assert message[:2] == ('done', kind), list(events.queue)
    assert requests == []
    result = message[2]
    assert [s['parts_searched'] for s in result['search_stages']] == [2, 2]
    assert [s['parts_found'] for s in result['search_stages']] == [0, 1]
    assert reference_choices(result['records'][0])[0]['path'] == str(
        master / 'W-100 ABB CL-100R.pdf'
    )
    assert reference_choices(result['records'][1])[0]['path'] == str(second)
    assert len(result['records']) == 3
    if kind == 'workflow':
        with pymupdf.open(result['report_path']) as document:
            manifest = json.loads(document.embfile_get('PEC All Parts.json'))
            assert len(manifest['records']) == 3
            assert len(manifest['search_stages']) == 2


@pytest.mark.parametrize('dimensional', [False, True])
def test_standard_search_stops_after_both_libraries_even_with_a_saved_archive(
    libraries, tmp_path, monkeypatch, dimensional
):
    from input.pdf_folder_index import indexed_pdfs

    bom, phil, master, first, second, _, _ = libraries
    monkeypatch.setattr(
        'input.bom_lookup.DEFAULT_SEARCH_ROOTS', (str(phil), str(master))
    )
    archive = tmp_path / 'Shared Catalog Cuts'
    archive.mkdir()
    reference = archive / 'ABB CL-300B.pdf'
    make_pdf(
        reference,
        [
            'ABB CL-300B\n'
            + ('PANEL CUTOUT 22 mm' if dimensional else 'Datasheet')
        ],
    )
    make_pdf(
        archive / 'Inventory ABB CL-300B.pdf', ['STOCK INVENTORY\nABB CL-300B']
    )
    make_pdf(
        archive / 'Unrelated assembly ABB CL-300B.pdf',
        ['ASSEMBLY\nMODEL: CAB-1234\nPARTS LIST\nABB CL-300B'],
    )
    directory = tmp_path / 'index'
    for folders in ([phil], [master], [tmp_path]):
        indexed_pdfs(folders, directory)
    monkeypatch.setattr(
        'input.pdf_folder_index.index_pdfs',
        Mock(side_effect=AssertionError('Must reuse saved indexes')),
    )
    fallback = Mock(
        side_effect=AssertionError(
            'Do not search beyond the configured libraries'
        )
    )
    monkeypatch.setattr('input.pdf_folder_index.saved_library_pdfs', fallback)
    options = dict(cache_path=tmp_path / 'text.sqlite', directory=directory)
    for _ in range(2):
        result = find_all_parts(bom, [str(phil), str(master)], **options)
        assert [s['parts_searched'] for s in result['search_stages']] == [
            2,
            2,
        ]
        assert [s['name'] for s in result['search_stages']] == [
            "Phil's PDF folder",
            'Master File',
        ]
        assert [s['parts_found'] for s in result['search_stages']] == [
            0,
            1,
        ]
        assert reference_choices(result['records'][0])[0]['path'] == str(
            master / 'W-100 ABB CL-100R.pdf'
        )
        assert reference_choices(result['records'][1])[0]['path'] == str(second)
        assert not reference_choices(result['records'][2])
        assert set(result['report_roots']) == {str(phil), str(master)}
        target = tmp_path / 'two-library-report.pdf'
        export_parts_bundle(result, target)
        with pymupdf.open(target) as document:
            manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        assert not manifest['records'][2]['candidates']
    fallback.assert_not_called()


def test_custom_local_search_does_not_expand_into_saved_shared_library(
    tmp_path, monkeypatch
):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    root = tmp_path / 'Parts'
    root.mkdir()
    make_pdf(root / 'ABB CL-100R.pdf', ['ABB CL-100R\nPANEL CUTOUT 12 mm'])
    fallback = Mock(
        side_effect=AssertionError('Custom folder scope must be preserved')
    )
    monkeypatch.setattr('input.pdf_folder_index.saved_library_pdfs', fallback)
    find_all_parts(
        bom,
        [str(root)],
        cache_path=tmp_path / 'text.sqlite',
        directory=tmp_path / 'index',
    )
    fallback.assert_not_called()
