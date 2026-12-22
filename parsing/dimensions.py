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
