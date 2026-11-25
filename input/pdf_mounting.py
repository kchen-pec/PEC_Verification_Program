"""Explicit mounting scopes, separate from model and dimensional approval."""

import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile

from config import CUTOUT_KEYWORDS
from parsing.pdf_dimensions import parse_annotation


def validate_area(area, bounds=None):
    if (
        not isinstance(area, dict)
        or type(area.get('page')) is not int
        or area['page'] < 1
    ):
        raise ValueError('Choose a valid mounting page.')
    box = area.get('bbox')
    if (
        not isinstance(box, (list, tuple))
        or len(box) != 4
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in box)
        or box[0] < 0
        or box[1] < 0
        or box[2] - box[0] < 1
        or box[3] - box[1] < 1
        or area.get('unit') not in (None, 'inch', 'mm')
    ):
        raise ValueError(
            'Draw a mounting area inside the page, including its dimensions.'
        )
    if bounds is not None and (box[2] > bounds[0] or box[3] > bounds[1]):
        raise ValueError('The mounting area is outside the PDF page.')
    return dict(page=area['page'], bbox=list(box), unit=area.get('unit'))


def suggest_area(items, width, height):
    """Suggest a label neighborhood; it is never applied without confirmation."""
    labels = []
    for item in items:
        text = ' '.join(
            re.sub(
                r'CUT\s*-\s*OUT', 'CUTOUT', item.get('text', '').upper()
            ).split()
        )
        box = item.get('bbox')
        if (
            len(text) <= 100
            and box
            and any(
                re.search(r'\b' + re.escape(keyword) + r'\b', text)
                for keyword in CUTOUT_KEYWORDS
            )
        ):
            if not any(
                abs(box[0] - b[0]) < 5 and abs(box[1] - b[1]) < 5
                for b in labels
            ):
                labels.append(box)
    if len(labels) != 1:
        return None
    x0, y0, x1, y1 = labels[0]
    if y0 > height / 2:
        nearby = [labels[0]]
        for item in items:
            parsed = parse_annotation(item.get('text', ''))
            box = item.get('bbox')
            if (
                box
                and parsed
                and parsed.get('value') is not None
                and not parsed.get('bare_integer')
                and not parsed.get('parse_incomplete')
            ):
                if (
                    abs((box[0] + box[2] - x0 - x1) / 2) < width * 0.18
                    and abs((box[1] + box[3] - y0 - y1) / 2) < height * 0.15
                ):
                    nearby.append(box)
        if len(nearby) > 2:
            pad = max(10, y1 - y0)
            return [
                max(0, min(b[0] for b in nearby) - pad),
                max(0, min(b[1] for b in nearby) - pad),
                min(width, max(b[2] for b in nearby) + pad),
                min(height, max(b[3] for b in nearby) + pad),
            ]
    # Headings above a diagram need room for its geometry and dimension table.
    return [
        max(0, x0 - width * 0.18),
        max(0, y0 - height * 0.1),
        width,
        min(height, y1 + height * 0.52),
    ]


def _area_path(digest, identity, directory=None):
    key = hashlib.sha256(
        json.dumps([digest, identity], sort_keys=True).encode()
    ).hexdigest()
    root = (
        Path(directory)
        if directory is not None
        else (
            Path(
                os.environ.get('LOCALAPPDATA')
                or Path.home() / 'AppData' / 'Local'
            )
            / 'PanelPartVerification'
            / 'mounting-areas'
        )
    )
    return root / f'{key}.json'


def load_area(digest, identity, directory=None):
    try:
        saved = json.loads(
            _area_path(digest, identity, directory).read_text(encoding='utf-8')
        )
        if (
            saved['version'] == 1
            and saved['sha256'] == digest
            and saved['identity'] == identity
        ):
            return validate_area(saved['area'])
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def save_area(digest, identity, area, directory=None):
    path = _area_path(digest, identity, directory)
    if area is None:
        path.unlink(missing_ok=True)
        return
    area = validate_area(area)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(
                dict(version=1, sha256=digest, identity=identity, area=area),
                stream,
            )
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def part_identity(row):
    bom = row['bom']
    return {
        key: bom.get(key) or '' for key in ('part_number', 'manufacturer_info')
    }
