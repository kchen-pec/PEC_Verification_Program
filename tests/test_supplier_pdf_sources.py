"""Supplier lookup stays unapproved; workflow reports use database drawings."""

from copy import deepcopy
import json
import os
from pathlib import Path
import queue
import threading

import pymupdf
import pytest

from all_parts_ui import AllPartsWindow
from comparison.all_parts import availability, collect_parts, find_all_parts
from comparison.all_parts_online import download_missing_pdfs, public_model_query
from comparison.pdf_choices import manufacturer_model_match
from input.bom_lookup import candidate_matches, supplier_identities
from input.part_pdf_sources import MANUFACTURER_PDFS
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from input.pdf_search import search_pdf_text
from test_bom_pdf_inventory import make_bom, make_pdf


def test_supplier_alias_keeps_original_code_and_finds_filename_and_cached_text(
    tmp_path,
):
    supplier = 'DIGIKEY - 839-1242-ND'
    assert supplier_identities(supplier) == [
        ('DIGIKEY', '839-1242-ND'),
        ('TENSILITY', '10-01776'),
    ]
    assert supplier_identities('Other - 839-1242-ND') == [
        ('Other', '839-1242-ND')
    ]
    assert (
        public_model_query(dict(manufacturer_info=supplier))
        == 'TENSILITY "10-01776" datasheet PDF'
    )
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    library.mkdir()
    make_bom(bom, [('W-100', supplier)])
    row = collect_parts(bom)['records'][0]['bom']
    named, unnamed, wrong = [
        library / n
        for n in [
            'Tensility 10-01776.pdf',
            '198234.pdf',
            'Tensility 10-017760.pdf',
        ]
    ]
    for path in [named, unnamed, wrong]:
        make_pdf(
            path,
            ['TENSILITY ' + ('10-017760' if path == wrong else '10-01776')],
        )
    matches = candidate_matches(row, [named, wrong])
    assert [c['path'] for c in matches] == [str(named)]
    assert matches[0]['supplier_alias']['ordered'] == supplier
    assert manufacturer_model_match(matches[0], row)
    cache = tmp_path / 'text.sqlite'
    assert not search_pdf_text([dict(bom=row, candidates=[])], [unnamed], cache)
    result = find_all_parts(
        bom, [library], cache_path=cache, directory=tmp_path / 'index'
    )
    record = result['records'][0]
    assert record['bom']['manufacturer_info'] == supplier
    assert {c['path'] for c in record['candidates']} == {
        str(named),
        str(unnamed),
    }
    assert all(not c.get('verified') for c in record['candidates'])


@pytest.mark.parametrize(
    'key,brand,model',
    [
        (('EATON', '3056324'), 'EATON', '30-5632-4'),
        (('RSPRO', '1242521'), 'RSPRO', '124-2521'),
        (('SIEMENS', '6EP13232BA00'), 'SIEMENS', '6EP1323-2BA00'),
        (('PHOENIXCONTACT', '3022276'), 'PHOENIX CONTACT', '3022276'),
        (('SIEMENS', '5SY73037'), 'SIEMENS', '5SY7303-7'),
        (('TENSILITY', '1001776'), 'DIGIKEY', '839-1242-ND'),
    ],
)
def test_known_sources_are_checked_and_reused_without_another_web_search(
    tmp_path, key, brand, model
):
    bom, source = tmp_path / 'bom.pdf', tmp_path / 'source.pdf'
    make_bom(bom, [('W-100', f'{brand} - {model}')])
    canonical_brand, canonical_model = supplier_identities(
        f'{brand} - {model}'
    )[-1]
    make_pdf(
        source, [f'{canonical_brand} {canonical_model}\nManufacturer datasheet']
    )
    with pymupdf.open(source) as document:
        raw = document.tobytes(expand=255)
    original = collect_parts(bom)
    before = deepcopy(original)
    calls = []

    def fetch(url):
        calls.append(url)
        return url, raw

    def no_search(_):
        pytest.fail('Known or locally cached PDFs should avoid a web search')

    options = dict(
        directory=tmp_path / 'downloads', cache_path=tmp_path / 'text.sqlite'
    )
    updated = download_missing_pdfs(
        original, **options, search=no_search, fetch=fetch
    )
    assert calls == [MANUFACTURER_PDFS[key]]
    assert availability(updated['records'][0]) == 'PDF available'
    assert updated['online_search']['downloaded'] == 1
    candidate = updated['records'][0]['candidates'][0]
    assert candidate['verified'] is False
    assert candidate['source_url'] == MANUFACTURER_PDFS[key]
    assert not candidate['project_document']
    assert original == before
    calls.clear()
    repeated = download_missing_pdfs(
        original, **options, search=no_search, fetch=fetch
    )
    assert calls == []
    assert availability(repeated['records'][0]) == 'PDF available'
    assert repeated['online_search']['downloaded'] == 0
    cached = Path(candidate['path'])
    saved = cached.stat()
    content = cached.read_bytes()
    changed_content = content.replace(
        canonical_model.encode(),
        (canonical_model[:-1] + 'Z').encode(),
    ).replace(
        canonical_model.encode().hex().encode(),
        (canonical_model[:-1] + 'Z').encode().hex().encode(),
    )
    assert changed_content != content and len(changed_content) == len(content)
    cached.write_bytes(changed_content)
    os.utime(cached, ns=(saved.st_atime_ns, saved.st_mtime_ns))
    changed = download_missing_pdfs(
        original,
        **options,
        search=lambda _: [],
        fetch=lambda url: (url, b'not PDF'),
    )
    assert availability(changed['records'][0]) == 'No PDF found'


