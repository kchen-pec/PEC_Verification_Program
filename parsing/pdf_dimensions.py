"""Conservative parsing of complete engineering annotations, not arbitrary numbers."""

import re
from fractions import Fraction

# Every spelling of the label on panels and parts, also wrapped over two lines.
CUTOUT = re.compile(r'\b(?:PANEL\s+)?CUT\s*-?\s*OUT\b', re.I)

NUMBER = r'(?:\d+[ -]\d+/\d+|\d+/\d+|\d*\.\d+|\d+)'
UNIT = r'(?:mm|cm|inches|inch|in\.?|["″])'
VALUE = re.compile(
    rf'^(?P<prefix>[Ø⌀∅Φ]|DIA\.?|R)?\s*(?P<number>{NUMBER})\s*(?P<unit>{UNIT})?(?P<rest>.*)$',
    re.I,
)


# European decimal comma ("22,3"); 3 trailing digits would be a thousands separator.
_DECIMAL_COMMA = re.compile(r'(?<=\d),(?=\d{1,2}(?!\d))')

_SIDE = rf'({NUMBER})\s*((?:\+/-|±|-\s*0\s*/?\s*\+|\+)\s*{NUMBER}(?:\s*/?\s*-\s*{NUMBER})?)?\s*({UNIT})?'
_PAIR = re.compile(rf'{_SIDE}\s*[xX×]\s*{_SIDE}', re.I)


def size_pair(text):
    """Split '92+0.8 x 45+0.6 mm' into its two sizes; None if not a pair.

    '4X .88' (small integer, then a plain decimal) stays a quantity.
    """
    text = _DECIMAL_COMMA.sub('.', text)
    # "130.8 mm ±1" is "130.8 ±1 mm".
    text = re.sub(
        rf'({UNIT})\s*((?:\+/-|±)\s*{NUMBER})(?![\d.])(?!\s*{UNIT})',
        r' \2 \1',
        text,
        flags=re.I,
    )
    match = _PAIR.fullmatch(text.strip())
    if not match:
        return None
    left, left_tol, left_unit, right, right_tol, right_unit = match.groups()
    if (
        left.isdigit()
        and int(left) <= 12
        and not (left_tol or right_tol or left_unit)
        and not right.isdigit()
    ):
        return None
    # "92 x 45 mm" or "92 mm x 45": one unit for both
    left_unit, right_unit = left_unit or right_unit, right_unit or left_unit
    return [
        ' '.join(p for p in (value, tol, unit) if p)
        for value, tol, unit in (
            (left, left_tol, left_unit),
            (right, right_tol, right_unit),
        )
    ]


# ISO 286-1 standard tolerance grades in µm, by nominal size up to (mm).
_IT_SIZES = (3, 6, 10, 18, 30, 50, 80, 120, 180, 250, 315, 400, 500)
_H_HOLE_IT = {
    6: (6, 8, 9, 11, 13, 16, 19, 22, 25, 29, 32, 36, 40),
    7: (10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63),
    8: (14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97),
    9: (25, 30, 36, 43, 52, 62, 74, 87, 100, 115, 130, 140, 155),
    10: (40, 48, 58, 70, 84, 100, 120, 140, 160, 185, 210, 230, 250),
    11: (60, 75, 90, 110, 130, 160, 190, 220, 250, 290, 320, 360, 400),
    12: (100, 120, 150, 180, 210, 250, 300, 350, 400, 460, 520, 570, 630),
    13: (140, 180, 220, 270, 330, 390, 460, 540, 630, 720, 810, 890, 970),
}


def numeric(text):
    text = text.replace('-', ' ')
    return sum(float(Fraction(p)) for p in text.split())


def unit_name(text):
    if not text:
        return None
    return (
        'mm'
        if text.lower() == 'mm'
        else 'cm'
        if text.lower() == 'cm'
        else 'inch'
    )


