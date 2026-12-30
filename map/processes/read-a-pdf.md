---
type: process
status: verified
description: One part PDF becomes a list of sizes, with unclear text kept for review
consumes: [../objects/drawings/mounting-area.md, ../objects/drawings/ocr-result.md]
produces: [../objects/drawings/pdf-reading.md, ../objects/drawings/part-record.md]
---

# Read a PDF

Printed text on chosen pages becomes sizes, each with its place on the page.

## Input → Movement → Output

A PDF, a part number and page choices go in. Each page's text is collected, joined with OCR where the text is not readable, and turned into sizes and labels. A part record comes out, listing sizes and everything left unclear.

## Why this shape

Labels, tolerances and counts are joined to their size **before** or beside parsing, from letter positions. Parsing each piece alone would give a wrong size that looks certain.

## Steps

1. `input/part.py:extract_part` picks the PDF or DXF reader.
2. `input/pdf_dimensions.py:extract_pdf_dimensions` names the saved folder from the file hash, mode, DPI and `comparison/bom_check_cache.py:rules_fingerprint`. A good saved page is reused. Cutout pairs and page units are worked out again on it.
3. `input/pdf_dimensions.py:_native` collects printed text with positions.
4. If the page has little text, no size, or pictures, it needs OCR. `input/pdf_dimensions.py:_ocr_tiles` runs it and `input/pdf_dimensions.py:_merge_observation` adds what is new. Mode `cached` skips this and marks the page as still needing OCR.
5. `input/pdf_dimensions.py:_join_stacked_tolerances` joins split tolerances. `input/pdf_dimensions.py:_cutout_pairs` finds labelled width and height pairs.
6. `input/pdf_dimensions.py:_page_units` finds the unit; `input/pdf_dimensions.py:_cutout_labels` gives each label its number, using `input/pdf_dimensions.py:_owns_label` and the spelling rule `parsing/pdf_dimensions.py:CUTOUT`.
7. `parsing/pdf_dimensions.py:parse_annotation` turns text into a size. `input/pdf_dimensions.py:_quantity_labels` attaches a lone `4X`.
8. Text that looks like a size but cannot be read safely is kept as unresolved.

## If you change this

- **Hits:** see [PDF reading](../objects/drawings/pdf-reading.md). A step that runs only on new pages reaches old PDFs because the fingerprint changes; do not work around that
- **Does not hit:** panel DXF reading, except through `parsing/pdf_dimensions.py`; choosing PDFs, with the same exception

Run `tests/test_random_part_drawings.py` with new seeds after changing steps 5 to 8.

## Surfaces

| Surface | Role |
|---|---|
| Verification tab, All Parts export, command line | start it |
| `%LOCALAPPDATA%\PanelPartVerification\pdf-cache` | saved pages |

## See

- Objects: [PDF reading](../objects/drawings/pdf-reading.md), [OCR result](../objects/drawings/ocr-result.md), [part record](../objects/drawings/part-record.md)
