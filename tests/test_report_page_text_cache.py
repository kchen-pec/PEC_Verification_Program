"""Export shares validated text, never candidate page selections or approvals."""

from copy import deepcopy
import json
import threading
import zipfile

import pymupdf
import pytest

from comparison import all_parts
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from test_bom_pdf_inventory import make_bom, make_pdf


@pytest.mark.parametrize('extension', ['pdf', 'zip'])
def test_export_reads_shared_text_once_and_keeps_each_page_scope(tmp_path, monkeypatch, extension):
    bom, pdf, copy = (tmp_path / name for name in ('bom.pdf', 'catalogue.pdf', 'copy.pdf'))
    make_bom(bom)
    make_pdf(pdf, ['E10 Series, Toggle Switches\nE10T106AS',
                   'E10 Series, Dimensions\nPANEL CUTOUT 22 mm',
                   'E29 Series, Toggle Switches\nE29T106AS',
                   'E29 Series, Dimensions\nPANEL CUTOUT 30 mm'])
    copy.write_bytes(pdf.read_bytes())
    result = all_parts.collect_parts(bom)
    template = result['records'][0]
    result['records'] = []
    result['report_roots'] = [str(tmp_path)]
    for index, (path, page, review) in enumerate([
        (pdf, 1, {}), (copy, 3, {}), (pdf, 4, {'manual': True}),
        (copy, 2, {'pdf_review': {'status': 'approved'}}),
    ]):
        row = deepcopy(template)
        row.update(id=str(index), candidates=[dict(
            path=str(path), content_sha256=file_digest(path), part_document=True,
            identity_in_content=True, content_identifiers=[row['bom']['part_number']],
            pages_hint=[page], comparison_eligible=False, **review)])
        result['records'].append(row)
    before = deepcopy(result)
    read, evidence = pymupdf.Page.get_text, all_parts._report_page_evidence
    reading_evidence, reads = False, []

    def counted(page, *args, **kwargs):
        if reading_evidence:
            reads.append(page.number)
        return read(page, *args, **kwargs)

    def refresh(candidate, **kwargs):
        nonlocal reading_evidence
        reading_evidence = True
        try:
            return evidence(candidate, **kwargs)
        finally:
            reading_evidence = False

    monkeypatch.setattr(pymupdf.Page, 'get_text', counted)
    monkeypatch.setattr(all_parts, '_report_page_evidence', refresh)
    target = tmp_path / f'report.{extension}'
    for export in range(2):
        all_parts.export_parts_bundle(result, target)
        assert len(reads) == 4 * (export + 1)  # Cache lasts for this export only.
    if extension == 'pdf':
        with pymupdf.open(target) as document:
            manifest = json.loads(document.embfile_get('PEC All Parts.json'))
    else:
        with zipfile.ZipFile(target) as bundle:
            manifest = json.loads(bundle.read('manifest.json'))
    candidates = [row['candidates'][0] for row in manifest['records']]
    assert [c['pages_hint'] for c in candidates] == [[1, 2], [3, 4], [4], [2]]
    assert all(not c['comparison_eligible'] for c in candidates)
    assert result == before


@pytest.mark.parametrize('change', ['before_reuse', 'during_read', 'cancel'])
def test_changed_or_cancelled_pdf_cannot_supply_cached_text(tmp_path, monkeypatch, change):
    pdf = tmp_path / 'part.pdf'
    make_pdf(pdf, ['PANEL CUTOUT 22 mm', 'Instructions'])
    candidate = dict(path=str(pdf), content_sha256=file_digest(pdf), pages_hint=[1])
    cache, cancel = {}, threading.Event()
    if change == 'before_reuse':
        all_parts._report_page_evidence(candidate, page_text_cache=cache)
        pdf.write_bytes(pdf.read_bytes() + b'\nchanged')
    else:
        read = pymupdf.Page.get_text

        def changed(page, *args, **kwargs):
            text = read(page, *args, **kwargs)
            if change == 'cancel':
                cancel.set()
            else:
                with pdf.open('ab') as stream:
                    stream.write(b'\nchanged')
            return text

        monkeypatch.setattr(pymupdf.Page, 'get_text', changed)
    error = PdfExtractionCancelled if change == 'cancel' else ValueError
    with pytest.raises(error):
        all_parts._report_page_evidence(candidate, page_text_cache=cache, cancel=cancel)
    if change != 'before_reuse':
        assert cache == {}
