---
type: process
status: verified
description: Library folders are searched for each part's drawing, exact names first
consumes: [../objects/bom/bom-row.md, ../objects/part-pdfs/folder-index.md, ../objects/part-pdfs/pdf-review.md]
produces: [../objects/part-pdfs/pdf-candidate.md, ../objects/part-pdfs/part-lookup.md]
---

# Find part PDFs

Each part gets a list of PDFs that may be its drawing, with the reason for each.

## Input → Movement → Output

Parts and folders go in. Cheap exact checks run first, then file text, then OCR, each only for parts still without an answer. Candidates come out on each record.

## Why this shape

OCR and reading text are slow, and an exact file name is better evidence than either. A file is hashed when read, even if its size and date look the same, so a replaced drawing is noticed.

## Steps

1. `comparison/all_parts.py:find_all_parts` refuses a changed BOM, then builds rows with `comparison/all_parts.py:collect_parts` and `comparison/all_parts.py:scope_outline_parts`.
2. PDFs the person or project already chose are added, if their hash still matches.
3. `comparison/all_parts.py:search_staged_references` tries exact file names in all folder groups. `input/search_folders.py:staged_search_folders` sets the group order.
4. For rows still open it searches wider, group by group: `comparison/all_parts.py:_search_reference_stage`, with file text from `input/pdf_search.py:search_pdf_text`.
5. `input/pdf_search.py:search_scanned_text` tries OCR for what remains.
6. Saved drawing links and rejections are applied (`comparison/all_parts.py:apply_rejections`).
7. `comparison/all_parts.py:drop_undimensioned` leaves out PDFs clearly without mounting sizes when another PDF has them.

Partial results are marked `lookup_in_progress`; export refuses them.

## If you change this

- **Hits:** which PDFs a report links, so also what Verification compares. Search has two starts: this one, and `comparison/bom_pdf_inventory.py:build_bom_inventory` for **Find part PDFs**. Check both
- **Does not hit:** how sizes are read; panel DXFs; saved reviews

A new module that affects searching must be added by hand to `input/part_pdf_index.py:search_rules_fingerprint`.

## Surfaces

| Surface | Role |
|---|---|
| **Run workflow**, All Parts window | start it |
| **PDF search folders** | sets where |

## See

- Objects: [PDF candidate](../objects/part-pdfs/pdf-candidate.md), [part lookup](../objects/part-pdfs/part-lookup.md), [folder index](../objects/part-pdfs/folder-index.md)
