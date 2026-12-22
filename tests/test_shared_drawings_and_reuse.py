"""Shared drawings stay visible for review; one broken PDF does not undo saved lookups."""

from pathlib import Path

import pytest

from comparison.all_parts import (
    reference_candidates,
    report_reference,
    search_staged_references,
    settled_references,
)
from input.part_pdf_index import only_unusable_pdfs, unusable_pdf
from input.pdf_dimensions import file_digest
from input.pdf_search import shared_drawing_covers
from tests.test_bom_pdf_inventory import make_pdf

HEATER = '73-350-074 Rev 02 Heater Assembly.pdf'


def bom(part, manufacturer='', description='HEATER ASSEMBLY'):
    return dict(item=part, part_number=part, description=description,
                manufacturer_info=manufacturer, quantity='1', location='')


def search(tmp_path, folders, *rows):
    source = tmp_path / 'bom.pdf'
    if not source.exists():
        make_pdf(source, ['BOM'])
    records = [dict(id=str(i), origin='BOM', bom=row, candidates=[], source=str(source))
               for i, row in enumerate(rows)]
    result = dict(records=records, errors=[],
                  sources=[dict(path=str(source), sha256=file_digest(source))])
    search_staged_references(result, [str(f) for f in folders], bom_path=str(source),
                             cache_path=tmp_path / 'text.sqlite', directory=tmp_path / 'index')
    return result


@pytest.fixture
def library(tmp_path):
    folder = tmp_path / 'library'
    folder.mkdir()
    return folder


@pytest.mark.parametrize('name, covered', [
    ('73-350-074 Rev 02 Heater Assembly', True),
    ('73-350-074-02-01 Heater', True),
    ('73-350-074 851-859 Heater', True),
    ('73-350-074 801-809 Rev 02 Heater', False),
    ('73-350-074-855 Heater', False),
    ('73-350-0741 Heater', False),
])
def test_a_drawing_named_for_other_marks_does_not_cover_this_one(name, covered):
    assert shared_drawing_covers(name, '73-350-074-856') is covered


def test_shared_drawing_is_offered_for_review_never_as_a_match(tmp_path, library):
    make_pdf(library / HEATER, ['HEATER ASSEMBLY\nMARK 855 856\nPANEL CUTOUT 2.00 x 3.00 IN'])
    row = search(tmp_path, [library], bom('73-350-074-856'))['records'][0]
    (candidate,) = reference_candidates(row)
    assert candidate['identity_pages'] == [1]
    assert candidate['reference_only'] and candidate['comparison_eligible'] is False
    assert not candidate.get('identity_in_content')
    assert report_reference(row, [library])['path'] == candidate['path']


def test_scanned_series_sheet_is_offered_for_its_brand_only(tmp_path, library):
    make_pdf(library / 'Vulcan OS14.pdf', [''])
    rows = search(tmp_path, [library],
                  bom('W-653-400', 'VULCAN - OS1408-400B', 'STRIP HEATER'),
                  bom('W-653-401', 'CHROMALOX - OS1408-400B', 'STRIP HEATER'))['records']
    (candidate,) = reference_candidates(rows[0])
    assert candidate['family_reference'] and candidate['reference_only']
    assert not settled_references(rows[0])
    assert not reference_candidates(rows[1])


def test_better_drawings_replace_one_known_only_by_filename(tmp_path, library):
    second = tmp_path / 'master'
    second.mkdir()
    make_pdf(library / HEATER, [''])
    make_pdf(second / HEATER, ['HEATER ASSEMBLY\nMARK 855 856'])
    result = search(tmp_path, [library, second], bom('73-350-074-856'))
    assert [c['path'] for c in reference_candidates(result['records'][0])] == [str(second / HEATER)]
    make_pdf(library / '73-350-074-856 Heater.pdf', ['73-350-074-856 HEATER'])
    (tmp_path / 'fresh').mkdir()
    fresh = search(tmp_path / 'fresh', [library, second], bom('73-350-074-856'))
    assert [Path(c['path']).name for c in reference_candidates(fresh['records'][0])] == [
        '73-350-074-856 Heater.pdf']


def test_broken_pdf_does_not_stop_reuse(tmp_path, library):
    make_pdf(library / HEATER, ['HEATER ASSEMBLY\nMARK 855 856'])
    make_pdf(library / 'Sheet.pdf', ['ACME'])
    (library / 'Broken.pdf').write_bytes(b'')
    rows = [bom('W-111-222', 'ACME - ZX9981-A', 'RELAY'), bom('73-350-074-856')]
    first = search(tmp_path, [library], *rows)
    assert first['errors'] and not first['reused_lookups']
    again = search(tmp_path, [library], *rows)
    assert again['reused_lookups'] == 2 * len(rows)
    assert ([c['path'] for c in reference_candidates(again['records'][1])]
            == [c['path'] for c in reference_candidates(first['records'][1])]
            == [str(library / HEATER)])


def test_only_missing_or_broken_files_allow_saving(tmp_path):
    good, broken = tmp_path / 'good.pdf', tmp_path / 'broken.pdf'
    make_pdf(good, ['TEXT'])
    broken.write_bytes(b'')
    assert only_unusable_pdfs([])
    assert only_unusable_pdfs([f'{broken}: Cannot open empty file', f'{tmp_path / "gone.pdf"}: [Errno 2]'])
    assert not only_unusable_pdfs([f'{good}: [Errno 13] Permission denied'])
    assert not only_unusable_pdfs([f'{tmp_path / "offline" / "a.pdf"}: [Errno 2]'])
    assert not only_unusable_pdfs(['PDF text cache unavailable'])


def test_a_repaired_pdf_is_noticed_without_restarting(tmp_path):
    pdf = tmp_path / 'part.pdf'
    pdf.write_bytes(b'')
    assert unusable_pdf(str(pdf))
    make_pdf(pdf, ['PART'])
    assert not unusable_pdf(str(pdf))
