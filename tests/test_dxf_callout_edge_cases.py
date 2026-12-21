"""Edge cases through the real DXF reader: wrong counts must not be resolved."""

import ezdxf
import pytest

from input.dxf import extract_dxf


def read(tmp_path, *texts, units=1):
    document = ezdxf.new()
    document.units = units
    model = document.modelspace()
    for index, text in enumerate(texts):
        model.add_text(text, dxfattribs={"insert": (0, index), "height": 0.1})
    path = tmp_path / "c.dxf"
    document.saveas(path)
    return extract_dxf(path)


def holes_of(cad):
    return [h for h in cad.get("hole_callouts", cad.get("holes", []))]


@pytest.mark.parametrize("text, quantity, unresolved", [
    ("%%c.250", 1, False),
    ("4X %%c.250", 4, False),
    ("%%c.250 4X", 4, False),
    ("%%c.250 (4X)", 4, False),
    ("%%c.250 4 PL", 4, False),
    ("%%c.250 4 PLCS", 4, False),
    ("%%c.250 2 PLACES", 2, False),
    ("%%c.250 TYP", 1, True),
    ("%%c.250 HOLES", 1, True),
    ("4X %%c.250 8 PL", 1, True),
    ("0X %%c.250", 1, True),
    ("%%c.250 +/-.005", 1, False),
])
def test_hole_callout_count(tmp_path, text, quantity, unresolved):
    cad = read(tmp_path, text)
    rows = holes_of(cad)
    assert rows, cad.keys()
    assert (rows[0]["quantity"], rows[0]["quantity_unresolved"]) == (
        quantity, unresolved)
    if unresolved:
        assert rows[0]["verified"] is False


@pytest.mark.parametrize("text, unresolved", [
    ("10-32 UNC-2B", False),
    ("4X 10-32 UNC-2B", False),
    ("10-32 UNC-2B TYP", True),
    ("10-32 UNC-2B 4 HOLES", False),
])
def test_thread_callout_count(tmp_path, text, unresolved):
    threads = read(tmp_path, text).get("thread_callouts", [])
    assert threads
    assert threads[0]["quantity_unresolved"] is unresolved
    assert threads[0]["verified"] is not unresolved


@pytest.mark.parametrize("text", [
    "%%c" + "9" * 400,            # more than 308 digits
    "%%c.",                       # no number
    "%%c..5",                     # malformed
    "%%c1/0",                     # division by zero
    "%%c" + "9" * 20 + "X" * 50,
    "\x00%%c.25",
    "%%c.25 " * 500,
    "",
])
def test_odd_text_never_crashes_the_reader(tmp_path, text):
    cad = read(tmp_path, text, "DETAIL A")
    assert isinstance(cad, dict)


def test_many_callouts_keep_their_own_counts(tmp_path):
    cad = read(tmp_path, "2X %%c.100", "%%c.200 6 PL", "%%c.300 TYP")
    by_value = {round(h["value"], 3): h for h in holes_of(cad)}
    assert by_value[0.1]["quantity"] == 2
    assert by_value[0.2]["quantity"] == 6
    assert by_value[0.3]["quantity_unresolved"] is True


def _panel_and_part(tmp_path, panel_thread):
    from comparison.detail_part import compare_detail_to_part
    from grouping.details import extract_detail_measurements
    from input.part import extract_part

    def build(name, thread, with_detail):
        document = ezdxf.new()
        document.units = 1
        model = document.modelspace()
        model.add_text(thread, dxfattribs={"insert": (0, 0), "height": 0.1})
        model.add_circle((0, 0), radius=0.1)
        if with_detail:
            model.add_text("DETAIL A", dxfattribs={"insert": (0, -1), "height": 0.2})
        path = tmp_path / name
        document.saveas(path)
        return path

    panel = extract_detail_measurements(
        extract_dxf(build("panel.dxf", panel_thread, True)))
    part = extract_part(build("part.dxf", "4X 10-32 UNC-2B", False), "P")
    return compare_detail_to_part(
        panel, part, "DETAIL A", comparison_mode="displayed_values")


@pytest.mark.parametrize("panel_thread", [
    "10-32 UNC-2B TYP", "10-32 UNC-2B 4 HOLES", "4X 10-32 UNC-2B"])
def test_panel_thread_through_the_whole_pipeline(tmp_path, panel_thread):
    result = _panel_and_part(tmp_path, panel_thread)
    expected = "PASS" if panel_thread != "10-32 UNC-2B TYP" else "MISSING"
    assert result["status"] == expected, result
