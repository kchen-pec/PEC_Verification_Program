---
type: process
status: verified
description: The Run workflow button, from material list and BOM to a report sent to Verification
consumes: [../objects/bom/bom-row.md, ../objects/bom/material-row.md, ../objects/bom/outline-device.md]
produces: [../objects/bom/bom-inventory.md, ../objects/part-pdfs/all-parts-report.md]
---

# Run workflow

A material list, a BOM, an outline and search folders become one All Parts PDF.

## Input → Movement → Output

The person chooses the files and folders on the BOM Verification tab. Four steps run one after another, each started when the one before stops. The report is made and handed to the Verification tab.

## Why this shape

Each step is a normal tab action that can also be run alone, so the workflow only watches and starts the next. It never compares sizes.

## Steps

1. `bom_workflow_ui.py:run` checks the inputs and starts the comparison of the material list with the BOM. `bom_workflow_ui.py:pipeline` then watches every 150 ms.
2. Build the part tree from the outline.
3. Build the [BOM inventory](../objects/bom/bom-inventory.md) with `bom_pdf_ui.py:_find`, putting off the PDF search.
4. Open the All Parts window and search and export: `comparison/all_parts.py:find_all_parts` ([find part PDFs](find-part-pdfs.md)), then `comparison/all_parts.py:export_parts_bundle`.
5. `bom_workflow_ui.py:verify_report` calls `desktop_app.py:import_verification_report`, which starts [prepare and verify](prepare-and-verify.md). With no panel chosen, the app asks for one. If Verification is busy, already has results, or the person cancels, the report is opened instead.

**Export All Parts PDF** after **Load project** takes another path: `bom_workflow_ui.py:export_report` rebuilds the records from the project with `collect_parts` and the same `scope_outline_parts`.

## If you change this

- **Hits:** `release_smoke.py`, which drives the same steps; both export paths, so a change to which rows are kept belongs in `comparison/all_parts.py:scope_outline_parts`, not here
- **Does not hit:** `pipeline/`, which is the command line and unrelated to the `pipeline` method; `comparison/bom_workflow.py`; size comparison

## Surfaces

| Surface | Role |
|---|---|
| **Run workflow**, **Cancel** | start and stop |
| **Verify parts**, **Open last report** | use the result again |

## See

- Objects: [All Parts report](../objects/part-pdfs/all-parts-report.md), [outline device](../objects/bom/outline-device.md)
