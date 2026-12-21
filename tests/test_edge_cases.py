import pytest
from hypothesis import given, strategies as st

from comparison.csv_cells import excel_text, plain_text
from input.dxf import _printed_unit, _quantity_from_callout


@pytest.mark.parametrize("text, expected", [
    ("Ø.500", 1),
    ("4X Ø.500", 4),
    ("Ø.500 4X", 4),
    ("Ø.500 (4X)", 4),
    ("Ø.500 4 PL", 4),
    ("Ø.500 4 PLC'S", 4),
    ("Ø.500 4 HOLES", 4),
    ("Ø.500 TYP", None),
    ("Ø.500 TYPICAL", None),
    ("4X Ø.500 8 PL", None),      # two different counts disagree
    ("0X Ø.500", None),           # a zero count is not a count
    ("0 PL Ø.500", None),
    ("Ø.500 +/-.005", 1),         # a tolerance is not a count
    ("1/2 PL", None),             # a fraction is not a count, so unresolved
    ("", 1),
])
def test_quantity_from_callout(text, expected):
    assert _quantity_from_callout(text) == expected


@pytest.mark.parametrize("unit, factor, expected", [
    ("mm", 1 / 25.4, "inch"),
    ("inch", 25.4, "mm"),
    ("mm", 1.0, "mm"),
    ("inch", 1.0, "inch"),
    ("mm", 0.5, "mm"),            # drawing scale, not a unit change
    ("inch", 2.0, "inch"),
    ("mm", 0.0, "mm"),
    ("mm", -1 / 25.4, "mm"),
    ("unitless", 1.0, None),
    ("unitless", 25.4, None),
])
def test_printed_unit(unit, factor, expected):
    assert _printed_unit(unit, factor) == expected


@given(st.text(max_size=40))
def test_quantity_never_raises_and_is_positive_or_none(text):
    result = _quantity_from_callout(text)
    assert result is None or result >= 1


@given(st.text(max_size=40))
def test_csv_round_trip(text):
    assert plain_text(excel_text(text)) == text


@given(st.text(alphabet="=+-@'\t\r x1", max_size=12))
def test_csv_never_leaves_a_formula_start(text):
    out = excel_text(text)
    assert not out.startswith(("=", "+", "-", "@", "\t", "\r"))
