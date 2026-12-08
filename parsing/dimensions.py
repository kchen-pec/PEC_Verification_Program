"""Text normalization and dimension parsing."""

import re

from config import (
    DIMENSION_EXCLUDE_PHRASES,
    DIMENSION_PATTERNS,
    LABEL_EXCLUDE_PHRASES,
)


def clean_text(text):

    text = text.strip()

    # Normalize diameter symbols
    text = text.replace("⌀", "Ø")
    text = text.replace("∅", "Ø")
    text = text.replace("Φ", "Ø")
    text = text.replace("φ", "Ø")

    # Normalize whitespace
    text = re.sub(r"\s+", " ", text)

    # OCR fractions: "1 / 4" and the U+2044 fraction slash mean 1/4
    text = re.sub(r"(?<=\d) ?[/⁄] ?(?=\d)", "/", text)

    return text


def is_bad_label(text):

    upper = clean_text(text).upper()

    return any(phrase in upper for phrase in LABEL_EXCLUDE_PHRASES)


def is_date(text):

    text = clean_text(text)

    return bool(re.search(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b", text))


def is_dimension_note(text):

    upper = clean_text(text).upper()

    return any(phrase in upper for phrase in DIMENSION_EXCLUDE_PHRASES)


def looks_like_dimension(text):

    text = clean_text(text)

    if is_date(text):
        return False

    if is_bad_label(text) or is_dimension_note(text):
        return False

    for pattern in DIMENSION_PATTERNS:

        if pattern.search(text):
            return True

    return False


def classify_dimension(text):

    text = clean_text(text)

    upper = text.upper()

    if "Ø" in text or "DIA" in upper:
        return "diameter"

    if re.search(r"\bR\s*\.?\d", upper):
        return "radius"

    return "linear"


def fraction_to_float(value):

    value = value.strip()

    # Example:
    # 1-3/16 or 1 3/16
    match = re.fullmatch(r"(\d+)[- ](\d+)/(\d+)", value)

    if match:

        whole = int(match.group(1))

        numerator = int(match.group(2))

        denominator = int(match.group(3))

        # OCR misreads such as 1-1/0 are not values.
        return whole + numerator / denominator if denominator else None

    # Example:
    # 3/16
    match = re.fullmatch(r"(\d+)/(\d+)", value)

    if match:

        numerator = int(match.group(1))

        denominator = int(match.group(2))

        return numerator / denominator if denominator else None

    return float(value)


def extract_value(text):

    text = clean_text(text)

    # -----------------------------------------------------
    # Diameter
    # -----------------------------------------------------

    match = re.search(
        r"(?:Ø|DIA\.?|DIAMETER)\s*" r"(\d+[- ]\d+/\d+|\d+/\d+|\d*\.\d+|\d+)",
        text,
        re.IGNORECASE,
    )

    if match:

        return fraction_to_float(match.group(1))

    # -----------------------------------------------------
    # Mixed fraction
    # -----------------------------------------------------

    match = re.search(r"(?<![\d/])(\d+[- ]\d+/\d+)", text)

    if match:

        return fraction_to_float(match.group(1))

    # -----------------------------------------------------
    # Simple fraction
    # -----------------------------------------------------

    match = re.search(r"(?<!\d)(\d+/\d+)(?!\d)", text)

    if match:

        return fraction_to_float(match.group(1))

    # -----------------------------------------------------
    # Decimal
    # -----------------------------------------------------

    match = re.search(r"(?<!\d)(\d*\.\d+)(?!\d)", text)

    if match:

        value = match.group(1)

        if value.startswith("."):
            value = "0" + value

        return float(value)

    # -----------------------------------------------------
    # Whole inch:
    # 2"
    # -----------------------------------------------------

    match = re.search(r'(?<!\d)(\d+)\s*["″”]', text)

    if match:

        return float(match.group(1))

    return None


def stated_unit(text):

    # Only an explicit unit on the callout; None lets callers apply a drawing default.
    if re.search(r"\d\s*MM\b", text, re.IGNORECASE):
        return "mm"

    if re.search(r'\d\s*(?:["″”]|IN\b|INCH)', text, re.IGNORECASE):
        return "inch"

    return None


def extract_quantity(text):
    from parsing.pdf_dimensions import size_pair

    text = clean_text(text)

    if size_pair(text):
        return 1  # "92 x 45.5 mm" is a size, not 92 holes

    # Examples:
    # 3 PL
    # 4X
    # 4 X Ø.88

    # Not the decimals of a size ("1.25 X 2.00"), a thread pitch ("M6X1.0",
    # "10-32 X 3/8 DP"), a fraction's denominator ("Ø1/4 X .50 DP") or a
    # chamfer ("2 X 45°").
    match = re.search(
        r"(?<![\d./])(?<!\d-)(\d+)\s*(?:PL|X(?![\d.])(?!\s*45\s*(?:°|DEG)))",
        text,
        re.IGNORECASE,
    )

    if match:

        return int(match.group(1))

    return 1
