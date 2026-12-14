# PEC harness SOP

## Analysis

- Backend: the app's Python modules, reached through `main.py`
  (`pipeline/cli.py`). There is no separate renderer or engine.
- GUI: Tkinter (`desktop_app.py`, `*_ui.py`).
- Data: panel DXF, part DXF/PDF/reviewed JSON, BOM PDF, JSON reports.

## GUI action to CLI command

| Desktop action | Harness | main.py |
| --- | --- | --- |
| Choose Panel DXF | `panel set` | `detail-extract` |
| Add Part Drawings | `part add` | `part-extract`, `pdf-review` |
| Compare Parts | `compare` | `detail-compare` |
| Save JSON Report | `report export` | (harness format, not the app's) |
| Find part PDFs | `bom find` | `bom-find` |

## Design

- One project JSON: extracted panel and parts, last comparison, undo/redo of inputs.
- Source files are hashed on load and rechecked before compare and export.
- Saves are temp file plus `os.replace`, instead of the harness guide's
  lock-and-truncate, which does not lock on Windows.
- No preview commands: there is no render path on the command line.

## Not mapped

Assign Detail Components, Manual Correction, multiple panel DXFs, All Parts
import and export, mounting areas, material list comparison, outline tree, PDF
review screens, online search.
