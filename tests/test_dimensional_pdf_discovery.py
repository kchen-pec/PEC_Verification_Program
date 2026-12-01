"""Part mentions in project documents cannot substitute for cutout references."""

from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import threading
import os

import pytest

from input.pdf_search import dimensional_pages, inspect_part_drawings
from input.pdf_dimensions import PdfExtractionCancelled
from comparison.bom_pdf_inventory import build_bom_inventory
from comparison.pdf_choices import visible_pdf_choices
from test_bom_pdf_inventory import make_bom, make_pdf


@pytest.mark.parametrize('name,pages,expected', [
    ('CL-100R Instruction Manual.pdf', ['ABB CL-100R\nWiring diagram information', 'PANEL CUTOUT\n22 mm'], [2]),
    ('CL-100R Mounting.pdf', ['.875 DIA.'], [1]),
    ('supplier.pdf', ['ABB CL-100R', 'MOUNTING DIMENSIONS\nAll dimensions in inches\n.875'], [2]),
    ('River Project Mounting.pdf', ['ABB CL-100R\nCUTOUT 22 mm'], []),
    ('River BOM.pdf', ['ABB CL-100R'], []),
    ('unnamed.pdf', ['ENGINEERING BILL OF MATERIALS\nABB CL-100R\nCUTOUT 22 mm'], []),
    ('unnamed.pdf', ['PANEL LAYOUT\nABB CL-100R\nCUTOUT 22 mm'], []),
    ('CL-100R.pdf', ['ABB CL-100R\nORDER QUANTITY 22'], []),
    ('CL-100R Manual.pdf', ['PANEL CUTOUT\nSee separate dimensional drawing'], []),
    ('CL-100R Manual.pdf', [''], []),
    ('HMI mounting.pdf', ['ABB HMI 4.3 inch touch screen\nFor panel cutout dimensions see drawing PP43-1.'], []),
    ('HMI Manual.pdf', ['DISPLAY SIZE 4.3 inches\nPANEL CUTOUT\nSee separate drawing'], []),
    ('ABB HMI Installation Wiring Diagram.pdf', ['ABB HMI\nPANEL CUTOUT 96 mm x 96 mm'], [1]),
    ('ABB HMI manual.pdf', ['Table of contents\nGeneral arrangement', 'PANEL CUTOUT 96 mm x 96 mm'], [2]),
    ('ABB HMI manual.pdf', ['Contents\nBILL OF MATERIALS\nPANEL LAYOUT', 'CUTOUT 96 mm'], [2]),
    ('River General Arrangement.pdf', ['CUTOUT 96 mm'], []),
    ('HMI manual.pdf', ['MOUNTING DIMENSIONS\n24 VDC\n7 inch touch screen'], []),
    ('HMI manual.pdf', ['PANEL CUTOUT 96 x 96 mm'], [1]),
    ('HMI manual.pdf', ['PANEL CUTOUT 96 X 96 mm'], [1]),
    ('HMI manual.pdf', ['PANEL CUTOUT 96 mm x 96'], [1]),
    ('HMI manual.pdf', ['PANEL CUTOUT 96 x 96'], []),
    ('HMI mounting.pdf', ['SCREEN SIZE\n4.3 inch\nPANEL CUTOUT\nSee separate drawing'], []),
    ('HMI manual.pdf', ['PANEL CUTOUT\nSee separate drawing\n4.3 inch'], []),
    ('HMI manual.pdf', ['7 inch touch screen\nPANEL CUTOUT 96 x 96 mm'], [1]),
    ('ABB HMI manual.pdf', ['Dimensions of the installation cutout for this Power Panel variant: 130.8 ±1 mm x 86.8 ±1 mm'], [1]),
    ('ABB HMI manual.pdf', ['Properties of the installation cutout\nMin. wall thickness\n2mm'], []),
    ('Trumeter datasheet.pdf', ['Panel Cutout Dimensions\n1.46\n(37.1)'], [1]),
    ('Trumeter datasheet.pdf', ['Panel Cutout Dimensions\n1.46\n(41.0)'], []),
    ('Supplier drawing.pdf', ['MOUNTING DIMENSIONS SCALE 1:2\nDimensions in inches'], []),
])
def test_document_type_and_actual_dimension_evidence(name, pages, expected):
    found, reason = dimensional_pages(Path(name), pages)
    assert found == expected
    assert bool(reason) == (not bool(expected))


