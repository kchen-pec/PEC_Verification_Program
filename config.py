"""Configuration for drawing-dimension extraction."""

import re

PAGE_DPI = 200

MIN_CONFIDENCE = 0.50

CV_CANNY_LOW = 50

CV_CANNY_HIGH = 150

CV_MIN_LINE_LENGTH = 35

CUTOUT_KEYWORDS = [
    "PANEL DRILLING",
    "MOUNTING INFORMATION",
    "MOUNTING HOLE PATTERN",
    "PANEL CUTOUT",
    "MOUNTING DIMENSIONS",
    "INSTALLATION DIMENSIONS",
    "DRILLING PLAN",
    "CUTOUT",
]

LABEL_EXCLUDE_PHRASES = [
    "TOLERANCE",
    "TOLERANCES",
    "UNLESS OTHERWISE",
    "HOLE PATTERNS TO BE",
    "MATERIAL",
    "NOTES",
    "MIL/COAT",
]

DIMENSION_EXCLUDE_PHRASES = [
    "UPDATED",
    "ASSOCIATED",
    "REVISION",
    "REVISIONS",
    "MOVED",
    "ADDED ITEM",
]

DIMENSION_PATTERNS = [
    # Diameter:
    # Ø0.88
    # Ø1-3/16
    # ∅1-3/16
    # Ø29
    re.compile(
        r"(?:Ø|⌀|∅|Φ|φ|DIA\.?|DIAMETER)\s*" r"(\d*\.\d+|\d+(?:-\d+/\d+)?)",
        re.IGNORECASE,
    ),
    # Mixed fraction:
    # 2-1/4
    re.compile(r"(?<![\w])" r"(\d+-\d+/\d+)" r"(?![\w])"),
    # Fraction:
    # 3/16
    re.compile(r"(?<![\w])" r"(\d+/\d+)" r"(?![\w])"),
    # Decimal:
    # 1.09
    # .88
    # 48.5
    re.compile(r"(?<![\w])" r"(\d*\.\d+)" r"(?![\w])"),
    # Whole inches:
    # 2"
    re.compile(r"(?<![\w])" r"(\d+)" r'\s*["″”]' r"(?![\w])"),
]
