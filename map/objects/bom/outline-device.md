---
type: object
cluster: bom
universe: live
status: verified
entity: comparison/bom_outline.py
description: A tagged device or nameplate on the outline drawing, and the parts linked to it
---

# Outline device

A device named on the outline drawing. Defined in `GLOSSARY.md`. In code it is a node in `project['outline_organization']['tree']['nodes']`, with `kind` either `nameplate` or `device_part`.

## Why this shape

The outline says what is on the panel; the BOM says what was ordered. Links are found automatically but stay suggestions; a person's link is stored apart, with a note and the outline's SHA-256, so reading the drawing again cannot erase it and a changed drawing cannot reuse it.

## Shape

- `read_nameplates` → `refine_outline_locations` → `build_part_tree` → `attach_outline_tree`, all driven by `organize_from_outline`. A tree is reused only when BOM, outline, page and material list are unchanged.
- Three stores of reviewed links beside the tree: `bom_bindings`, `switch_bindings`, and `outline_binding` on an inventory item.
- `outline_groups` builds the display order: nameplates first, then a last group for parts with no outline link.
- `outline_pdf_targets` says which rows deserve a PDF search.
- [All Parts](../part-pdfs/all-parts-report.md) narrows its rows with `scope_outline_parts`; `_select_not_in_bom` marks devices no BOM row lists.

Citations: `comparison/part_discovery.py:read_nameplates`, `comparison/part_discovery.py:refine_outline_locations`, `comparison/part_discovery.py:build_part_tree`, `comparison/bom_outline.py:organize_from_outline`, `comparison/bom_outline.py:outline_groups`, `comparison/bom_outline.py:outline_pdf_targets`, `comparison/all_parts.py:scope_outline_parts`, `comparison/all_parts.py:_select_not_in_bom`

## Connected to

- **owns:** its candidates and reviewed links; a [switch link](switch-link.md) when it is a control switch
- **owned-by:** one outline PDF page
- **joins:** [BOM row](bom-row.md), [material row](material-row.md)
- **looks-like-but-is-not:** a [panel detail](../drawings/panel-detail.md) (a cutout view in a DXF)

## If you change this

- **Hits:** tab **2. Parts & PDFs** grouping; which parts are searched; which rows reach the All Parts export, both from **Run workflow** and after a project is loaded; `component_kind`, which also ranks PDFs and sets the `component_type` that [report row](../verdicts/report-row.md) rules read
- **Does not hit:** BOM reading (`scope_outline_parts` leaves the inventory's rows alone); PDF size reading

## Surfaces

| Surface | Role |
|---|---|
| **2. Parts & PDFs** tab, `bom_pdf_ui.py` | shows; people correct links here |
| All Parts report | `outline_tags`, `not_in_bom` |

`part_discovery_ui.py` also draws this tree, but that tab is created and never added to the window.

## See

- Source: `comparison/bom_outline.py`, `comparison/part_discovery.py`
