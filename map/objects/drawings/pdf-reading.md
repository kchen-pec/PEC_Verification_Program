---
type: object
cluster: drawings
universe: live
status: verified
entity: input/pdf_dimensions.py
description: Every printed size found in a part PDF, with its page and place, kept as candidates
---

# PDF reading

All size-like text found on the chosen pages of one part PDF. It is a [part record](part-record.md) whose values are still candidates.

## Why this shape

Values are printed text only, never measured from the picture's scale. When text is unclear, the reading says so instead of guessing, so [detail comparison](../verdicts/detail-comparison.md) can send it to review. The rules on labels, tolerances and counts are in `CLAUDE.md`, "Rules and what enforces them"; they are not repeated here.

## Shape

- Two files with one name: `input/pdf_dimensions.py` reads pages, finds text positions and decides which label belongs to which number; `parsing/pdf_dimensions.py` turns one piece of text into a size and holds `CUTOUT`, the one spelling rule for cutout labels.
- `ocr_mode`: `auto`, `always`, `never` or `cached`. `cached` reuses pages saved by an `auto` read and never loads the model. A page not saved yet is read without OCR and marked as still needing it; it does not look in the [OCR result](ocr-result.md) store.
- `ocr_pages` limits which pages with readable text also get OCR.
- Saved page by page in a folder named from the file's SHA-256, mode, DPI and `rules_fingerprint('extraction')`. With a [mounting area](mounting-area.md) the area is part of the key too.
- `extraction_id` is a hash of part number, pages, candidates and area. Saved review decisions depend on it.

Citations: `input/pdf_dimensions.py:extract_pdf_dimensions`, `input/pdf_dimensions.py:file_digest`, `parsing/pdf_dimensions.py:CUTOUT`, `input/pdf_open.py:reading_pdf`

## Connected to

- **owns:** page records and candidates
- **owned-by:** one PDF, by SHA-256
- **joins:** [OCR result](ocr-result.md) on scanned pages; [PDF review](../part-pdfs/pdf-review.md) decisions
- **looks-like-but-is-not:** the PDF text used by [folder search](../part-pdfs/folder-index.md), which only looks for model numbers

## If you change this

- **Hits:** every verdict on a PDF part; every saved reading, which is read again because the fingerprint changes (scanned pages then need a second, `auto` read, which can reuse saved raw OCR); saved BOM checks; `comparison/all_parts.py:report_reference`, which puts sizes in the All Parts report; old decisions files, if `extraction_id` changes. Editing `parsing/pdf_dimensions.py` also discards saved [part lookups](../part-pdfs/part-lookup.md) and reaches `grouping/details.py`, `comparison/detail_part.py`, `comparison/compatibility_scope.py`, `input/pdf_search.py` and `ocr/engine.py`, which import it
- **Does not hit:** panel DXFs, except through what is in `parsing/pdf_dimensions.py`, which `input/annotations.py` and `input/dxf.py` share; saved raw OCR, whose key has no code hash; BOM rows

## Surfaces

| Surface | Role |
|---|---|
| Verification tab | reads `cached` first, then `auto` for scans |
| All Parts export | reads through `report_reference` |
| `%LOCALAPPDATA%\PanelPartVerification\pdf-cache` | saved pages |

## See

- Process: [read a PDF](../../processes/read-a-pdf.md)
- Source: `input/pdf_dimensions.py`, `parsing/pdf_dimensions.py`
