"""Configuration for drawing-dimension extraction."""

import re


PAGE_DPI = 200

MIN_CONFIDENCE = 0.50

CLUSTER_DISTANCE = 250

MIN_CLUSTER_DIMENSIONS = 4

DETAIL_REGION_X_PADDING = 450

DETAIL_REGION_TOP = 500

DETAIL_REGION_BOTTOM = 140

CUTOUT_REGION_X_PADDING = 320

CUTOUT_REGION_Y_PADDING = 260

CV_CANNY_LOW = 50

CV_CANNY_HIGH = 150

CV_MIN_LINE_LENGTH = 35

CV_MAX_LINE_GAP = 8

CV_MAX_LINES_PER_REGION = 250

CV_MIN_CONTOUR_AREA = 120

CV_MAX_CIRCLES_PER_REGION = 80

CV_MAX_RECTANGLES_PER_REGION = 80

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
        r'(?:Ø|⌀|∅|Φ|φ|DIA\.?|DIAMETER)\s*'
        r'(\d*\.\d+|\d+(?:-\d+/\d+)?)',
        re.IGNORECASE
    ),

    # Mixed fraction:
    # 2-1/4
    re.compile(
        r'(?<![\w])'
        r'(\d+-\d+/\d+)'
        r'(?![\w])'
    ),

    # Fraction:
    # 3/16
    re.compile(
        r'(?<![\w])'
        r'(\d+/\d+)'
        r'(?![\w])'
    ),

    # Decimal:
    # 1.09
    # .88
    # 48.5
    re.compile(
        r'(?<![\w])'
        r'(\d*\.\d+)'
        r'(?![\w])'
    ),

    # Whole inches:
    # 2"
    re.compile(
        r'(?<![\w])'
        r'(\d+)'
        r'\s*["″”]'
        r'(?![\w])'
    )
]
