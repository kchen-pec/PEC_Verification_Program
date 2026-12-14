---
name: "cli-anything-pec"
description: "Check panel DXF drawings against part DXF/PDF drawings, and find part PDFs for BOM rows, using the PEC Panel Part Verification app from the command line."
---

# cli-anything-pec

Runs the PEC app's own code headlessly (Windows). Needs the repository with its
`venv`; set `PEC_ROOT` if the harness was not installed editable from it.

## Install

```powershell
.\venv\Scripts\python.exe -m pip install -e agent-harness
.\venv\Scripts\Activate.ps1
```

## Commands

Global options go **before** the command: `--json`, `--project FILE`,
`--dry-run`. With no command it starts a REPL.

| Command | Purpose |
| --- | --- |
| `project new -o FILE [--force]` | Create a project file |
| `project info` | Panel, detail names, parts, stale files |
| `panel set PANEL.dxf` | Read the panel's DETAIL views |
| `part add FILE [--number N] [--pages 1-3] [--ocr auto\|always\|never]` | FILE is a DXF, PDF, part JSON or review decisions JSON (`--extraction` if needed) |
| `part list` / `part remove N` | Manage parts |
| `compare [--mode displayed_values\|verified] [--scope cutout_diameter\|all]` | Every part against every detail |
| `report export FILE.json [--force]` | Comparison evidence and source hashes |
| `bom find BOM.pdf --folder DIR [--folder DIR]` | Candidate part PDFs per BOM row |
| `session undo` / `redo` / `status` | Undo/redo of panel and part changes (10 steps); run `compare` again after |

## Example

```powershell
cli-anything-pec project new -o job.json
cli-anything-pec --project job.json panel set panel.dxf
cli-anything-pec --project job.json part add ABC-123-reviewed.json
cli-anything-pec --json --project job.json compare
cli-anything-pec --project job.json report export job-report.json
```

## Reading results

- `--json compare` returns `parts.<number>.status`, `matching_details` and
  `details.<name>`: PASS, REVIEW, MISSING, FAIL or NOT_APPLICABLE.
- PASS is a numeric match only. It does not approve the model, revision,
  placement or extraction coverage. Report it as a match to be reviewed.
- Unreviewed PDF readings cannot PASS. Do not write review decisions on the
  user's behalf; a person has to check the drawing.
- Failures exit non-zero; with `--json`, stderr is `{"error": "..."}`.
- Adding or removing inputs clears the last comparison. Changed source files
  block `compare` and `report export`: `part remove`, then `part add` again,
  or `panel set` again.
- A reviewed PDF that changed must be extracted and reviewed again. If the PDF
  is moved or unreachable it cannot be checked.

## Not covered

Manual corrections, detail-to-part assignment, multiple panel DXFs, All Parts
report import, mounting areas, and the BOM material list, outline and PDF
review screens. Use the desktop app for these, and do not expect its results to
match where they were used.
