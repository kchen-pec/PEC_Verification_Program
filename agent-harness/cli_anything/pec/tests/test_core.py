import json

import pytest

from cli_anything.pec import pec_cli
from cli_anything.pec.core import compare, project
from cli_anything.pec.core.session import HISTORY_LIMIT, Session


def part_file(folder, name="part.json", number="P1"):
    path = folder / name
    path.write_text(
        json.dumps({"purpose": "part_measurements", "part_number": number})
    )
    return path


def test_session_round_trip_and_history(tmp_path):
    path = tmp_path / "p.json"
    session = Session.new(path)
    for index in range(HISTORY_LIMIT + 3):
        session.change(dict(session.state, parts=[index], results=index))
    session.save()
    session = Session.open(path)
    assert len(session.document["undo"]) == HISTORY_LIMIT
    session.step("undo", "redo")
    assert session.state["parts"] == [HISTORY_LIMIT + 1]
    assert session.state["results"] is None
    session.step("redo", "undo")
    assert session.state["parts"] == [HISTORY_LIMIT + 2]
    with pytest.raises(ValueError, match="Nothing to redo"):
        session.step("redo", "undo")
    assert not list(tmp_path.glob("*.tmp"))


def test_project_new_never_overwrites_foreign_files(tmp_path):
    drawing = tmp_path / "keep.json"
    drawing.write_text('{"mine": true}')
    with pytest.raises(ValueError, match="already exists"):
        Session.new(drawing)
    with pytest.raises(ValueError, match="Not a cli-anything-pec"):
        Session.new(drawing, force=True)
    assert drawing.read_text() == '{"mine": true}'


def test_load_part_json_stale_detection_and_export_guards(tmp_path):
    source = part_file(tmp_path)
    part = project.load_part(source)
    assert part["number"] == "P1"
    panel_path = tmp_path / "panel.dxf"
    panel_path.write_text("x")
    panel = {
        "path": str(panel_path),
        "sha256": project.backend.digest(panel_path),
        "data": {},
    }
    state = {"panel": panel, "parts": [part], "results": {"parts": {}}}
    assert project.stale_files(state) == []
    with pytest.raises(ValueError, match="separate from the source"):
        compare.export_report(state, source, force=True)
    project_file = tmp_path / "proj.json"
    project_file.write_text("{}")
    with pytest.raises(ValueError, match="separate from the source"):
        compare.export_report(
            state, project_file, force=True, protected=[project_file]
        )
    assert project_file.read_text() == "{}"
    out = tmp_path / "report.json"
    assert compare.export_report(state, out)["bytes"] > 0
    with pytest.raises(FileExistsError):
        compare.export_report(state, out)
    source.write_text("{}")
    assert project.stale_files(state) == [str(source)]
    with pytest.raises(ValueError, match="changed"):
        compare.export_report(state, tmp_path / "other.json")


@pytest.mark.parametrize(
    "name, text",
    [("a.txt", "x"), ("a.json", "[]"), ("a.json", '{"other": 1}')],
)
def test_load_part_rejects_other_files(tmp_path, name, text):
    (tmp_path / name).write_text(text)
    with pytest.raises(ValueError):
        project.load_part(tmp_path / name)


def test_split_line_keeps_windows_paths():
    assert pec_cli.split_line(r'panel set "C:\My Drawings\a.dxf"') == [
        "panel",
        "set",
        r"C:\My Drawings\a.dxf",
    ]


def test_errors_are_json_and_nonzero(tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        pec_cli.main(["--json", "project", "info"])
    assert error.value.code == 1
    assert "No project" in json.loads(capsys.readouterr().err)["error"]
