"""The installed command driving the real app on captured drawings."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import ezdxf
import pymupdf
import pytest

FIXTURES = Path(__file__).parents[4] / "tests" / "fixtures" / "real_drawings"
PARTS = ("trumeter", "sel2411", "control-switch")


def _resolve_cli(name):
    force = os.environ.get("CLI_ANYTHING_FORCE_INSTALLED", "").strip() == "1"
    path = shutil.which(name)
    if path:
        print(f"[_resolve_cli] Using installed command: {path}")
        return [path]
    if force:
        raise RuntimeError(f"{name} not found in PATH. pip install -e .")
    module = name.replace("cli-anything-", "cli_anything.")
    print(f"[_resolve_cli] Falling back to: {sys.executable} -m {module}")
    return [sys.executable, "-m", module]


CLI = _resolve_cli("cli-anything-pec")


def run(*args, ok=True, **kwargs):
    done = subprocess.run(
        CLI + [str(a) for a in args],
        capture_output=True,
        encoding="utf-8",
        **kwargs,
    )
    assert (done.returncode == 0) is ok, done.stdout + done.stderr
    return done


def run_json(*args):
    return json.loads(run("--json", *args).stdout)


@pytest.fixture
def work(tmp_path):
    shutil.copytree(FIXTURES, tmp_path / "drawings")
    return tmp_path


def new_project(work):
    project = work / "project.json"
    run("project", "new", "-o", project)
    drawings = work / "drawings"
    run("--project", project, "panel", "set", drawings / "swing-panel.dxf")
    return project, drawings


def test_help():
    assert "compare" in run("--help").stdout


def test_reviewed_parts_match_app_expectations(work):
    project, drawings = new_project(work)
    for name in PARTS:
        added = run_json(
            "--project",
            project,
            "part",
            "add",
            drawings / name / "decisions.json",
            "--number",
            name,
        )
        assert added["number"] == name and added["measurements"] > 0

    parts = run_json("--project", project, "compare", "--scope", "all")["parts"]
    assert parts["sel2411"]["matching_details"] == ["DETAIL A"]
    assert parts["control-switch"]["details"]["DETAIL D"] == "REVIEW"
    assert parts["trumeter"]["details"]["DETAIL A"] != "PASS"

    parts = run_json("--project", project, "compare")["parts"]
    # The reviewed data omits the Trumeter holes, so DETAIL C stays open.
    assert parts["trumeter"]["details"]["DETAIL C"] == "REVIEW"

    report = work / "report.json"
    result = run_json("--project", project, "report", "export", report)
    print(f"\n  Report: {report} ({result['bytes']:,} bytes)")
    saved = json.loads(report.read_text(encoding="utf-8"))
    assert [p["number"] for p in saved["parts"]] == list(PARTS)
    assert saved["comparison"]["mode"] == "displayed_values"
    assert len(saved["panel"]["sha256"]) == 64
    run("--project", project, "report", "export", report, ok=False)


def test_unreviewed_pdf_never_passes(work):
    project, drawings = new_project(work)
    added = run_json(
        "--project",
        project,
        "part",
        "add",
        drawings / "trumeter" / "drawing.pdf",
        "--ocr",
        "never",
    )
    assert added["number"] == "drawing"
    parts = run_json("--project", project, "compare")["parts"]
    assert "PASS" not in parts["drawing"]["details"].values()


def test_dxf_part(work):
    project = work / "project.json"
    run("project", "new", "-o", project)
    document = ezdxf.new(units=1)
    document.modelspace().add_linear_dim(
        base=(0, 2), p1=(0, 0), p2=(3, 0)
    ).render()
    document.saveas(work / "bracket.dxf")
    added = run_json(
        "--project", project, "part", "add", work / "bracket.dxf"
    )
    assert added["number"] == "bracket" and added["measurements"] == 1
    assert run_json("--project", project, "part", "list")[0]["number"] == (
        "bracket"
    )


def test_change_undo_redo_and_dry_run(work):
    project, drawings = new_project(work)
    decisions = drawings / "sel2411" / "decisions.json"
    run("--project", project, "part", "add", decisions)
    run("--project", project, "compare")
    before = project.read_text(encoding="utf-8")
    number = run_json("--project", project, "part", "list")[0]["number"]

    run("--dry-run", "--project", project, "part", "remove", number)
    assert project.read_text(encoding="utf-8") == before

    run("--project", project, "part", "remove", number)
    assert not run_json("--project", project, "project", "info")["compared"]
    run("--project", project, "session", "undo")
    info = run_json("--project", project, "project", "info")
    assert not info["compared"] and info["parts"] == [number]
    run("--project", project, "session", "redo")
    assert run_json("--project", project, "part", "list") == []


def test_changed_source_blocks_compare(work):
    project, drawings = new_project(work)
    decisions = drawings / "sel2411" / "decisions.json"
    run("--project", project, "part", "add", decisions)
    decisions.write_text(decisions.read_text() + "\n")
    assert "changed" in run("--project", project, "compare", ok=False).stderr


def test_replaced_source_pdf_blocks_review(work):
    project, _ = new_project(work)
    pdf = work / "part.pdf"

    def write(text):
        with pymupdf.open() as document:
            document.new_page().insert_text((72, 72), text)
            document.save(pdf)

    write("CUTOUT 5.47 in")
    run("--project", project, "part", "add", pdf, "--ocr", "never")
    saved = json.loads(project.read_text(encoding="utf-8"))
    extraction = saved["state"]["parts"][0]["data"]
    decisions = work / "review.json"
    review = {k: extraction[k] for k in ("extraction_id", "selected_pages")}
    review.update(
        sha256=extraction["source"]["sha256"],
        decisions={},
        extraction=extraction,
    )
    decisions.write_text(json.dumps(review), encoding="utf-8")
    run("--project", project, "part", "remove", "part")
    run("--project", project, "part", "add", decisions)

    write("CUTOUT 9.99 in")
    assert "changed" in run("--project", project, "compare", ok=False).stderr
    run("--project", project, "part", "remove", extraction["part_number"])
    refused = run("--project", project, "part", "add", decisions, ok=False)
    assert "changed" in refused.stderr


def test_bom_find(tmp_path):
    bom = tmp_path / "bom.pdf"
    with pymupdf.open() as document:
        page = document.new_page(width=900, height=600)
        columns = [
            ("Item No.", "1", 30),
            ("Quantity", "1", 100),
            ("Description", "PUSH BUTTON", 190),
            ("Part No.", "73-253-913-001", 370),
            ("Device Tag", "01", 500),
            ("Manufacturer's Ref.", "ABB CP1-10G", 620),
        ]
        for label, value, x in columns:
            page.insert_text((x, 100), label, fontsize=9)
            page.insert_text((x, 140), value, fontsize=9)
        document.save(bom)
    library = tmp_path / "library"
    library.mkdir()
    shutil.copy(bom, library / "73-253-913-001.pdf")
    found = run_json("bom", "find", bom, "--folder", library)
    assert found["pdf_count"] == 1
    assert "73-253-913-001.pdf" in json.dumps(found["rows"][0]["candidates"])


def test_repl(work):
    project = work / "my project.json"
    panel = work / "drawings" / "swing-panel.dxf"
    commands = f'project new -o "{project}"\npanel set "{panel}"\nquit\n'
    run(input=commands)
    info = run_json("--project", project, "project", "info")
    assert "DETAIL C" in info["details"]
