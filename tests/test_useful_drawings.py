"""Mechanical drawing priority preserves identity, choices and checked results."""

from copy import deepcopy
from pathlib import Path

import pytest

from comparison.bom_auto_compare import available_source
from comparison.bom_comparison_summary import comparison_summary
from comparison.bom_measurement_checks import comparison_sources
from comparison.pdf_choices import mounting_document, pdf_priority, recommended_pdf, supporting_document, visible_pdf_choices
from input.bom_lookup import candidate_matches


def candidate(name, score=100, **extra):
    return {
        "path": str(Path(name)),
        "score": score,
        "reason": "Full model",
        **extra,
    }


@pytest.mark.parametrize(
    "purpose",
    [
        "mounting",
        "cutout",
        "cut-out",
        "drilling",
        "dimensional",
        "dimensioned",
        "dimensions",
        "hole pattern",
        "plate",
    ],
)
def test_correct_model_mechanical_drawings_precede_generic_references(purpose):
    candidates = [
        candidate("SEL 2411.pdf"),
        candidate(f"SEL 2411 {purpose}.pdf"),
    ]
    before = deepcopy(candidates)
    assert [i for i, _ in visible_pdf_choices(candidates)] == [1, 0]
    assert candidates == before


@pytest.mark.parametrize(
    "name",
    [
        "SEL-2411 Elementary Diagram.pdf",
        "SEL_2411_Elementary_Diagrams.pdf",
        "SEL 2411 Wiring Diagram.pdf",
        "SEL 2411 Instruction Manual.pdf",
    ],
)
def test_supporting_matches_do_not_fill_default_view_or_automatic_checks(name):
    support = candidate(name, 110, evidence="native PDF text")
    drawing = candidate("SEL 2411 Mounting.pdf", 85)
    candidates = [support, drawing]
    item = {
        "required": True,
        "bom": {"description": "CONTROL UNIT"},
        "candidates": candidates,
    }
    assert supporting_document(support["path"])
    assert [i for i, _ in visible_pdf_choices(candidates)] == [1]
    assert [i for i, _ in visible_pdf_choices(candidates, show_more=True)] == [
        1,
        0,
    ]
    assert [s["path"] for s in comparison_sources(item)[0]] == [drawing["path"]]


def test_mounting_words_do_not_promote_a_family_match_to_exact_identity():
    exact = candidate("SEL 2411A1A3.pdf")
    family = candidate("SEL 2411 mounting.pdf", 40, lookup_kind="model_family")
    assert sorted([family, exact], key=pdf_priority) == [exact, family]
    assert not recommended_pdf(family)
    assert [i for i, _ in visible_pdf_choices([exact, family])] == [0, 1]
    assert not mounting_document("SEL 2411 Mountaineer.pdf")
    item = {
        "required": True,
        "bom": {"description": "CONTROL UNIT"},
        "candidates": [family],
    }
    assert available_source(item) == (None, "CHECK MODEL")


def test_pinned_and_manually_added_supporting_documents_stay_accessible():
    support = candidate("SEL 2411 Elementary Diagram.pdf")
    drawing = candidate("SEL 2411 Mounting.pdf")
    assert [
        i
        for i, _ in visible_pdf_choices(
            [support, drawing], pinned=[support["path"]]
        )
    ] == [0, 1]
    assert [
        i
        for i, _ in visible_pdf_choices([support, drawing], query="elementary")
    ] == [1, 0]
    support["manual"] = True
    assert [i for i, _ in visible_pdf_choices([support, drawing])] == [1, 0]
    item = {
        "required": True,
        "bom": {"description": "CONTROL UNIT"},
        "candidates": [support, drawing],
        "auto_pdf": {"path": support["path"], "pages": [1]},
    }
    assert comparison_sources(item)[0][0]["path"] == support["path"]


def test_ranking_precedes_filename_lookup_limit_and_keeps_revisions_unresolved():
    row = {
        "part_number": "73-253-913-001",
        "manufacturer_info": "SEL - 2411",
        "description": "CONTROL SWITCH",
    }
    names = [
        "73-253-913-001 SEL 2411.pdf",
        "73-253-913-001 SEL 2411 Elementary Diagram.pdf",
        "73-253-913-001 SEL 2411 drilling Rev B.pdf",
        "73-253-913-001 SEL 2411 mounting Rev A.pdf",
        "WRONG-MODEL mounting.pdf",
    ]
    matches = candidate_matches(row, [Path(name) for name in names], limit=None)
    assert len(matches) == 4
    assert all(
        mounting_document(c["path"]) and not supporting_document(c["path"])
        for c in matches[:2]
    )
    assert (
        candidate_matches(row, [Path(name) for name in names], limit=1)
        == matches[:1]
    )
    assert available_source(
        {"required": True, "bom": row, "candidates": matches[:2]}
    ) == (None, "CHOOSE PDF")


def test_checks_order_retains_existing_supporting_passes_and_all_counts():
    support = candidate("SEL 2411 Elementary Diagram.pdf", 110)
    generic = candidate("SEL 2411.pdf")
    mounting = candidate("SEL 2411 Mounting.pdf", 85)
    item = {
        "required": True,
        "bom": {
            "item": "77",
            "description": "CONTROL UNIT",
            "part_number": "X-001-070",
            "location": "30",
        },
        "candidates": [support, generic, mounting],
        "candidate_comparisons": [
            {
                "source_pdf": {"path": support["path"]},
                "status": "PASS",
                "matched_details": ["DETAIL A"],
                "quality_status": "REVIEW",
            }
        ],
    }
    project = {"items": [item]}
    before = deepcopy(project)
    summary = comparison_summary(project)
    assert [row["path"] for row in summary["rows"]] == [
        mounting["path"],
        support["path"],
    ]
    assert summary["checked_pdfs"] == summary["passed_pdfs"] == 1
    assert summary["rows"][-1]["status"] == "PASS"
    assert item["candidates"] == before["items"][0]["candidates"]
    assert project == before
