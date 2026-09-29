"""Conservative parsing of complete engineering annotations, not arbitrary numbers."""

import re
from fractions import Fraction

NUMBER = r'(?:\d+[ -]\d+/\d+|\d+/\d+|\d*\.\d+|\d+)'
UNIT = r'(?:mm|cm|inches|inch|in\.?|["″])'
VALUE = re.compile(
    rf'^(?P<prefix>[Ø⌀∅Φ]|DIA\.?|R)?\s*(?P<number>{NUMBER})\s*(?P<unit>{UNIT})?(?P<rest>.*)$',
    re.I,
)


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
        r'(?:ALL\s*)?DIMENSIONS\s*(?:ARE\s*)?IN\s*(MILLIMETERS|MILLIMETRES|MM|INCHES|INCH)\b',
        text,
        re.I,
    )
    units = {
        'mm' if m.upper().startswith(('MM', 'MILLI')) else 'inch'
        for m in matches
    }
    return next(iter(units)) if len(units) == 1 else None


def alternate_units(text):
    """Only use an explicit drawing legend to interpret parenthesized units."""
    matches = re.findall(
        r'DIMENSIONS\s*(?:ARE\s*)?IN\s*(?:MILLIMETERS|MILLIMETRES|MM)\s*\(\s*(INCHES|INCH|IN)\s*\)',
        text,
        re.I,
    )
    return 'inch' if matches and declared_units(text) == 'mm' else None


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
    parenthesized = text.startswith('(') and text.endswith(')')
    if parenthesized:
        text = text[1:-1].strip()
        # Parentheses alone do not establish a unit or conversion factor.
        default_unit = alternate_unit
    quantity = 1
    q = re.match(r'^(\d+)\s*[Xx]\s*(?=[Ø⌀∅ΦRM#\d.])', text)
    if q:
        quantity, text = int(q[1]), text[q.end() :]
    suffix = re.search(r'\s+(\d+)\s*(?:PLCS?|PLACES|HOLES)\.?$', text, re.I)
    if suffix:
        quantity, text = int(suffix[1]), text[: suffix.start()].rstrip(' ,;')
    # Quantity notes commonly follow the diameter marker, for example
    # ".125 DIA., 2 HOLES". Remove the quantity before classifying the suffix.
    suffix_diameter = bool(re.search(r'\s+(?:DIA\.?|DIAMETER)$', text, re.I))
    if suffix_diameter:
        text = 'Ø ' + re.sub(r'\s+(?:DIA\.?|DIAMETER)$', '', text, flags=re.I)
    # These suffixes describe an explicit linear size, not unrelated prose.
    descriptor = re.search(r'\s+(?:LETTERING|THK(?:\s+SHT\.?)?)$', text, re.I)
    if descriptor:
        text = text[: descriptor.start()].rstrip(' ,;')
    reference = bool(re.search(r'\bREF\.?$', text, re.I)) or (
        parenthesized and not alternate_unit
    )
    text = re.sub(r'\s*(?:REF|TYP)\.?$', '', text, flags=re.I).strip()
    # Threads are never interpreted as a linear value or a tolerance.
    if re.fullmatch(
        r'(?:M\d+(?:\.\d+)?\s*[xX]\s*\d+(?:\.\d+)?|(?:#\d+|\d+/\d+|\d+)-\d+\s*(?:UNC|UNF|UNEF))(?:\s*-?\s*\d[ABH])?',
        text,
        re.I,
    ):
        return {
            'category': 'thread',
            'thread': text.upper(),
            'quantity': quantity,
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
    except (ValueError, ZeroDivisionError):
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
                'unit': unit_name(dual[2] or dual[4])
                or (alternate_unit if dual[3] else None),
            }
        except (ValueError, ZeroDivisionError):
            return None
        rest = rest[: dual.start()].strip()
    symmetric = re.fullmatch(rf'\+/-\s*({NUMBER})\s*({UNIT})?', rest, re.I)
    asymmetric = re.fullmatch(rf'\+\s*({NUMBER})\s*/?\s*-\s*({NUMBER})', rest)
    if symmetric:
        try:
            tolerance = {
                'plus': numeric(symmetric[1]),
                'minus': numeric(symmetric[1]),
                'unit': unit_name(symmetric[2]),
            }
        except (ValueError, ZeroDivisionError):
            return None
    elif asymmetric:
        try:
            tolerance = {
                'plus': numeric(asymmetric[1]),
                'minus': numeric(asymmetric[2]),
                'unit': None,
            }
        except (ValueError, ZeroDivisionError):
            return None
    elif re.fullmatch(rf'\ufffd\s*{NUMBER}', rest):
        # The nominal value is readable, but the missing symbol may be a
        # tolerance operator. Preserve the uncertainty rather than invent it.
        tolerance = {'unresolved': rest}
    elif rest and rest not in {'°', 'DEG'}:
        return None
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
        else unit_name(match['unit']) or default_unit
    )
    return {
        'category': category,
        'value': value,
        'unit': unit,
        'quantity': quantity,
        'display_value': raw,
        'tolerance': tolerance,
        'alternate': alternate,
        'reference': reference,
        'explicit_unit': bool(match['unit']),
        'parenthesized': parenthesized,
        **(
            {'parse_incomplete': True}
            if tolerance and 'unresolved' in tolerance
            else {}
        ),
        'bare_integer': match['number'].isdigit()
        and not prefix
        and not match['unit']
        and not rest,
    }
