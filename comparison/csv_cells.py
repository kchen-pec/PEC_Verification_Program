"""CSV cells that Excel would otherwise run as formulas."""

FORMULA_STARTS = ('=', '+', '-', '@', '\t', '\r')


def excel_text(value):
    """Mark text such as the tag -Q02 as text for Excel."""
    if isinstance(value, str) and value.startswith(FORMULA_STARTS):
        return "'" + value
    return value


def plain_text(value):
    """Undo excel_text on a CSV that comes back for import."""
    if value.startswith("'") and value[1:].startswith(FORMULA_STARTS):
        return value[1:]
    return value
