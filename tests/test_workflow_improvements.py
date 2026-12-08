"""Identity boundaries and dimension evidence."""

import tkinter as tk
from pathlib import Path

from comparison.drawing_evidence import measurement_evidence
from comparison.pdf_choices import manufacturer_model_match
from drawing_evidence_ui import DrawingEvidencePane
from input.bom_lookup import candidate_matches
from input.pdf_search import _queries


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
