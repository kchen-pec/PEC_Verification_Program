import json

import pymupdf
import pytest

from input.part import load_part_json
from input.pdf_dimensions import extract_pdf_dimensions
from pipeline.cli import run


def write_pdf(path, text):
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), text)
        document.save(path)


def test_review_is_refused_after_its_pdf_is_replaced(tmp_path):
    pdf = tmp_path / "part.pdf"
    write_pdf(pdf, "CUTOUT 5.47 in")
    extraction = extract_pdf_dimensions(
        pdf, "P1", ocr_mode="never", cache_dir=tmp_path / "cache"
    )
    review = {k: extraction[k] for k in ("extraction_id", "selected_pages")}
    review.update(
        sha256=extraction["source"]["sha256"],
        decisions={},
        extraction=extraction,
    )
    decisions = tmp_path / "review.json"
    decisions.write_text(json.dumps(review))
    reviewed = tmp_path / "reviewed.json"
    reviewed.write_text(json.dumps(load_part_json(decisions)))
    panel = tmp_path / "panel.json"
    panel.write_text(json.dumps({"details": {"DETAIL A": {}}}))

    write_pdf(pdf, "CUTOUT 9.99 in")
    for source in (decisions, reviewed):
        with pytest.raises(ValueError, match="PDF changed"):
            load_part_json(source)
    with pytest.raises(SystemExit):
        run(
            ["detail-compare", str(panel), str(reviewed)]
            + ["--output", str(tmp_path / "out.json")]
        )
    assert not (tmp_path / "out.json").exists()

    pdf.unlink()  # Moved or offline: cannot be checked, so it still loads.
    assert load_part_json(decisions)["part_number"] == "P1"
