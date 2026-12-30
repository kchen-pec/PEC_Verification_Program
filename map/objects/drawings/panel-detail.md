---
type: object
cluster: drawings
universe: live
status: verified
entity: grouping/details.py
description: One DETAIL view of a panel DXF with its sizes, holes, threads and everything left unread
---

# Panel detail

One named DETAIL view taken from a panel DXF, holding what a part must fit. In code it is a value in `panel_data['details']`, with purpose `panel_detail_measurements`.

## Why this shape

Anything the reader could not settle travels with the detail (`unresolved_dimensions`, `invalid_measurements`, `unverified_measurements`) instead of being dropped, so a later step can block a clean match on it. Details from several DXFs are joined but never pooled: each keeps its own source file, because coordinates and units belong to one sheet.

## Shape

- Read in two passes: `extract_dxf` returns every native entity, dimension and callout; `extract_detail_measurements` keeps only DETAIL views. MK and MACHINING views are left out.
- Lists: `measurements`, `hole_callouts`, `thread_callouts`, plus the three "left over" lists above.
- Key is the detail's name. The same name in two files becomes `NAME [file.dxf]`; `detail_name` keeps the printed name.
- `status` is `EXTRACTED` only when nothing is left over and at least one requirement was read.
- `coverage` lists sibling `SHEET n` files in the same folder that were not loaded.
- DWG is refused; export it to DXF.

Citations: `input/dxf.py:extract_dxf`, `input/dxf.py:placed_notes`, `grouping/details.py:extract_detail_measurements`, `input/panels.py:combine_panel_details`, `input/panels.py:panel_coverage`

## Connected to

- **owns:** its measurements, callouts and preview handles
- **owned-by:** one panel DXF, by path and SHA-256 (`input/panels.py:validate_panel_sources`)
- **joins:** [part record](part-record.md) through [detail comparison](../verdicts/detail-comparison.md); [ownership assignment](../verdicts/ownership-assignment.md)
- **looks-like-but-is-not:** `detail` on an [outline device](../bom/outline-device.md), which is only a printed detail name

## If you change this

- **Hits:** every verdict; panel previews (`rendering/drawing.py` repeats the `<block handle>/<number>` handles from `placed_notes`); [comparison scope](../verdicts/comparison-scope.md), which must list any new section or category or it blocks the match; part DXFs, since `input/part.py:_dxf_part` calls both readers; saved [BOM checks](../verdicts/saved-check.md), whose comparison fingerprint includes `grouping.details` and `input.dxf`
- **Does not hit:** saved [PDF readings](pdf-reading.md) (these two readers are in `comparison/bom_check_cache.py:CANNOT_CHANGE_A_READING`); BOM reading; PDF search

## Surfaces

| Surface | Role |
|---|---|
| Verification tab | reads; the only visible screen that compares |
| Command line, `pipeline/cli.py` | reads and writes JSON |

## See

- Source: `grouping/details.py`, `input/dxf.py`, `input/panels.py`
