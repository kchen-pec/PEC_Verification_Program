"""Exact length conversion without floating-point tolerances."""

import re
from fractions import Fraction

UNIT_TO_MM = {
    "mm": Fraction(1),
    "millimeter": Fraction(1),
    "millimeters": Fraction(1),
    "in": Fraction(127, 5),
    "inch": Fraction(127, 5),
    "inches": Fraction(127, 5),
}
CATEGORIES = {
    "mounting_hole_diameter",
    "hole_spacing",
    "cutout_dimension",
    "part_dimension",
}


def length_mm(measurement):
    """Accept explicit numeric strings (including fractions), never OCR prose."""
    if measurement.get("verified") is not True:
        raise ValueError("Measurement or feature association is not verified")
    source = measurement.get("source", {})
    if (
        not isinstance(source, dict)
        or not source.get("pdf")
        or type(source.get("page")) is not int
        or source["page"] < 1
    ):
        raise ValueError("Measurement must include its source PDF and page")
    unit = str(measurement.get("unit", "")).strip().lower()
    if unit not in UNIT_TO_MM:
        raise ValueError("An explicit supported unit (inch or mm) is required")
    value = measurement.get("value")
    # Floats may already have lost the drawing's exact decimal representation.
    if type(value) not in (str, int):
        raise ValueError("Use a string or integer for an exact dimension value")
    value = str(value).strip()
    mixed = re.fullmatch(r"(\d+)[ -](\d+)/(\d+)", value)
    try:
        if mixed:
            whole, numerator, denominator = map(int, mixed.groups())
            parsed = Fraction(whole) + Fraction(numerator, denominator)
        else:
            if not re.fullmatch(r"(?:\d+/\d+|\d+(?:\.\d*)?|\.\d+)", value):
                raise ValueError("Dimension is not a plain number or fraction")
            parsed = Fraction(value)
    except ZeroDivisionError as exc:
        raise ValueError("Dimension contains a zero denominator") from exc
    if parsed <= 0:
        raise ValueError("Dimension must be positive")
    return parsed * UNIT_TO_MM[unit]


def feature_key(measurement):
    category = measurement.get("category")
    feature = measurement.get("feature")
    if (
        category not in CATEGORIES
        or not isinstance(feature, str)
        or not feature.strip()
    ):
        raise ValueError(
            "A supported category and specific feature name are required"
        )
    return category, feature.strip()
