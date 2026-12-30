"""Random part drawings with a known answer: a wrong part never matches clean.

Every number put near a CUTOUT label is at least as far from it as the size
the label is for, so a person could always tell, or see that it is unclear.
"""
import random

import pymupdf
import pytest

from comparison.detail_part import clean_match
from comparison.report_verification import compare_record
from input.pdf_dimensions import extract_pdf_dimensions

LABELS = ['CUTOUT', 'CUT OUT', 'CUT-OUT', 'PANEL CUTOUT', 'PANEL CUT-OUT']
WORDS = [
    'BODY {}', 'BEZEL {}', '{} DEPTH', '{} MAX', 'OVERALL {}', '{} C-C',
    '{} FROM CUTOUT', 'CUTOUT DEPTH {}', 'PANEL THICKNESS {}', '({})',
]


def width(text, size=10):
    return pymupdf.Font('helv').text_length(text, fontsize=size)


def panel_size(category, value, quantity=1, feature=None):
    return {
        'category': category, 'value': value, 'unit': 'inch',
        'quantity': quantity, 'feature': feature,
        'display_value': f'{value}"', 'verified': True,
        'source': {'type': 'DXF', 'handle': f'{category}{value}'},
    }


def drawing(seed, extra=True):
    """One made-up drawing, or None when its numbers are too close to tell."""
    r = random.Random(seed)
    round_hole = r.random() < 0.45
    label = r.choice(LABELS)
    panel_label = r.random() < 0.75

    def number():
        return round(r.uniform(0.6, 9), 2)

    def printed(value, diameter):
        return ('Ø' if diameter else '') + r.choice(
            [f'{value:.2f}"', f'{value:.3f}"', f'{value:.2f}', f'{value:.2f} in']
        )

    need = [number()] if round_hole else [number(), number()]
    if not round_hole and abs(need[0] - need[1]) < 0.3:
        return None
    true, wrong = list(need), r.random() < 0.7
    holes = r.random() < 0.5
    wrong_holes = wrong and holes and r.random() < 0.5
    if wrong and not wrong_holes:
        i = r.randrange(len(true))
        true[i] = round(true[i] * r.choice([0.7, 0.8, 1.2, 1.35]), 2)
        if any(abs(true[i] - n) < 0.1 for n in need):
            return None
    panel = [
        panel_size(
            'diameter' if round_hole else 'linear', n,
            feature='cutout' if panel_label else None,
        )
        for n in need
    ]
    texts, boxes = [], []

    def put(x, y, text, size=10):
        box = (x, y - 0.8 * size, x + width(text, size), y + 0.2 * size)
        if box[0] < 5 or any(
            box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3]
            for b in boxes
        ):
            return
        boxes.append(box)
        texts.append((x, y, text, size))

    style = r.choice(
        ['under', 'over', 'beside', 'before', 'oneline']
        + ([] if round_hole else ['pairline', 'pairunder'])
    )
    gap = r.choice([3, 5, 7, 9, 11, 14])  # between a label and its size
    drop = r.choice([10, 12, 14])
    labels = []  # (x, y, width, nearest allowed gap)
    if style in ('pairline', 'pairunder'):
        text = f'{printed(true[0], 0)} x {printed(true[1], 0)}'
        if style == 'pairline':
            put(150, 150, f'{label} {text}')
            labels.append((150, 150, width(label), 3))
        else:
            put(150, 150, text)
            put(150, 150 + drop, label)
            labels.append((150, 150 + drop, width(label), drop - 10))
    else:
        shift = r.choice([0, 150])
        for k, value in enumerate(true):
            x, y, text = 150 + 260 * k, 150 + shift * k, printed(value, round_hole)
            if style == 'oneline':
                first = r.random() < 0.5
                put(x, y, f'{label} {text}' if first else f'{text} {label}')
                at = x if first else x + width(f'{text} ')
                labels.append((at, y, width(label), 3))
            elif style == 'under':
                put(x, y, text)
                put(x, y + drop, label)
                labels.append((x, y + drop, width(label), drop - 10))
            elif style == 'over':
                put(x, y, label)
                put(x, y + drop, text)
                labels.append((x, y, width(label), drop - 10))
            elif style == 'beside':
                put(x, y, text)
                put(x + width(text) + gap, y, label)
                labels.append((x + width(text) + gap, y, width(label), gap))
            else:
                put(x, y, label)
                put(x + width(label) + gap, y, text)
                labels.append((x, y, width(label), gap))
    if holes:
        hole, count = round(r.uniform(0.1, 0.3), 2), r.choice([2, 4])
        panel.append(panel_size('diameter', hole, count))
        if wrong_holes and r.random() < 0.5:
            count = 6 - count
        elif wrong_holes:
            hole = round(hole + 0.15, 2)
        place = r.choice(['line', 'before', 'above', 'brackets'])
        tolerance = r.choice(['', '', ' ±.005'])
        if place in ('line', 'brackets'):
            prefix = f'({count}X)' if place == 'brackets' else f'{count}X'
            put(560, 430, f'{prefix} Ø{hole:.2f}"{tolerance}')
        else:
            put(560, 430, f'Ø{hole:.2f}"{tolerance}')
            put(*((535, 430) if place == 'before' else (560, 418)), f'{count}X')

    # The panel's own numbers printed for something else, and random ones.
    others = [printed(n, round_hole) for n in need if n not in true]
    others += [printed(number(), r.random() < 0.3) for _ in range(r.randrange(4))]
    if extra and wrong and not round_hole and r.random() < 0.5:
        others[:1] = [f'{printed(need[0], 0)} x {printed(need[1], 0)}']
    others += r.sample(['120', '1.21/1.19', '4X', '45°', 'R.25'], r.randrange(2))
    for text in others:
        x, y, wide, nearest = r.choice(labels)
        size = r.choice([10, 10, 10, 7, 14])
        away = nearest + r.choice([0, 1, 3, 6, 10, 16, 25])
        off = r.choice([-6, 0, 0, 5])
        place = r.choice(['far', 'word', 'left', 'right', 'above', 'below'])
        if place == 'far':
            put(r.randrange(60, 480), r.randrange(450, 700), text, size)
        elif place == 'word':
            put(
                r.randrange(60, 350), r.randrange(450, 700),
                r.choice(WORDS).format(text), size,
            )
        elif place == 'left':
            put(x - away - width(text, size), y + off, text, size)
        elif place == 'right':
            put(x + wide + away, y + off, text, size)
        elif place == 'above':
            put(x + off, y - 8 - away - 0.2 * size, text, size)
        else:
            put(x + off, y + 2 + away + 0.8 * size, text, size)
    return {
        'panel': panel, 'texts': texts, 'wrong': wrong, 'style': style,
        'need': need, 'true': true, 'panel_label': panel_label,
        'turned': r.random() < 0.2,
        'holes': holes, 'wrong_holes': wrong_holes,
    }


