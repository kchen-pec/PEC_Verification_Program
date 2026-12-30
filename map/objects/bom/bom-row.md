---
type: object
cluster: bom
universe: live
status: verified
entity: input/bom_tables.py
description: One line of the actual BOM PDF, read from its text and never by OCR
---

# BOM row

One line of the actual BOM. The word is defined in `GLOSSARY.md`. In code it is the `bom` dict inside an inventory item or a report record.

## Why this shape

The BOM is the list everything else is checked against, so a page that cannot be read fully stops the run instead of giving a shorter list. A missing row would otherwise look the same as a part that is not needed.

## Shape

- Fields: `item`, `quantity`, `description`, `part_number`, `manufacturer_info`, `location`, `page`, and `bom_source` when it came from a combined BOM.
- Columns are found by their headings. Needs text in the PDF; there is no OCR here.
- Stops with an error on: a page with no readable table, rows continuing below a note or footer, or a line with quantity and part number but no item number.
- Several BOM files are joined into one PDF plus a manifest of the originals. `file_digest` on that PDF also checks every original.
- Rows have no id of their own. Code finds a row again by comparing the **whole dict** (`item_index`, `scope_outline_parts`).

Citations: `input/bom_tables.py:extract_bom_rows`, `input/bom_lookup.py:read_bom_rows`, `input/bom_sources.py:verify_bundle`, `comparison/bom_workflow.py:item_index`

## Connected to

- **owned-by:** one BOM PDF, by SHA-256
- **joins:** [material row](material-row.md) by tag and model; [outline device](outline-device.md) by tag in `location`; [PDF candidate](../part-pdfs/pdf-candidate.md) by part number and model; [BOM inventory](bom-inventory.md) holds one item per row
- **looks-like-but-is-not:** a [material row](material-row.md), which comes from the drawing; a [report row](../verdicts/report-row.md), which wraps this one

## If you change this

- **Hits:** all callers of `read_bom_rows`: `collect_parts`, `build_bom_inventory`, `compare_documents`. Adding or cleaning a field also changes whole-dict equality, so saved inventories and reviewed links stop finding their row until the BOM is read again
- **Does not hit:** size reading and [detail comparison](../verdicts/detail-comparison.md) rules; reading of outline labels

## Surfaces

| Surface | Role |
|---|---|
| BOM Verification tab, **Run workflow** | reads |
| All Parts report | shows |

## See

- Source: `input/bom_tables.py`, `input/bom_lookup.py`, `input/bom_sources.py`
