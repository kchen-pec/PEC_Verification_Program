---
type: object
cluster: bom
universe: live
status: verified
entity: comparison/material_bom.py
description: One line of the material list printed on the outline drawing, checked against the BOM
---

# Material row

One line of the material table on the drawing: device tag, description and manufacturer reference. "Material-list row" in the docs.

## Why this shape

The drawing and the BOM are made separately and can disagree. The check runs one way only, material list to BOM, and keeps a difference visible instead of choosing a winner.

## Shape

- Fields: `device`, `description`, `manufacturer_info`, `equipment_section`, `confidence`, `source` (page and box).
- `compare_rows` gives each row `MATCH`, `DIFFERENCE`, `NOT FOUND` or `REVIEW`. Low-confidence text or a reference with no digits becomes `REVIEW`, not `NOT FOUND`.
- The overall status is only ever `DIFFERENCE` or `REVIEW`; it is never a pass.
- The saved copy is `material_report` in the [BOM inventory](bom-inventory.md), checked by `validate_workflow_report`, including its counts.

Citations: `comparison/material_bom.py:parse_material_rows`, `comparison/material_bom.py:compare_rows`, `comparison/material_bom.py:compare_documents`, `comparison/bom_workflow.py:validate_workflow_report`

## Connected to

- **owned-by:** pages of one drawing PDF
- **joins:** [BOM row](bom-row.md) (its `bom` field); [outline device](outline-device.md) (`build_part_tree` scores rows against nameplates)
- **looks-like-but-is-not:** a [BOM row](bom-row.md). "Model conflict" and "Not in BOM" are defined in `GLOSSARY.md` and are different things

## If you change this

- **Hits:** tab **1. Material & BOM**; the outline tree; `comparison/all_parts.py:collect_parts`, which compares again and marks a BOM row excluded when the drawing names another model; [switch link](switch-link.md) model conflicts
- **Does not hit:** BOM reading; part sizes; PDF ranking, except through the model text it searches with

## Surfaces

| Surface | Role |
|---|---|
| **1. Material & BOM** tab, `material_bom_ui.py` | runs and shows it |
| All Parts report | shows rows of origin `Outline material list` |

## See

- Source: `comparison/material_bom.py`
