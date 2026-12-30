"""Hole notes drawn as a multileader or inside an inserted block are read."""

from io import BytesIO

import ezdxf
from ezdxf.math import Vec2
from ezdxf.render import mleader
from PIL import Image
import pytest

from comparison.detail_part import clean_match
from comparison.report_verification import compare_record
from grouping.details import extract_detail_measurements
from input.dxf import extract_dxf
from rendering.drawing import render_drawing_png

STYLE = {"dimlfac": 1}
FAR = (12, 9)  # Too far from the detail to belong to it without its leader.


def multileader(space):
    note = space.add_multileader_mtext("Standard")
    note.set_content("4X %%c.25", char_height=0.2)
    note.add_leader_line(mleader.ConnectionSide.left, [Vec2(3.5, 2.5)])
    note.build(insert=Vec2(FAR))


def text(space):
    space.add_text("4X %%c.25", height=0.2, dxfattribs={"insert": (4.3, 2.5)})


def dimension(space):
    space.add_diameter_dim(
        center=(3.5, 2.5), radius=0.125, angle=45, text="4X <>", override=STYLE
    ).render()


def in_block(draw, **placing):
    def place(document):
        draw(document.blocks.new("NOTE"))
        document.modelspace().add_blockref("NOTE", (0, 0), dxfattribs=placing)

    return place


def in_nested_block(document):
    text(document.blocks.new("INNER"))
    document.blocks.new("OUTER").add_blockref("INNER", (0, 0))
    document.modelspace().add_blockref("OUTER", (0, 0))


FORMS = {
    "multileader": lambda document: multileader(document.modelspace()),
    "text in a block": in_block(text),
    "dimension in a block": in_block(dimension),
    "multileader in a block": in_block(multileader),
    "multileader in an unevenly scaled block": in_block(
        multileader, xscale=1.01
    ),
    "text in a block in a block": in_nested_block,
}


def read(tmp_path, place):
    """A 4 x 3 cutout labelled DETAIL A, plus whatever `place` draws."""
    document = ezdxf.new(setup=True)
    document.units = 1
    model = document.modelspace()
    model.add_lwpolyline([(0, 0), (4, 0), (4, 3), (0, 3)], close=True)
    model.add_text("DETAIL A", height=0.3, dxfattribs={"insert": (1, -1.6)})
    for base, p1, p2, angle in (
        ((0, -0.7), (0, 0), (4, 0), 0),
        ((-0.7, 0), (0, 0), (0, 3), 90),
    ):
        model.add_linear_dim(
            base=base, p1=p1, p2=p2, angle=angle,
            text="<> CUTOUT", override=STYLE,
        ).render()
    place(document)
    path = tmp_path / "panel.dxf"
    document.saveas(path)
    return path, extract_detail_measurements(extract_dxf(path))


def is_clean(panel):
    part = {
        "schema_version": 1, "purpose": "part_measurements",
        "part_number": "P", "source": {"format": "PDF"},
        "measurements": [
            {"category": "linear", "feature": "panel cutout", "value": value,
             "quantity": 1, "display_value": f"{value} CUTOUT", "unit": "inch",
             "verified": True, "source": {"page": 1}}
            for value in (4.0, 3.0)
        ],
        "thread_callouts": [], "unresolved_dimensions": [],
        "status": "EXTRACTED", "coverage_confirmed": True,
    }
    results = compare_record(
        panel, {"part": part}, comparison_mode="verified",
        comparison_scope="cutout_diameter",
    )["results"]
    return all(clean_match(result) for result in results.values())


def test_the_detail_without_a_hole_note_is_a_clean_match(tmp_path):
    assert is_clean(read(tmp_path, lambda document: None)[1])


@pytest.mark.parametrize("form", FORMS)
def test_a_hole_note_is_read_and_blocks_a_clean_match(tmp_path, form):
    _, panel = read(tmp_path, FORMS[form])
    detail = panel["details"]["DETAIL A"]
    holes = [
        (item["value"], item["quantity"])
        for item in detail["measurements"] + detail["hole_callouts"]
        if item["category"] not in {"linear", "aligned"}
    ]
    assert holes == [(0.25, 4)]
    assert not is_clean(panel)


def test_every_note_in_a_block_is_kept_and_a_hidden_one_is_not(tmp_path):
    def notes(space):
        for row, note in enumerate(("4X %%c.25", "2X %%c.375", "3X %%c.5")):
            space.add_text(
                note, height=0.2,
                dxfattribs={"insert": (4.3, 2.5 - row), "invisible": row == 2},
            )

    _, panel = read(tmp_path, in_block(notes))
    assert sorted(
        (item["value"], item["quantity"])
        for item in panel["details"]["DETAIL A"]["measurements"]
        + panel["details"]["DETAIL A"]["hole_callouts"]
        if item["category"] != "linear"
    ) == [(0.25, 4), (0.375, 2)]


def test_every_copy_in_an_array_of_blocks_is_read(tmp_path):
    place = in_block(text, column_count=3, column_spacing=5)
    cad = extract_dxf(read(tmp_path, place)[0])
    assert len(cad["hole_callouts"]) == 3


def test_a_block_that_contains_itself_does_not_stop_the_read(tmp_path):
    def loop(document):
        block = document.blocks.new("LOOP")
        text(block)
        block.add_blockref("LOOP", (1, 0))
        document.modelspace().add_blockref("LOOP", (0, 0))

    assert len(extract_dxf(read(tmp_path, loop)[0])["hole_callouts"]) == 1


@pytest.mark.parametrize("form", FORMS)
def test_the_preview_draws_and_highlights_the_note(tmp_path, form):
    path, panel = read(tmp_path, FORMS[form])
    detail = panel["details"]["DETAIL A"]
    [handle] = {
        item["source"]["handle"]
        for item in detail["measurements"] + detail["hole_callouts"]
        if item["category"] not in {"linear", "aligned"}
    }

    def highlighted(**options):
        png = render_drawing_png(
            path, detail["screenshot_region"],
            entity_handles=detail["screenshot_entity_handles"], **options,
        )
        colors = Image.open(BytesIO(png)).convert("RGB").getcolors(1 << 24)
        return sum(n for n, (r, _, b) in colors if r > 240 and b < 210)

    assert highlighted() == 0
    assert highlighted(highlight_handles=[handle]) > 200