@pytest.mark.parametrize(
    'bad', ['wrong model', 'ENGINEERING BILL OF MATERIAL\nEATON 30-5632-4']
)
def test_invalid_known_source_falls_back_to_search_without_counting_it(
    tmp_path, bad
):
    bom, source = tmp_path / 'bom.pdf', tmp_path / 'source.pdf'
    make_bom(bom, [('W-100', 'EATON - 30-5632-4')])
    make_pdf(source, [bad])
    calls = []
    result = download_missing_pdfs(
        collect_parts(bom),
        tmp_path / 'downloads',
        tmp_path / 'text.sqlite',
        fetch=lambda url: (url, source.read_bytes()),
        search=lambda query: calls.append(query) or [],
    )
    assert calls == ['EATON "30-5632-4" datasheet PDF']
    assert availability(result['records'][0]) == 'No PDF found'


@pytest.mark.parametrize('cancelled', [False, True])
def test_workflow_uses_database_results_and_honors_cancellation(
    tmp_path, monkeypatch, cancelled
):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'ABB CL-100R.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    make_pdf(reference, ['ABB CL-100R\nPANEL CUTOUT 12 mm'])
    result = collect_parts(bom)
    result['report_roots'] = [str(tmp_path)]
    monkeypatch.setattr(
        'all_parts_ui.default_index_directory', lambda: tmp_path / 'index'
    )
    called = []

    def search(**kw):
        called.append('database')
        if cancelled:
            raise PdfExtractionCancelled('Canceled database lookup')
        found = deepcopy(result)
        found['records'][0]['candidates'] = [
            dict(
                path=str(reference),
                content_sha256=file_digest(reference),
                part_document=True,
                project_document=False,
                verified=False,
            )
        ]
        return found

    monkeypatch.setattr('all_parts_ui.find_all_parts', search)
    monkeypatch.setattr(
        'all_parts_ui.download_missing_pdfs',
        lambda *a, **kw: pytest.fail(
            'Database reports must not download public PDFs'
        ),
    )
    events = queue.Queue()
    AllPartsWindow._worker(
        'workflow',
        dict(bom_path=str(bom), roots=[], material_input=None),
        events,
        threading.Event(),
    )
    messages = list(events.queue)
    assert called == ['database']
    if cancelled:
        assert messages[-1] == ('canceled',)
        assert not list(tmp_path.rglob('All Parts.pdf'))
    else:
        assert messages[-1][0:2] == ('done', 'workflow'), messages
        report = messages[-1][2]['report_path']
        with pymupdf.open(report) as document:
            manifest = json.loads(document.embfile_get('PEC All Parts.json'))
            assert manifest['records'][0]['candidates'][0]['path'] == str(
                reference
            )


def test_local_workflow_does_not_depend_on_public_search(tmp_path, monkeypatch):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    monkeypatch.setattr(
        'all_parts_ui.default_index_directory', lambda: tmp_path / 'index'
    )
    monkeypatch.setattr(
        'all_parts_ui.find_all_parts', lambda **kw: collect_parts(bom)
    )

    monkeypatch.setattr(
        'all_parts_ui.download_missing_pdfs',
        lambda *a, **kw: pytest.fail(
            'Database reports must not download public PDFs'
        ),
    )
    events = queue.Queue()
    AllPartsWindow._worker(
        'workflow',
        dict(bom_path=str(bom), roots=[], material_input=None),
        events,
        threading.Event(),
    )
    message = list(events.queue)[-1]
    assert message[0:2] == ('done', 'workflow'), list(events.queue)
    assert not message[2]['errors']
    assert all(not row['candidates'] for row in message[2]['records'])
    assert Path(message[2]['report_path']).is_file()


def test_online_search_keeps_saved_pdf_rejections(tmp_path):
    from comparison.pdf_match_memory import review_identity

    pdf = tmp_path / 'a.pdf'
    make_pdf(pdf, ['TERMINAL 123'])
    bom_file = tmp_path / 'bom.pdf'
    bom_file.write_bytes(b'bom')
    bom = {'part_number': '123', 'description': 'TERMINAL', 'manufacturer_info': ''}
    review = dict(status='rejected', path=str(pdf), model='', revision='',
                  review_note='wrong part', checked_at='2026-01-01T00:00:00+00:00',
                  part_identity=review_identity(bom, file_digest(bom_file)),
                  sha256=file_digest(pdf), pages=[1])
    result = {'records': [{'id': '1', 'origin': 'BOM', 'bom': bom, 'pdf_reviews': [review],
                           'candidates': [dict(path=str(pdf), rejected=True, pdf_review=review,
                                               part_document=True)]}],
              'errors': [], 'sources': []}
    updated = download_missing_pdfs(result, tmp_path / 'dl', tmp_path / 'text.sqlite',
                                    search=lambda query: [], bom_path=bom_file)
    record = updated['records'][0]
    assert record['candidates'][0]['rejected'] and record['pdf_reviews']


def test_stock_numbers_never_reach_a_search_engine():
    from comparison.pdf_shortlist import drawing_rank  # noqa: F401  (import check)
    from input.bom_lookup import is_stock_number

    for model in ('PEC W12345', 'PEC W-123', 'PEC 73 1234', 'PEC 73-154-221'):
        assert public_model_query({'manufacturer_info': model}) is None
    assert [is_stock_number(v) for v in ('PWR-24V', 'SW-100', 'W12345')] == [False, False, True]
