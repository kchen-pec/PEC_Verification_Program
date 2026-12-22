"""Ensure only selected pages enter extraction, including the BOM restriction."""

import json
import tempfile
import unittest
from pathlib import Path

import pymupdf

from pipeline.project import dimension_candidates, prepare_project


class ProjectTests(unittest.TestCase):

    def test_candidates_use_the_main_size_reader_and_never_guess(self):
        read = lambda text: [
            (c["value"], c["quantity"])
            for c in dimension_candidates([{"text": text, "confidence": None}])
        ]
        for text, expected in {
            "Ø22,3": [(22.3, 1)],
            "(4) Ø.22": [(0.22, 4)],
            "2 HOLES Ø.88": [(0.88, 2)],
            "1-3/16": [(1.1875, 1)],
            "92 x 45.5 mm": [(92, 1), (45.5, 1)],
            "5'-6\"": [(None, 1)],  # kept for review, not read as 6
            "3/0": [(None, 1)],
            "25": [],
            "REVISION 1.2": [],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(read(text), expected)

    def test_multipage_part_requires_valid_explicit_page_selection_before_output(
        self,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "parts").mkdir()
            for name in ("bom.pdf", "panel.pdf"):
                with pymupdf.open() as document:
                    document.new_page().insert_text((72, 72), "Drawing")
                    document.save(root / name)
            with pymupdf.open() as document:
                document.new_page().insert_text((72, 72), "Page one")
                document.new_page().insert_text((72, 72), "Page two")
                document.save(root / "parts" / "part.pdf")
            config = {
                "parts_dir": "parts",
                "bom": {"pdf": "bom.pdf", "pages": [1]},
                "panel": {"pdf": "panel.pdf", "pages": [1]},
            }
            config_path = root / "project.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")

            with self.assertRaisesRegex(
                ValueError, "Specify unique 1-based PDF pages"
            ):
                prepare_project(
                    config_path, root / "no-pages", native_only=True
                )
            self.assertFalse((root / "no-pages").exists())

            config["part_pages"] = {"part.pdf": [2, 2]}
            config_path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(
                ValueError, "Specify unique 1-based PDF pages"
            ):
                prepare_project(
                    config_path, root / "duplicate-pages", native_only=True
                )
            self.assertFalse((root / "duplicate-pages").exists())

            config["part_pages"]["part.pdf"] = [2]
            config_path.write_text(json.dumps(config), encoding="utf-8")
            target = prepare_project(
                config_path, root / "valid-selection", native_only=True
            )
            output = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(output["documents"][-1]["pages"][0]["page"], 2)

    def test_missing_parts_directory_fails_before_creating_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_path = root / "project.json"
            config_path.write_text(
                json.dumps(
                    {
                        "parts_dir": "does-not-exist",
                        "bom": {"pdf": "bom.pdf", "pages": [1]},
                        "panel": {"pdf": "panel.pdf", "pages": [1]},
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(
                ValueError, "Parts folder does not exist"
            ):
                prepare_project(config_path, root / "output", native_only=True)
            self.assertFalse((root / "output").exists())

    def test_wiring_pages_are_excluded(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "parts").mkdir()
            for name, labels in (
                (
                    "bom.pdf",
                    [
                        "BOM item 1",
                        "WIRING MUST NOT BE EXTRACTED",
                        "Layout device NP1",
                    ],
                ),
                ("panel.pdf", ["Panel diameter .50"]),
                ("parts/part.pdf", ["Part diameter .50"]),
            ):
                with pymupdf.open() as document:
                    for label in labels:
                        document.new_page().insert_text((72, 72), label)
                    document.save(root / name)
            config = {
                "parts_dir": "parts",
                "bom": {"pdf": "bom.pdf", "pages": [1]},
                "panel": {"pdf": "panel.pdf", "pages": [1]},
                "layout": {"pdf": "bom.pdf", "pages": [3]},
            }
            config_path = root / "project.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            target = prepare_project(
                config_path, root / "results", native_only=True
            )
            result = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(
                [page["page"] for page in result["documents"][0]["pages"]], [1]
            )
            self.assertNotIn(
                "WIRING MUST NOT BE EXTRACTED",
                target.read_text(encoding="utf-8"),
            )
            self.assertEqual(result["documents"][2]["role"], "layout")
            self.assertEqual(
                result["documents"][2]["pages"][0]["measurement_candidates"], []
            )
            candidate = result["documents"][1]["pages"][0][
                "measurement_candidates"
            ][0]
            self.assertIsNone(candidate["unit"])
            self.assertFalse(candidate["verified"])
            self.assertEqual(candidate["source"]["page"], 1)
            with self.assertRaisesRegex(ValueError, "already exists"):
                prepare_project(config_path, root / "results", native_only=True)
            config["bom"]["pages"] = [4]
            config_path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "1-based PDF pages"):
                prepare_project(config_path, root / "invalid", native_only=True)
            self.assertFalse((root / "invalid").exists())


if __name__ == "__main__":
    unittest.main()