def check(case, path):
    doc = pymupdf.open()
    page = doc.new_page(width=800, height=800)
    for x, y, text, size in [
        *case['texts'], (60, 770, 'ALL DIMENSIONS IN INCHES', 8)
    ]:
        if case['turned']:
            page.insert_text((y, 790 - x), text, fontsize=size, rotate=90)
        else:
            page.insert_text((x, y), text, fontsize=size)
    doc.save(str(path))
    doc.close()
    part = extract_pdf_dimensions(str(path), 'P', ocr_mode='never')
    return part, compare_record(
        {'details': {'A': {'measurements': case['panel']}}},
        {'part': part, 'report_row': {'part_number': 'P', 'detail': 'A'}},
        comparison_mode='displayed_values', comparison_scope='all',
    )['results']['A']


# Wrong parts that matched clean before a label went to the closest number.
FOUND = [
    210000014, 210000142, 210000500, 210000542,
    210001100, 210002170, 210004403, 210004539, 440001836,
    # A wrong pair by the label, or joined to its line by the PDF reader.
    510001455, 520002466, 540000090, 540005960, 550000229, 510007935, 520003478,
]


@pytest.mark.parametrize('seed', FOUND)
def test_wrong_parts_found_earlier_stay_caught(tmp_path, seed):
    case = drawing(seed, extra=seed > 300000000)
    assert case['wrong']
    assert not clean_match(check(case, tmp_path / 'part.pdf')[1])


@pytest.mark.parametrize('start', range(0, 400, 100))
def test_a_wrong_part_never_matches_clean(tmp_path, start):
    right = 0
    for seed in range(start, start + 100):
        case = drawing(seed)
        if case is None:
            continue
        result = check(case, tmp_path / f'{seed}.pdf')[1]
        if case['wrong']:
            assert not clean_match(result), (seed, case)
            # An unlabelled hole never matches clean, so ask more of it.
            if case['wrong_holes']:
                assert not result['requirements_satisfied'], (seed, case)
        else:
            right += clean_match(result)
    assert right  # a rule that labels nothing would pass the check above