def declared_units(text):
    matches = re.findall(
        r'(?:ALL\s*)?(?:DIMENSIONS|MEASUREMENTS)\s*(?:ARE\s*)?(?:SHOWN\s*|GIVEN\s*)?IN\s*(MILLIMETERS|MILLIMETRES|MM|INCHES|INCH)\b',
        text,
        re.I,
    )
    units = {
        'mm' if m.upper().startswith(('MM', 'MILLI')) else 'inch'
        for m in matches
    }
    captions = re.findall(
        r'\bDIMENSIONS\s*[\[(]\s*(MM|INCHES|INCH|IN)\s*(?:[,;]\s*(?:MM|INCHES|INCH|IN)\s*)?[\])]',
        text,
        re.I,
    )
    units.update(
        'mm' if value.upper() == 'MM' else 'inch' for value in captions
    )
    labels = re.findall(
        r'\b(?:UNITS?|DIMENSIONS)\s*[:=]\s*(MILLIMETERS|MILLIMETRES|MM|INCHES|INCH|IN)\b',
        text,
        re.I,
    )
    units.update(
        'mm' if value.upper().startswith(('MM', 'MILLI')) else 'inch'
        for value in labels
    )
    return next(iter(units)) if len(units) == 1 else None


def _unit(word):
    return 'mm' if word.upper().startswith(('MM', 'MILLI')) else 'inch'


def alternate_units(text):
    """Only use an explicit drawing legend to interpret parenthesized units."""
    # "IN MM (INCHES)" or "IN INCHES [MM]": the bracketed unit is the alternate.
    matches = re.findall(
        r'DIMENSIONS\s*(?:ARE\s*)?(?:SHOWN\s*)?IN\s*(MILLIMETERS|MILLIMETRES|MM|INCHES|INCH)\s*[\[(]\s*(MILLIMETERS|MILLIMETRES|MM|INCHES|INCH|IN)\s*[\])]',
        text,
        re.I,
    )
    ordered = re.findall(
        r'\bDIMENSIONS\s*[\[(]\s*(MM|INCHES|INCH|IN)\s*[,;]\s*(MM|INCHES|INCH|IN)\s*[\])]',
        text,
        re.I,
    )
    alternatives = {
        unit_name(second)
        for first, second in ordered
        if unit_name(first) == declared_units(text)
    }
    alternatives.update(
        _unit(second)
        for first, second in matches
        if _unit(first) == declared_units(text) != _unit(second)
    )
    return next(iter(alternatives)) if len(alternatives) == 1 else None


