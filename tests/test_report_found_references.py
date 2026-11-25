"""The report retains the pilot-light links already found in material rows."""

from copy import deepcopy
import json
from pathlib import Path

import pymupdf
import pytest

from comparison.all_parts import collect_parts, export_parts_bundle, import_parts_pdf
from comparison.report_verification import report_jobs
from input.pdf_dimensions import file_digest
from test_bom_pdf_inventory import make_bom, make_pdf
from test_all_parts_collection import pdf_link_uris


@pytest.fixture
def found_lights(tmp_path):
    bom, database = tmp_path / 'bom.pdf', tmp_path / 'database'
    database.mkdir()
    make_bom(
        bom, [('W-654-942', 'ABB - CL-100G'), ('W-654-943', 'ABB - CL-100R')]
    )
    reference = tmp_path / 'engineering-reference.pdf'
    make_pdf(
        reference,
        [
            'ABB CL-100G CL-100R',
            'Compact range DRILLING PLAN\nPANEL CUTOUT 22 mm',
        ],
    )
    result = collect_parts(bom)
    result['report_roots'] = [str(database)]
    for index, model in enumerate(('CL-100G', 'CL-100R')):
        material = deepcopy(result['records'][index])
        material.update(id=f'material-{index}', origin='Outline material list')
        material['bom']['manufacturer_info'] = f'ABB {model}'
        material['candidates'] = [
            dict(
                path=str(reference),
                content_path=str(reference),
                content_sha256=file_digest(reference),
                manual=True,
                part_document=True,
                dimensional_pdf=True,
                pages_hint=[1, 2],
                comparison_eligible=False,
                catalogue_link=dict(
                    part_number=material['bom']['part_number'],
                    manufacturer_info=f'ABB {model}',
                    path=str(reference),
                    pages=[1, 2],
                    review_note='Model page and drilling plan; needs review',
                ),
            )
        ]
        result['records'].append(material)
    return result, reference


@pytest.mark.parametrize('extension', ['pdf', 'zip'])
@pytest.mark.parametrize('source', ['material', 'outline'])
def test_found_material_references_survive_report_export_without_duplicate_rows(
    found_lights, tmp_path, extension, source
):
    import zipfile

    result, reference = found_lights
    if source == 'outline':
        result['outline_nodes'] = [
            dict(
                tag='NP7',
                candidates=[
                    dict(
                        bom=deepcopy(result['records'][index]['bom']),
                        material=dict(
                            manufacturer_info=result['records'][index + 2][
                                'bom'
                            ]['manufacturer_info']
                        ),
                        pdf_candidates=deepcopy(
                            result['records'][index + 2]['candidates']
                        ),
                    )
                    for index in range(2)
                ],
            )
        ]
        result['records'] = result['records'][:2]
    before = deepcopy(result)
    target = tmp_path / f'report.{extension}'
    export_parts_bundle(result, target)
    assert result == before
    if extension == 'zip':
        with zipfile.ZipFile(target) as bundle:
            manifest = json.loads(bundle.read('manifest.json'))
            raw = bundle.read('All Parts.pdf')
            assert (
                len(
                    [
                        name
                        for name in bundle.namelist()
                        if name.startswith('PDFs/')
                    ]
                )
                == 1
            )
    else:
        raw = target.read_bytes()
        with pymupdf.open(target) as doc:
            manifest = json.loads(doc.embfile_get('PEC All Parts.json'))
    assert len(manifest['records']) == 2
    for record in manifest['records']:
        assert record['origin'] == 'BOM'
        candidate = record['candidates'][0]
        assert candidate['pages_hint'] == [1, 2]
        assert candidate['report_reference_only']
        assert candidate['dimensional_pdf']
        assert (
            not candidate['comparison_eligible'] and not candidate['verified']
        )
    with pymupdf.open(stream=raw, filetype='pdf') as doc:
        text = ' '.join(page.get_text() for page in doc)
        assert text.count('PDF available') >= 2
        assert 'CL-100G' in text and 'CL-100R' in text
        assert 'Needs review' in text
        if extension == 'pdf':
            assert reference.as_uri() + '#page=1' in {
                uri for page in doc for uri in pdf_link_uris(doc, page)
            }
    if extension == 'pdf':
        imported = import_parts_pdf(target, tmp_path / 'import')
        assert all(r['candidates'] for r in imported['records'])
        jobs = report_jobs(target, tmp_path / 'verify')
        assert len(jobs) == 2
        for job in jobs:
            assert not job.get('error')
            assert job['path'] == str(reference)
            assert job['spec']['pages'] == [1, 2]
            assert job['report_row']['reference_review_required']


