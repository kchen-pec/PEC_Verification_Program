import pytest

from comparison.csv_cells import excel_text, plain_text


@pytest.mark.parametrize('value', [
    '-Q02', "'-Q02", "''=SUM(A1)", '=1+1', '@x', "'plain", 'plain', '', "'",
])
def test_export_then_import_returns_the_original(value):
    assert plain_text(excel_text(value)) == value


@pytest.mark.parametrize('value', ['-Q02', "'-Q02", '=1+1', "''@x"])
def test_exported_cell_never_starts_with_a_formula_character(value):
    assert not excel_text(value).startswith(('=', '+', '-', '@', '\t', '\r'))
