"""A damaged raw-OCR cache file must fall back to real OCR, never crash or change a result."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from ocr import engine
from ocr.cache import CachedOcr, read_cached_items

IMAGE = np.arange(100, dtype=np.uint8).reshape(10, 10)
GOOD = {
    "rec_texts": ["12.5", "30"],
    "rec_scores": [0.99, 0.98],
    "rec_polys": [[[0, 0], [1, 0], [1, 1], [0, 1]], [[2, 0], [3, 0], [3, 1], [2, 1]]],
}


class Model:
    def __init__(self):
        self.calls = 0

    def predict(self, image):
        self.calls += 1
        return [json.loads(json.dumps(GOOD))]


def damage_scores_nan(page):
    page["rec_scores"][0] = float("nan")


def damage_scores_huge(page):
    page["rec_scores"][0] = 10**400


def damage_poly_huge(page):
    page["rec_polys"][0][0][0] = 10**400


def damage_short(page):
    page["rec_scores"] = []
    page["rec_polys"] = page["rec_polys"][:1]


@pytest.mark.parametrize(
    "damage", [damage_scores_nan, damage_scores_huge, damage_poly_huge, damage_short]
)
def test_malformed_page_is_a_miss(tmp_path, damage):
    model = Model()
    CachedOcr(tmp_path, lambda: model).predict(IMAGE)
    path = next(tmp_path.glob("*.json"))
    saved = json.loads(path.read_text())
    damage(saved["result"][0])
    path.write_text(json.dumps(saved))
    model.calls = 0
    result = CachedOcr(tmp_path, lambda: model).predict(IMAGE)
    assert model.calls == 1
    assert result == [GOOD]


def test_deeply_nested_file_is_a_miss(tmp_path):
    model = Model()
    CachedOcr(tmp_path, lambda: model).predict(IMAGE)
    next(tmp_path.glob("*.json")).write_text("[" * 100000 + "]" * 100000)
    model.calls = 0
    assert CachedOcr(tmp_path, lambda: model).predict(IMAGE) == [GOOD]
    assert model.calls == 1


def test_deeply_nested_items_file_is_rejected(tmp_path):
    path = tmp_path / "items.json"
    path.write_text("[" * 100000 + "]" * 100000)
    assert read_cached_items(path, "digest") is None


@pytest.mark.parametrize("bad", [object(), {"rec_text": "1", "rec_score": 10**400}])
def test_unreadable_vertical_result_keeps_the_first_reading(bad):
    page = np.full((300, 300, 3), 255, np.uint8)
    page[20:180, 40:60] = 0
    items = [{"text": "1.25", "confidence": 0.5,
              "bbox": {"x0": 40, "y0": 20, "x1": 60, "y1": 180}}]
    ocr = SimpleNamespace(
        paddlex_pipeline=SimpleNamespace(
            text_rec_model=lambda images, **options: iter([bad] * len(images))
        )
    )
    assert engine._read_vertical_words(ocr, page, items, None) == {}


def _items_file(tmp_path, **override):
    item = {"text": "1.25", "confidence": 0.9,
            "bbox": {"x0": 0, "y0": 0, "x1": 5, "y1": 5}}
    item.update(override)
    path = tmp_path / "items.json"
    path.write_text(json.dumps({"source_digest": "d", "items": [item]}))
    return path


def test_valid_items_file_is_read(tmp_path):
    assert read_cached_items(_items_file(tmp_path), "d")[0]["text"] == "1.25"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 10**400])
@pytest.mark.parametrize("field", ["confidence", "bbox"])
def test_items_file_with_unusable_number_is_rejected(tmp_path, field, value):
    bad = value if field == "confidence" else {"x0": 0, "y0": 0, "x1": value, "y1": 5}
    assert read_cached_items(_items_file(tmp_path, **{field: bad}), "d") is None