@pytest.mark.parametrize(
    'fault',
    ['different_part', 'different_model', 'rejected', 'unlinked', 'downloads'],
)
def test_unrelated_or_rejected_material_references_do_not_leak_into_report(
    found_lights, tmp_path, fault
):
    result, reference = found_lights
    material = result['records'][2]
    candidate = material['candidates'][0]
    if fault == 'different_part':
        material['bom']['part_number'] = 'W-654-9420'
    elif fault == 'different_model':
        material['bom']['manufacturer_info'] = 'ABB CL-100G2'
    elif fault == 'rejected':
        result['records'][0]['candidates'] = [dict(candidate, rejected=True)]
    elif fault == 'unlinked':
        candidate.pop('catalogue_link')
    else:
        folder = tmp_path / 'Downloads'
        folder.mkdir()
        copied = folder / reference.name
        copied.write_bytes(reference.read_bytes())
        candidate.update(path=str(copied), content_path=str(copied))
        candidate['catalogue_link']['path'] = str(copied)
    target = tmp_path / 'filtered.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as doc:
        manifest = json.loads(doc.embfile_get('PEC All Parts.json'))
    assert manifest['records'][0]['candidates'] == []
    assert manifest['records'][1]['candidates']


def test_explicit_link_survives_unrelated_page_diagnostic_as_unapproved_reference(
    found_lights, tmp_path
):
    result, reference = found_lights
    for row in result['records'][2:]:
        row['candidates'][0].update(
            content_sha256=None,
            part_document=False,
            identity_in_content=False,
            dimensional_pdf=False,
            drawing_rejection='Unable to read part drawing: PDF page 2 needs review: JPX image diagnostic',
        )
    target = tmp_path / 'diagnostic.pdf'
    export_parts_bundle(result, target)
    with pymupdf.open(target) as doc:
        manifest = json.loads(doc.embfile_get('PEC All Parts.json'))
    for row in manifest['records']:
        candidate = row['candidates'][0]
        assert candidate['content_sha256'] == file_digest(reference)
        assert candidate['pages_hint'] == [1, 2]
        assert candidate['drawing_rejection'].startswith('Unable to read')
        assert candidate['dimension_review_required']
        assert (
            not candidate['verified'] and not candidate['comparison_eligible']
        )


def test_changed_link_cannot_overwrite_a_completed_report(
    found_lights, tmp_path
):
    result, reference = found_lights
    target = tmp_path / 'report.pdf'
    export_parts_bundle(result, target)
    previous = target.read_bytes()
    reference.write_bytes(reference.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='Linked PDF changed'):
        export_parts_bundle(result, target)
    assert target.read_bytes() == previous


def test_export_cannot_overwrite_a_reference_inherited_from_outline(
    found_lights,
):
    result, reference = found_lights
    material = result['records'][2]
    result['outline_nodes'] = [
        dict(
            tag='NP7',
            candidates=[
                dict(
                    bom=deepcopy(result['records'][0]['bom']),
                    material=dict(
                        manufacturer_info=material['bom']['manufacturer_info']
                    ),
                    pdf_candidates=deepcopy(material['candidates']),
                )
            ],
        )
    ]
    result['records'] = result['records'][:2]
    original = reference.read_bytes()
    with pytest.raises(
        ValueError, match='separate from the source and reference PDFs'
    ):
        export_parts_bundle(result, reference)
    assert reference.read_bytes() == original


def test_cancel_during_inherited_link_validation_preserves_previous_report(
    found_lights, tmp_path, monkeypatch
):
    import threading
    from input.pdf_dimensions import PdfExtractionCancelled

    result, reference = found_lights
    cancel = threading.Event()
    target = tmp_path / 'previous.pdf'
    target.write_bytes(b'previous report')
    original = file_digest

    def digest(path):
        value = original(path)
        if Path(path) == reference:
            cancel.set()
        return value

    monkeypatch.setattr('comparison.all_parts.file_digest', digest)
    with pytest.raises(PdfExtractionCancelled):
        export_parts_bundle(result, target, cancel=cancel)
    assert target.read_bytes() == b'previous report'
