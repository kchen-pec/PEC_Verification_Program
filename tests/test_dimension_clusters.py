"""Regression checks for OCR dimension clustering."""

import unittest

from detection.regions import find_dimension_cluster


class DimensionClusterTests(unittest.TestCase):
    """Check connected dimension groups and their boundaries."""

    def test_transitive_neighbors_join_without_merging_distant_group(self):
        items = [
            self._dimension("1.00", 0),
            self._dimension("2.00", 9),
            self._dimension("3.00", 18),
            self._dimension("4.00", 100),
            self._dimension("5.00", 109),
        ]

        result = find_dimension_cluster(
            items, distance_threshold=10, min_dimensions=2
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["items"], items[:3])
        self.assertEqual(result["bbox"], {"x0": 0, "y0": 0, "x1": 20, "y1": 2})

    @staticmethod
    def _dimension(text, x):
        return {
            "text": text,
            "bbox": {"x0": x, "y0": 0, "x1": x + 2, "y1": 2},
        }


if __name__ == "__main__":
    unittest.main()
