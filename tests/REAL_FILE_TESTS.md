# Real drawing regression tests

Run from the PEC folder:

```powershell
.\venv\Scripts\python.exe -m unittest tests.test_real_file_workflow -v
```

The suite loads actual files captured from `review-decisions(8).json`:

| Source | Expected behavior |
| --- | --- |
| 73-454-699-02-03 Swing Panels DXF | Extract DETAIL requirements from CAD entities |
| Trumeter Type 4916 PDF and reviewed decisions | DETAIL C cutout passes with 1.46 and 1.01 inches |
| SEL-2411 PDF and reviewed decisions | DETAIL A cutout passes with 5.47 and 7.36 inches |
| Series 24 control-switch PDF and reviewed decisions | 0.88 diameter matches, but other DETAIL D requirements remain missing |

Checks also cover wrong-part comparisons, mismatched review identity, removal of an approved dimension, equivalent metric values, assignment changes preserving another detail's PASS, and extraction across all pages of a combined PDF made from the three actual datasheets.

`fixtures/real_drawings/manifest.json` records original paths and SHA-256 hashes. Tests read only the captured copies; original Downloads/Desktop files are not required or modified. Missing or changed fixtures fail the tests rather than silently skipping them. Expected dimensions and outcomes are stated explicitly in the tests, not copied dynamically from the saved comparison report.

The PDF extraction tests run native-text extraction without OCR. The control-switch PDF is raster-only and must yield no invented native dimensions. Its captured OCR extraction and actual review decisions are replayed through the review importer and comparison pipeline. These tests do **not** establish fresh OCR accuracy or verify physical geometry. Metric conversion and removed-value cases deliberately modify in-memory copies of the real reviewed data; source fixtures remain unchanged.

The complete test suite can be run with:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests
```