@pytest.mark.parametrize('thread', ['M6', '1/4-20 UNC', '#10-32 UNF'])
def test_thread_callouts_do_not_crash_or_count_as_numeric_dimensions(
    tmp_path, thread
):
    path = tmp_path / 'Supplier mounting.pdf'
    pages = [f'MOUNTING DIMENSIONS\n{thread}']
    assert dimensional_pages(path, pages)[0] == []
    pages.append(f'MOUNTING DIMENSIONS\n{thread}\nCUTOUT 22 mm')
    assert dimensional_pages(path, pages)[0] == [2]
    make_pdf(path, pages)
    items = [{'candidates': [{'path': str(path)}]}]
    assert not inspect_part_drawings(items, tmp_path / 'cache.sqlite')
    assert items[0]['candidates'][0]['dimension_pages'] == [2]


def test_discovery_returns_manual_dimension_pages_and_hides_project_mentions(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    folder = tmp_path / 'library'
    folder.mkdir()
    manual = folder / 'ABB CL-100R Instruction Manual.pdf'
    project = folder / 'Other Project BOM.pdf'
    make_pdf(manual, ['ABB CL-100R Instructions', 'PANEL CUTOUT\n22 mm'])
    make_pdf(project, ['ENGINEERING BILL OF MATERIALS\nABB CL-100R\nCUTOUT 22 mm'])
    result = build_bom_inventory(bom, [folder], search_text=True, pdf_discovery_only=True, cache_path=tmp_path / 'cache.sqlite')
    item = result['items'][0]
    before = deepcopy(item['candidates'])
    choices = visible_pdf_choices(item['candidates'], show_more=True, part_drawings_only=True, bom=item['bom'])
    assert [c['path'] for _, c in choices] == [str(manual)]
    assert choices[0][1]['dimension_pages'] == [2]
    assert not choices[0][1]['dimensional_pdf']
    assert choices[0][1]['comparison_eligible'] is False
    assert any(c['path'] == str(project) for c in item['candidates'])
    assert item['candidates'] == before


def test_inspection_reuses_cache_but_rechecks_changed_sources(tmp_path):
    path = tmp_path / 'ABC mounting.pdf'
    make_pdf(path, ['CUTOUT 22 mm'])
    items = [{'candidates': [{'path': str(path)}]}]
    cache = tmp_path / 'cache.sqlite'
    assert not inspect_part_drawings(items, cache)
    with patch('pymupdf.open', side_effect=AssertionError('Cached PDF reopened')):
        assert not inspect_part_drawings(items, cache)
    make_pdf(path, ['BILL OF MATERIALS\nCUTOUT 22 mm'])
    assert not inspect_part_drawings(items, cache)
    assert not items[0]['candidates'][0]['dimensional_pdf']


def test_no_readable_dimension_means_missing_and_cancellation_is_preserved(tmp_path):
    path = tmp_path / 'ABC manual.pdf'
    make_pdf(path, ['ABC instructions without dimensions'])
    items = [{'candidates': [{'path': str(path), 'manual': True}]}]
    inspect_part_drawings(items, tmp_path / 'cache.sqlite')
    assert not visible_pdf_choices(items[0]['candidates'], part_drawings_only=True, pinned=[str(path)])
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        inspect_part_drawings(items, tmp_path / 'cache.sqlite', cancel=cancel)


def test_screening_detects_replaced_bytes_even_with_same_size_and_timestamp(tmp_path):
    path = tmp_path / 'HMI manual.pdf'
    make_pdf(path, ['CUTOUT 22 mm'])
    items = [{'candidates': [{'path': str(path)}]}]
    cache = tmp_path / 'cache.sqlite'
    assert not inspect_part_drawings(items, cache)
    candidate = items[0]['candidates'][0]
    digest = candidate['dimension_sha256']
    saved = path.stat()
    content = path.read_bytes()
    changed = content.replace(b'4355544f5554203232206d6d', b'53435245454e203433206d6d')
    assert changed != content and len(changed) == len(content)
    path.write_bytes(changed)
    os.utime(path, ns=(saved.st_atime_ns, saved.st_mtime_ns))
    assert not inspect_part_drawings(items, cache)
    assert candidate['dimension_sha256'] != digest
    assert not candidate['dimensional_pdf'] and not candidate['dimension_pages']
