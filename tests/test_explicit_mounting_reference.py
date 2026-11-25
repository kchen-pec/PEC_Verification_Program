from copy import deepcopy

import pytest

from comparison.all_parts import _inherit_report_references, report_reference
from input.pdf_dimensions import file_digest
from test_bom_pdf_inventory import make_pdf


@pytest.mark.parametrize('part_number,manufacturer', [
    ('PART-100', 'ACME - CONTROL100'),
    ('DEVICE-200', 'EXAMPLE - SWITCH200'),
])
def test_explicit_download_drawing_beats_specification_and_revalidates(tmp_path, part_number, manufacturer):
    master, downloads = tmp_path / 'Master', tmp_path / 'Downloads'
    master.mkdir()
    downloads.mkdir()
    spec, drawing = master / 'specification.pdf', downloads / 'mounting.pdf'
    make_pdf(spec, [manufacturer + ' product specifications'])
    make_pdf(drawing, [manufacturer + ' Dimensions\nALL DIMENSIONS IN INCHES\n1.00 DIA.'])
    bom = dict(part_number=part_number, manufacturer_info=manufacturer)
    row = dict(id='1', origin='BOM', bom=bom, candidates=[dict(
        path=str(spec), manual=True, part_document=True, content_sha256=file_digest(spec))],
        catalogue_links=[dict(bom, path=str(drawing), pages=[1],
                             review_note='User selected mounting drawing')])
    manifest = dict(records=[row])
    _inherit_report_references(manifest)
    selected = report_reference(row, [master])
    assert selected['path'] == str(drawing)
    assert selected['dimensional_pdf']
    assert selected['comparison_eligible'] is False
    assert selected['verified'] is False
    drawing.write_bytes(b'changed')
    with pytest.raises(ValueError, match='changed'):
        report_reference(row, [master])


def test_unlinked_download_is_not_an_automatic_report_reference(tmp_path):
    path = tmp_path / 'mounting.pdf'
    make_pdf(path, ['Dimensions 1.00 DIA.'])
    row = dict(id='1', bom={}, candidates=[dict(path=str(path), manual=True,
               part_document=True, content_sha256=file_digest(path))])
    assert report_reference(deepcopy(row), []) is None
