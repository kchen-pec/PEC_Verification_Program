"""Regression checks for BOM reference lookup and W-number search rules."""

import tempfile
import unittest
from pathlib import Path

import pymupdf

from input.bom_lookup import candidate_matches, find_bom_pdfs, read_bom_rows
from test_bom_pdf_inventory import make_bom_headers


class BomLookupTests(unittest.TestCase):

    def test_reads_source_rows_and_searches_manufacturer_for_w_numbers(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bom = root / "bom.pdf"
            with pymupdf.open() as document:
                page = document.new_page(width=800, height=600)
                make_bom_headers(page)
                for x, y, value in (
                    (310, 70, "ENGINEERING BILL OF MATERIAL"),
                    (55, 172, "37"),
                    (108, 172, "1"),
                    (156, 172, "THERMOSTAT"),
                    (360, 172, "W-667-519"),
                    (459, 172, "23"),
                    (561, 172, "STEGO - 01170.9-00"),
                    (55, 210, "97"),
                    (108, 210, "1"),
                    (156, 210, "CONTROL SWITCH"),
                    (360, 210, "73-253-913-001"),
                    (459, 210, "01"),
                    (561, 210, "ELECTROSWITCH - 74202D"),
                ):
                    page.insert_text((x, y), value)
                document.save(bom)
            (root / "vendor").mkdir()
            (root / "drawings").mkdir()
            (root / "vendor" / "STEGO 01170.9-00 thermostat.pdf").touch()
            (root / "vendor" / "W-667-519 unrelated.pdf").touch()
            (root / "drawings" / "73-253-913-001-01 switch.pdf").touch()

            rows, errors, count = find_bom_pdfs(
                bom, [root / "vendor", root / "drawings"]
            )

            self.assertEqual((len(rows), count, errors), (2, 3, []))
            self.assertEqual(rows[0]["page"], 1)
            self.assertEqual(rows[0]["manufacturer_info"], "STEGO - 01170.9-00")
            self.assertEqual(len(rows[0]["candidates"]), 2)
            self.assertTrue(any("STEGO" in c['path'] for c in rows[0]['candidates']))
            self.assertTrue(any("W-667-519" in c['path'] for c in rows[0]['candidates']))
            self.assertEqual(len(rows[1]["candidates"]), 1)
            self.assertIn("73-253-913-001", rows[1]["candidates"][0]["path"])

    def test_partial_model_needs_distinct_filename_token(self):
        row = {
            "part_number": "W-654-943",
            "manufacturer_info": "ABB - CL-100R",
        }
        paths = [
            Path("ABB 997D100 Rev B.pdf"),
            Path("ABB CL-100R pilot light.pdf"),
        ]
        matches = candidate_matches(row, paths)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["path"], str(paths[1]))

    def test_w_part_number_and_manufacturer_model_are_both_searched(self):
        row = {
            "part_number": "ABW-12345",
            "manufacturer_info": "STEGO - 01170.9-00",
        }
        paths = [Path("ABW-12345.pdf"), Path("STEGO 01170.9-00.pdf")]
        self.assertEqual(
            [match["path"] for match in candidate_matches(row, paths)],
            [str(paths[0]), str(paths[1])],
        )

    def test_model_family_and_generic_part_codes_do_not_create_false_matches(
        self,
    ):
        vendor_row = {
            "part_number": "W-642-698",
            "manufacturer_info": "ABB - AF09-30-01-12",
        }
        vendor_paths = [
            Path("ABB AF09-22-00-14 datasheet.pdf"),
            Path("ABB AF09-30-01-12 datasheet.pdf"),
        ]
        self.assertEqual(
            [
                match["path"]
                for match in candidate_matches(vendor_row, vendor_paths)
            ],
            [str(vendor_paths[1])],
        )
        generic_row = {"part_number": "HMI", "manufacturer_info": ""}
        matches = candidate_matches(
            generic_row, [Path("ABB MSM HMI Power Panel.pdf")]
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["lookup_kind"], "keyword")
        self.assertLess(matches[0]["score"], 85)

    def test_manufacturer_and_trailing_model_number_can_match_short_filename(
        self,
    ):
        row = {
            "part_number": "W-626-128",
            "manufacturer_info": "TRUMETER - P12-4916",
        }
        matches = candidate_matches(
            row,
            [Path("Trumeter Counter 4916.pdf"), Path("Other Counter 4916.pdf")],
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["score"], 70)

    def test_internal_number_can_also_find_supplier_document_by_full_model(
        self,
    ):
        row = {
            "part_number": "X-001-078",
            "manufacturer_info": "WEIDMULLER - 1478100000",
        }
        matches = candidate_matches(
            row,
            [Path("Weidmuller Type 1478100000 Power Supply.pdf")],
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["score"], 100)

    def test_model_family_is_lower_ranked_and_exact_variant_has_priority(self):
        row = {
            "part_number": "W-518-326",
            "manufacturer_info": "KANSON - 1510-C-3-B",
        }
        matches = candidate_matches(
            row,
            [
                Path("Kanson 1510 Spec Sheet.pdf"),
                Path("Kanson 1510-C-3-B relay.pdf"),
            ],
        )
        self.assertEqual([match["score"] for match in matches], [100, 40])

    def test_full_model_does_not_match_longer_variant(self):
        row = {
            "part_number": "W-642-698",
            "manufacturer_info": "ABB - AF09-30-01-12",
        }
        matches = candidate_matches(
            row, [Path("ABB AF09-30-01-123 contactor.pdf")]
        )
        self.assertEqual(matches, [])

    def test_scanned_or_wrong_bom_layout_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "scanned.pdf"
            with pymupdf.open() as document:
                document.new_page()
                document.save(path)
            with self.assertRaisesRegex(ValueError, "not a searchable"):
                read_bom_rows(path)


if __name__ == "__main__":
    unittest.main()


def test_catalogue_family_codes_find_configured_parts(tmp_path):
    # Westport: C3controls MRL125DLB (B = blue) is printed as MRL125DL in the
    # catalogue; Vulcan OS1408-400B is filed as "Vulcan OS14.pdf".
    import pymupdf
    from input.bom_lookup import _model_fallbacks, candidate_matches
    from input.pdf_search import search_pdf_text

    assert _model_fallbacks('MRL125DLB- MPLLBE')[1] == 'MRL125DL'
    assert _model_fallbacks('E10T106AS')[1] is None

    series = tmp_path / 'Vulcan OS14.pdf'
    other = tmp_path / 'Acme OS14.pdf'
    for path in (series, other):
        with pymupdf.open() as doc:
            doc.new_page()
            doc.save(path)
    heater = dict(part_number='W-653-400', manufacturer_info='VULCAN - OS1408-400B',
                  description='STRIP HEATER')
    hits = candidate_matches(heater, [str(series), str(other)])
    assert [(Path(h['path']).name, h['score']) for h in hits] == [('Vulcan OS14.pdf', 40)]

    catalogue = tmp_path / 'C3Controls 16mm Indicating Light.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), 'c3controls indicating lights MRL125DL 125V')
        doc.save(catalogue)
    lamp = dict(bom=dict(part_number='W-654-923', manufacturer_info='C3CONTROLS - MRL125DLB- MPLLBE',
                         description='LED LAMP, INDICATING, BLUE'), candidates=[])
    search_pdf_text([lamp], [catalogue], tmp_path / 'text.sqlite')
    assert [(c['score'], c['matched_terms'], c['lookup_kind']) for c in lamp['candidates']] == [
        (70, ['MRL125DL'], 'model_family')]  # a family reference, never the exact part
