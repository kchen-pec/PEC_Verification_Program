"""One damaged file is reported; it never aborts the run or hides the others."""

import pymupdf
import pytest

from comparison.all_parts import collect_parts, find_all_parts
from comparison.report_verification import is_parts_report
from input.dxf import extract_dxf
from input.part import extract_part
from input.pdf_search import read_mounting_drawing
from test_bom_pdf_inventory import make_bom, make_pdf


def damaged_pdf(path):
    """Opens, then fails inside PyMuPDF: the page tree contains itself."""
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), 'ABB CL-100R')
        catalog = document.pdf_catalog()
        pages = document.xref_get_key(catalog, 'Pages')[1].split()[0]
        document.xref_set_key(int(pages), 'Kids', f'[{pages} 0 R]')
        document.save(path)
    return path


def test_a_damaged_pdf_raises_an_error_the_app_handles(tmp_path):
    path = damaged_pdf(tmp_path / 'broken.pdf')
    with pytest.raises((OSError, ValueError, RuntimeError)):
        extract_part(path, 'W-100', ocr_mode='never')
    assert is_parts_report(path) is False


def test_a_damaged_pdf_is_unsure_about_dimensions(tmp_path):
    assert read_mounting_drawing(damaged_pdf(tmp_path / 'b.pdf')) is None


def test_one_damaged_pdf_does_not_abort_a_folder_search(tmp_path):
    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    library.mkdir()
    damaged_pdf(library / 'W-100 broken.pdf')
    make_pdf(library / 'W-100 good.pdf', ['ABB CL-100R\n.875 DIA.\nCUTOUT'])
    result = find_all_parts(
        bom,
        [library],
        cache_path=tmp_path / 'cache.sqlite',
        directory=tmp_path / 'index',
        refresh=True,
    )
    names = [c['path'] for c in result['records'][0]['candidates']]
    assert any(name.endswith('W-100 good.pdf') for name in names)
    assert any('broken' in str(error) for error in result['errors'])


@pytest.mark.parametrize(
    'content',
    [
        b'',
        b'hello\n',
        b'0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\nnan\n0\nENDSEC\n0\nEOF\n',
        b'0\nSECTION\n2\nENTITIES\n0\nLINE\n10\n',
    ],
)
def test_a_damaged_dxf_is_a_readable_error_or_a_drawing(tmp_path, content):
    path = tmp_path / 'panel.dxf'
    path.write_bytes(content)
    try:
        extract_dxf(path)
    except ValueError as error:
        assert 'panel.dxf' in str(error)


def test_any_failure_inside_the_dxf_library_names_the_file(tmp_path, monkeypatch):
    import ezdxf

    def broken(*args, **kwargs):
        raise KeyError('UiS')

    monkeypatch.setattr(ezdxf, 'readfile', broken)
    path = tmp_path / 'panel.dxf'
    path.write_bytes(b'0\nEOF\n')
    with pytest.raises(ValueError, match='panel.dxf'):
        extract_dxf(path)


def test_app_code_reads_pdfs_through_reading_pdf():
    """pymupdf.open() with no argument makes a new PDF and is fine."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    skipped = {'tests', 'venv', 'build', 'dist', 'packaging', 'artifacts'}
    direct = [
        str(path.relative_to(root))
        for path in root.rglob('*.py')
        if not {*path.relative_to(root).parts[:-1]} & skipped
        and not path.relative_to(root).parts[0].startswith('.')
        and path.name not in ('pdf_open.py', 'release_smoke.py')
        and re.search(
            r'\bpymupdf\.open\((?!\))', path.read_text(encoding='utf-8')
        )
    ]
    assert not direct


def test_a_damaged_pdf_preview_raises_an_error_the_app_handles(tmp_path):
    from rendering.drawing import render_drawing_png

    with pytest.raises((OSError, ValueError, RuntimeError)):
        render_drawing_png(damaged_pdf(tmp_path / 'b.pdf'))


@pytest.mark.parametrize(
    'change',
    [
        lambda p: p.update(part_pdf_index=None),
        lambda p: p.update(lookup_coverage=None),
        lambda p: p.update(drawing_catalogue=None),
        lambda p: p.update(search_coverage='x'),
        lambda p: p['items'][0]['candidates'][0].update(score=None),
        lambda p: p['items'][0]['candidates'][0].update(pdf_review=None),
    ],
)
def test_a_malformed_saved_project_is_refused_before_it_loads(tmp_path, change):
    from comparison.bom_pdf_inventory import (
        build_bom_inventory,
        validate_inventory,
    )

    make_bom(tmp_path / 'bom.pdf', [('W-100', 'ABB - CL-100R')])
    make_pdf(tmp_path / 'ABB CL-100R.pdf', ['ABB CL-100R\n.875 DIA.'])
    project = build_bom_inventory(
        tmp_path / 'bom.pdf',
        [tmp_path],
        cache_path=tmp_path / 'c.sqlite',
        pdf_discovery_only=True,
    )
    validate_inventory(project)
    change(project)
    with pytest.raises(ValueError):
        validate_inventory(project)


def test_a_rebuild_from_a_saved_project_keeps_a_replaced_plate(tmp_path):
    """A spec replaced by a plain plate drawing is checked again, not skipped."""
    from comparison.report_verification import report_jobs
    from comparison.all_parts import export_parts_bundle
    from comparison.bom_pdf_inventory import build_bom_inventory
    from input.pdf_search import inspect_part_drawings

    bom, library = tmp_path / 'bom.pdf', tmp_path / 'library'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    library.mkdir()
    plate = library / 'W-100 rev A.pdf'
    make_pdf(plate, ['ABB CL-100R\nGENERAL SPECIFICATION'])
    cache = tmp_path / 'cache.sqlite'
    project = build_bom_inventory(
        bom, [library], cache_path=cache, pdf_discovery_only=True
    )
    make_pdf(plate, ['ABB CL-100R\n4.00\n2.50\nACME PLATE'])
    make_pdf(
        library / 'W-100 sheet.pdf',
        ['ABB CL-100R\nALL DIMENSIONS IN INCHES\n.875 DIA.\nCUTOUT'],
    )
    inspect_part_drawings(project['items'], cache)  # what Load runs
    result = find_all_parts(
        bom,
        [library],
        project=project,
        cache_path=cache,
        directory=tmp_path / 'index',
        refresh=True,
    )
    export_parts_bundle(result, tmp_path / 'report.pdf')
    jobs = report_jobs(tmp_path / 'report.pdf', tmp_path / 'imported')
    assert any(job['path'].endswith(plate.name) for job in jobs)
