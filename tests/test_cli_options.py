import json

from pipeline.cli import run
from tests.project_samples import write_bom


def test_detail_compare_mode_and_bom_find(tmp_path):
    panel = tmp_path / "panel.json"
    panel.write_text(json.dumps({"details": {"DETAIL A": {}}}))
    part = tmp_path / "part.json"
    part.write_text(
        json.dumps({"purpose": "part_measurements", "part_number": "P1"})
    )
    out = tmp_path / "compare.json"
    run(
        ["detail-compare", str(panel), str(part)]
        + ["--mode", "displayed_values", "--output", str(out)]
    )
    assert json.loads(out.read_text())["comparison_mode"] == "displayed_values"

    bom = tmp_path / "bom.pdf"
    write_bom(
        bom,
        [
            {
                "item": "1",
                "quantity": "1",
                "description": "PUSH BUTTON",
                "part_number": "73-253-913-001",
                "location": "01",
                "manufacturer_info": "ABB CP1-10G",
            }
        ],
    )
    library = tmp_path / "library"
    library.mkdir()
    (library / "73-253-913-001.pdf").write_bytes(bom.read_bytes())
    found = tmp_path / "found.json"
    run(
        ["bom-find", str(bom), "--folder", str(library), "--output", str(found)]
    )
    data = json.loads(found.read_text())
    assert data["pdf_count"] == 1
    assert "73-253-913-001.pdf" in json.dumps(data["rows"][0]["candidates"])
