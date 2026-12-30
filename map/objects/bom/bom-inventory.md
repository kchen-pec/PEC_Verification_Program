---
type: object
cluster: bom
universe: live
status: verified
entity: comparison/bom_pdf_inventory.py
description: The BOM project - every BOM row with its PDFs, reviews and outline links, saved as JSON
---

# BOM inventory

The whole state of the BOM Verification tab. The app calls it a project; in code it is a dict of kind `bom_pdf_inventory`, version 1.

## Why this shape

One dict is shared by the tabs, the search and the export, so a PDF chosen in one place is the same choice everywhere. It is saved and loaded as JSON, so loading checks nearly every field before the app trusts it.

## Shape

- `bom` (path, SHA-256), `items`, `search_folders`, `search_coverage`, `material_report`, `outline_organization`, `panel`, `outline_input`.
- Each item: `id` (`<row index>:<BOM item>`), `bom`, `classification`, `required`, `candidates`, `confirmed_pdf`.
- `item_status`: `EXCLUDED`, `PDF READY`, `REVIEW` or `PDF MISSING`.
- Reviewed choices come back from `reviewed-pdfs.sqlite` on each build, not only from the saved file.
- `connect_tree` keeps the hidden part tree and the items in step.

Citations: `comparison/bom_pdf_inventory.py:build_bom_inventory`, `comparison/bom_pdf_inventory.py:validate_inventory`, `comparison/bom_pdf_inventory.py:item_status`, `comparison/bom_workflow.py:connect_tree`

## Connected to

- **owns:** items, each one [BOM row](bom-row.md) with its [PDF candidates](../part-pdfs/pdf-candidate.md); the [outline device](outline-device.md) tree; the [material row](material-row.md) report
- **owned-by:** one BOM file
- **joins:** [PDF review](../part-pdfs/pdf-review.md)
- **looks-like-but-is-not:** the [All Parts report](../part-pdfs/all-parts-report.md) `result`, which has `records`, not `items`, and is built separately by `collect_parts`

## If you change this

- **Hits:** saved project files: add new keys as optional in `validate_inventory` or old projects stop loading; `BomPdfTab`; `find_all_parts`, which reuses its candidates; `release_smoke.py`
- **Does not hit:** All Parts PDFs already exported (they carry their own manifest); the Verification tab

## Surfaces

| Surface | Role |
|---|---|
| BOM Verification tab | reads and writes |
| **Save inventory** and the **Project** menu | save and load the JSON |

## See

- Process: [run workflow](../../processes/run-workflow.md)
- Source: `comparison/bom_pdf_inventory.py`, `comparison/bom_workflow.py`
