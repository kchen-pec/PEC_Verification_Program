"""Units written on the drawing decide size limits and value units."""

from grouping.details import _invalid_reason
from parsing.pdf_dimensions import parse_annotation


def diameter(value, unit):
    return {'category': 'diameter', 'display_numeric_value': value, 'unit': unit}


def test_mm_pushbutton_hole_is_not_rejected_as_too_large():
    assert _invalid_reason(diameter(22.5, 'mm')) is None
    assert _invalid_reason(diameter(22.5, 'inch')) is not None
    assert _invalid_reason(diameter(600, 'mm')) is not None


def test_unit_after_symmetric_tolerance_applies_to_the_value():
    item = parse_annotation('10.5 ± 0.1 mm', 'inch')
    assert (item['value'], item['unit'], item['explicit_unit']) == (10.5, 'mm', True)
    assert item['tolerance']['unit'] == 'mm'
    assert parse_annotation('10.5 ± 0.1', 'inch')['unit'] == 'inch'


def test_failed_progress_save_keeps_previous_file(tmp_path):
    import json

    import pytest

    from output.serialization import save_progress

    target = tmp_path / 'progress.json'
    save_progress({'pages': [1]}, target)
    with pytest.raises(TypeError):
        save_progress({'pages': [object()]}, target)  # fails mid-write
    assert json.loads(target.read_text(encoding='utf-8')) == {'pages': [1]}
    assert [p.name for p in tmp_path.iterdir()] == ['progress.json']


def test_one_bad_saved_review_row_does_not_hide_the_others(tmp_path):
    import json

    from comparison.pdf_match_memory import _connect, read_reviews

    identity, digest = 'a' * 64, 'b' * 64
    good = {
        'status': 'approved', 'path': 'part.pdf', 'model': 'X1',
        'revision': '', 'review_note': 'checked', 'pages': [1],
        'checked_at': '2026-11-25T10:00:00+00:00',
        'part_identity': identity, 'sha256': digest,
    }
    store = tmp_path / 'reviews.sqlite'
    connection = _connect(store)
    with connection:
        connection.execute('INSERT INTO pdf_reviews VALUES (?,?,?)',
                           (identity, digest, json.dumps(good)))
        connection.execute('INSERT INTO pdf_reviews VALUES (?,?,?)',
                           ('c' * 64, digest, '{"status": "old-schema"}'))
    connection.close()
    assert read_reviews(store) == {identity: [good]}
