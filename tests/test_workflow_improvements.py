"""Identity boundaries, dimension evidence and cancellable background geometry."""

import threading
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

from comparison.drawing_evidence import measurement_evidence
from comparison.pdf_choices import manufacturer_model_match
from drawing_evidence_ui import DrawingEvidencePane
from input.bom_lookup import candidate_matches
from input.pdf_search import _queries
from nameplate_checks_ui import NameplateChecksFrame


def test_extended_supplier_variant_is_not_an_exact_identity():
    row = {'part_number': 'W-654-943', 'manufacturer_info': 'ABB - CL-100R'}
    wrong = Path('ABB CL-100R-X Mounting.pdf')
    exact = Path('ABB CL-100R Mounting.pdf')
    matches = candidate_matches(row, [wrong, exact])
    assert matches[0]['path'] == str(exact)
    assert all(c['score'] < 85 for c in matches if c['path'] == str(wrong))
    assert not manufacturer_model_match({'path': str(wrong)}, row)
    supplier = next(pattern for _, pattern, kind in _queries([{'bom': row}])[0][2] if kind == 'supplier')
    assert supplier.search('ABB CL-100R') and not supplier.search('ABB CL-100R-X')


def test_part_pdf_tab_uses_measurement_coordinates_and_source_hash():
    result = {'source_pdf': {'path': 'part.pdf', 'sha256': 'abc', 'pages': [2]},
              'measurements': [{'category': 'diameter', 'value': .22, 'unit': 'inch',
                                'source': {'page': 2, 'bbox': [1, 2, 3, 4], 'sha256': 'abc'}}]}
    entries = measurement_evidence(result)
    assert entries[0]['bbox'] == [1, 2, 3, 4] and entries[0]['page'] == 2
    root = tk.Tk()
    root.withdraw()
    try:
        pane = DrawingEvidencePane(root)
        pane.show_measurements(result)
        assert pane.panes['Part PDF']['entries'] == entries
        result['measurements'][0]['source']['sha256'] = 'changed'
        assert measurement_evidence(result) == []
    finally:
        root.destroy()


def test_background_geometry_keeps_ui_responsive_and_discards_canceled_work(tmp_path):
    root = tk.Tk()
    root.withdraw()
    started, release = threading.Event(), threading.Event()
    path = tmp_path / 'panel.dxf'
    path.write_text('dummy')
    def slow_extract(_):
        started.set()
        assert release.wait(5)
        return {'layouts': [], 'units': {'name': 'inch'}}
    try:
        frame = NameplateChecksFrame(root, panel_path=lambda: path)
        with patch('nameplate_checks_ui.extract_dxf', side_effect=slow_extract):
            frame.load_path_async(path)
            assert started.wait(2)
            ticks = []
            root.after(0, lambda: ticks.append(True))
            root.update()
            assert ticks and frame.drawing is None
            frame.cancel_loading()
            release.set()
            deadline = time.monotonic() + 2
            while frame._load_results.empty() and time.monotonic() < deadline:
                time.sleep(.01)
            deadline = time.monotonic() + 2
            while not frame._load_results.empty() and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            assert frame.drawing is None and frame.candidates == []
    finally:
        release.set()
        root.destroy()


def test_repeated_geometry_calculation_reuses_unit_specific_candidates():
    root = tk.Tk()
    root.withdraw()
    try:
        frame = NameplateChecksFrame(root, panel_path=lambda: 'panel.dxf')
        frame.drawing = {'layouts': [], 'units': {'name': 'inch'}}
        frame.path = 'panel.dxf'
        with patch('nameplate_checks_ui.find_nameplates', return_value=[]) as find:
            frame.calculate()
            frame.calculate()
            assert find.call_count == 1
            frame.units.set('mm')
            frame.calculate()
            assert find.call_count == 2
            frame.units.set('From DXF')
            frame.calculate()
            assert find.call_count == 2
    finally:
        root.destroy()


def test_nameplate_load_recovers_after_failed_file(tmp_path):
    import ezdxf
    source = tmp_path / 'plate.dxf'
    doc = ezdxf.new()
    doc.units = 1
    doc.modelspace().add_lwpolyline([(0, 0), (2, 0), (2, 1), (0, 1)], close=True)
    doc.saveas(source)
    root = tk.Tk()
    root.withdraw()
    try:
        frame = NameplateChecksFrame(root, panel_path=lambda: source)
        frame.load_path(source)
        assert frame.drawing is not None
        with patch('nameplate_checks_ui.messagebox.showerror'):
            frame.load_path(tmp_path / 'missing.dxf')
        assert frame.drawing is None
        frame.load_path(source)
        assert frame.drawing is not None and len(frame.candidates) == 1
    finally:
        root.destroy()
