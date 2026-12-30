---
type: object
cluster: drawings
universe: live
status: verified
entity: input/pdf_mounting.py
description: A box a person draws on one PDF page so only that part of the drawing is read
---

# Mounting area

A page number and a box chosen by a person, saying "read only here" for one report part.

## Why this shape

Some sheets show several products. Drawing a box is quicker than rejecting dozens of sizes, but it hides the rest of the file, so the result stays marked for review and says that other areas are unchecked.

## Shape

- Saved per PDF SHA-256 plus the part's number and manufacturer text, so a changed PDF or a different part does not inherit it.
- A saved file that does not validate is ignored, not reported.
- Setting one switches on scanned-page reading and starts the comparison again; that page is then read at 450 DPI.
- Only report parts look up a saved area.

Citations: `input/pdf_mounting.py:load_area`, `input/pdf_mounting.py:save_area`, `input/pdf_mounting.py:part_identity`, `input/pdf_mounting.py:validate_area`, `input/pdf_mounting.py:suggest_area`, `desktop_app.py:_apply_mounting_area`

## Connected to

- **owned-by:** one [report row](../verdicts/report-row.md)'s part and one PDF
- **joins:** [PDF reading](pdf-reading.md) as `mounting_area`
- **looks-like-but-is-not:** `mounting_drawing` in `input/pdf_search.py`, which guesses whether a PDF has mounting sizes at all

## If you change this

- **Hits:** the reading and verdict for that part; `reference_review_required` on its row
- **Does not hit:** the All Parts export (`report_reference` passes no area); BOM Verification screens; other parts using the same PDF

## Surfaces

| Surface | Role |
|---|---|
| Mounting area window, `mounting_area_ui.py` | writes |
| Verification run | reads |
| `%LOCALAPPDATA%\PanelPartVerification\mounting-areas` | saved boxes; not pruned |

## See

- Source: `input/pdf_mounting.py`
