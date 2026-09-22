"""Parsing and transport tests for the optional LocateAnything demo."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from copilot.locate_anything import locate, parse_detections


class _Response:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.value).encode("utf-8")


class LocateAnythingTests(unittest.TestCase):
    def test_parses_tokenized_and_comma_boxes(self):
        answer = ("<ref>DETAIL A</ref><box><100><200><600><800></box> "
                  "<ref>ITEM 6</ref><box>200, 300, 400, 500</box>")
        detections = parse_detections(answer, 2000, 1000)
        self.assertEqual(detections[0]["bbox_pixels"], [200.0, 200.0, 1200.0, 800.0])
        self.assertEqual(detections[1]["label"], "ITEM 6")
        self.assertTrue(all(item["verified"] is False for item in detections))

    def test_endpoint_result_is_always_review(self):
        answer = "<ref>MK.003</ref><box><100><100><300><300></box>"
        reply = {"choices": [{"message": {"content": answer}}]}
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / "detail.png"
            Image.new("RGB", (100, 200), "white").save(image)
            with patch("copilot.locate_anything.urlopen", return_value=_Response(reply)) as mocked:
                result = locate(image, endpoint="http://internal-model/v1", query="MK labels")
        self.assertEqual(result["status"], "REVIEW")
        self.assertEqual(result["detections"][0]["label"], "MK.003")
        self.assertFalse(result["detections"][0]["verified"])
        self.assertEqual(mocked.call_args.args[0].full_url,
                         "http://internal-model/v1/chat/completions")

    def test_invalid_boxes_are_ignored(self):
        self.assertEqual(parse_detections("<box><900><100><200><300></box>", 10, 10), [])


if __name__ == "__main__":
    unittest.main()