def parse_annotation(text, default_unit=None, alternate_unit=None):
    raw = text
    for glyph, fraction in {
        '\u00bc': '1/4',
        '\u00bd': '1/2',
        '\u00be': '3/4',
        '\u215b': '1/8',
        '\u215c': '3/8',
        '\u215d': '5/8',
        '\u215e': '7/8',
    }.items():
        text = text.replace(glyph, ' ' + fraction)
    text = re.sub(
        r'\s+',
        ' ',
        text.replace('−', '-')
        .replace('±', '+/-')
        .replace('\u201d', '"')
        .replace('\u201c', '"'),
    ).strip()
    text = _DECIMAL_COMMA.sub('.', text)
    # OCR reads the diameter glyph as 0 or O: "022.3", "O.88". A drawing never
    # prints a leading zero before more digits, and "0.88" is left untouched.
    text, glyph_guess = re.subn(
        r'^((?:\d+\s*[Xx×]\s*)?)(?:0(?=\d+\.\d)|[Oo](?=\.?\d))', r'\1Ø', text
    )
    # 'Ø 30 1.18"' on a "mm, inches" drawing: both units side by side.
    side = re.fullmatch(
        r'([Ø⌀∅Φ]?\s*(\d+(?:\.\d+)?)) (\d*\.(\d+)) ?(?:"|in\.?|inch)', text
    )
    if (
        side
        and (default_unit, alternate_unit) == ('mm', 'inch')
        and abs(float(side[2]) / 25.4 - float(side[3]))
        <= 0.5 * 10 ** -len(side[4]) + 1e-9
    ):
        text = f'{side[1]} mm ({side[3]} in)'
    # "68 x 68" is a width-by-height pair, not 68 holes; callers split it.
    if size_pair(text):
        return None
    parenthesized = text.startswith('(') and text.endswith(')')
    if parenthesized:
        text = text[1:-1].strip()
        # Parentheses alone do not establish a unit or conversion factor.
        default_unit = alternate_unit
    quantity = 1
    q = re.match(
        r'^(?:(\d+)\s*(?:[Xx×]|HOLES?\b)|\((\d+)\s*[Xx×]?\)|(\d+)\s*-(?=\s*[Ø⌀∅Φ]))\s*(?=[Ø⌀∅ΦRM#\d.])',
        text,
        re.I,
    )
    if q:
        quantity, text = int(q[1] or q[2] or q[3]), text[q.end() :]
    suffix = re.search(
        r'(?:\s+(?:(\d+)\s*(?:PL|PLCS?|PLACES|HOLES?)\.?|\(?(\d+)\s*[Xx×]\)?)'
        r'|\s*\((\d+)\s*[Xx×]\))$',  # "0.138(2X)"
        text,
        re.I,
    )
    if suffix:
        count = int(suffix[1] or suffix[2] or suffix[3])
        if q and quantity != count:
            return None
        quantity, text = count, text[: suffix.start()].rstrip(' ,;')
    if quantity < 1:
        return None
    # Quantity notes commonly follow the diameter marker, for example
    # ".125 DIA., 2 HOLES". Remove the quantity before classifying the suffix.
    dia = r'\s+(?:DIA\.?|DIAMETER)(?:\s+THRU\.?)?$'
    if re.search(dia, text, re.I):
        text = 'Ø ' + re.sub(dia, '', text, flags=re.I)
    # These suffixes describe an explicit linear size, not unrelated prose.
    descriptor = re.search(r'\s+(?:LETTERING|THK(?:\s+SHT\.?)?)$', text, re.I)
    if descriptor:
        text = text[: descriptor.start()].rstrip(' ,;')
    reference = bool(re.search(r'\bREF\.?$', text, re.I)) or (
        parenthesized and not alternate_unit
    )
    # THRU does not change the size; MIN/MAX stay in display_value for
    # part_range_mm; a square cutout has two equal sides.
    tail = re.search(r'(?:\s*(?:REF|TYP|THRU|SQ|MIN|MAX)\.?)+$', text, re.I)
    square = bool(tail and re.search(r'SQ', tail[0], re.I))
    if tail:
        text = text[: tail.start()].strip()
    # Threads are never interpreted as a linear value or a tolerance.
    thread = re.sub(
        r'\s+(?:TAP(?:PED)?(?:\s+HOLE)?|THRU)\.?$', '', text, flags=re.I
    )
    if re.fullmatch(
        r'(?:M\d+(?:\.\d+)?(?:\s*[xX×]\s*\d+(?:\.\d+)?)?|(?:#\s*\d+|\d+/\d+|\d+)-\d+\s*(?:UNC|UNF|UNEF|NPTF?))(?:\s*-?\s*\d[ABH])?',
        thread,
        re.I,
    ):
        return {
            'category': 'thread',
            'thread': thread.upper().replace('×', 'X'),
            'quantity': quantity,
            'explicit_quantity': bool(q or suffix),
            'value': None,
            'unit': None,
            'display_value': raw,
            'reference': reference,
        }
    match = VALUE.fullmatch(text)
    if not match:
        return None
    try:
        value = numeric(match['number'])
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    rest = match['rest'].strip()
    tolerance, alternate = None, None
    dual = re.search(
        rf'(?:\[\s*({NUMBER})\s*({UNIT})?\s*\]|\(\s*({NUMBER})\s*({UNIT})?\s*\))$',
        rest,
        re.I,
    )
    if dual:
        try:
            alternate = {
                'value': numeric(dual[1] or dual[3]),
                # The drawing legend ("INCHES [MM]") names the bracketed unit.
                'unit': unit_name(dual[2] or dual[4]) or alternate_unit,
            }
        except (ValueError, ZeroDivisionError, OverflowError):
            return None
        rest = rest[: dual.start()].strip()
    # ISO hole fit ("Ø22.3 H11"): basic-hole tolerance is +IT grade / -0, in mm.
    iso = re.fullmatch(r'\s*([A-Z]{1,2}|[a-z]{1,2})(\d{1,2})', rest)
    if iso:
        rest = ''
    if re.fullmatch(r'\(\s*[+-].*\)', rest):
        rest = rest[1:-1].strip()  # "(+0.4/-0)"
    # "92 +0.8 mm": a unit after any tolerance form names the value's unit.
    trailing = re.fullmatch(rf'([+-].*?)\s*({UNIT})', rest, re.I)
    trailing_unit = trailing[2] if trailing else None
    if trailing:
        rest = trailing[1]
    symmetric = re.fullmatch(rf'\+/-\s*({NUMBER})', rest)
    asymmetric = re.fullmatch(rf'\+\s*({NUMBER})\s*/?\s*-\s*({NUMBER})', rest)
    # "-0 +0.6" (reversed) or a lone "+0.8" (DIN cutouts: implied -0).
    reversed_ = re.fullmatch(rf'-\s*({NUMBER})\s*/?\s*\+\s*({NUMBER})', rest)
    # A lone "+0.8", or a stacked "+0.4 0" whose lower line lost its minus.
    plus_only = re.fullmatch(rf'\+\s*({NUMBER})(?:\s*/?\s*0(?:\.0*)?)?', rest)
    if reversed_:
        asymmetric = [None, reversed_[2], reversed_[1]]
    elif plus_only:
        asymmetric = [None, plus_only[1], '0']
    if symmetric:
        try:
            tolerance = {
                'plus': numeric(symmetric[1]),
                'minus': numeric(symmetric[1]),
                'unit': unit_name(trailing_unit),
            }
        except (ValueError, ZeroDivisionError, OverflowError):
            return None
    elif asymmetric:
        try:
            tolerance = {
                'plus': numeric(asymmetric[1]),
                'minus': numeric(asymmetric[2]),
                'unit': unit_name(trailing_unit),
            }
        except (ValueError, ZeroDivisionError, OverflowError):
            return None
    elif re.fullmatch(rf'\ufffd\s*{NUMBER}', rest):
        # The nominal value is readable, but the missing symbol may be a
        # tolerance operator. Preserve the uncertainty rather than invent it.
        tolerance = {'unresolved': rest}
    elif rest and rest not in {'°', 'DEG'}:
        return None
    if iso:
        grade = _H_HOLE_IT.get(int(iso[2])) if iso[1] == 'H' else None
        band = next(
            (it for top, it in zip(_IT_SIZES, grade or ()) if value <= top), None
        )
        tolerance = (
            {'plus': band / 1000, 'minus': 0, 'unit': 'mm', 'fit': iso[0]}
            if band
            else {'unresolved': iso[0]}  # shaft or unsupported fit class
        )
    # "10.5 ± 0.1 mm": a unit written once at the end applies to the value too.
    value_unit = match['unit'] or trailing_unit
    if iso and not value_unit:
        value_unit, default_unit = 'mm', 'mm'  # ISO 286 fits are metric
    prefix = (match['prefix'] or '').upper()
    category = (
        'angle'
        if rest in {'°', 'DEG'}
        else 'radius'
        if prefix == 'R'
        else 'diameter'
        if prefix
        else 'linear'
    )
    unit = (
        'degree'
        if category == 'angle'
        else unit_name(value_unit) or default_unit
    )
    if square and category == 'linear':
        quantity *= 2
    return {
        'category': category,
        'value': value,
        'unit': unit,
        'quantity': quantity,
        **({'square': True} if square and category == 'linear' else {}),
        'explicit_quantity': bool(q or suffix),
        'display_value': raw,
        'tolerance': tolerance,
        'alternate': alternate,
        'reference': reference,
        'explicit_unit': bool(value_unit),
        'parenthesized': parenthesized,
        **(
            {'parse_incomplete': True}
            if tolerance and 'unresolved' in tolerance
            else {}
        ),
        **({'glyph_inferred': True} if glyph_guess else {}),
        'bare_integer': match['number'].isdigit()
        and not prefix
        and not match['unit']
        and not rest
        and not iso,
    }
