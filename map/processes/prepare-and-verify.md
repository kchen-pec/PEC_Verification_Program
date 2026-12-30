---
type: process
status: verified
description: The Verification tab, from chosen drawings through assigning parts to a status per detail
consumes: [../objects/drawings/panel-detail.md, ../objects/drawings/part-record.md, ../objects/part-pdfs/all-parts-report.md]
produces: [../objects/verdicts/detail-comparison.md, ../objects/verdicts/report-row.md]
---

# Prepare and verify

Panel details and parts are read first, linked by a person, and only then compared.

## Input → Movement → Output

Panel DXFs and part files, or an All Parts report, go in. A worker reads them all, a window asks which parts belong to which detail, and only those pairs are compared. A status per detail and part comes out.

## Why this shape

Comparing every part with every detail gives chance matches. So the first run **only prepares**: it reads and draws previews, and makes no verdict.

## Steps

1. `desktop_app.py:start_comparison` always sets `_prepare_only`. **Prepare and Assign Parts**, importing a report, changing pages and changing a mounting area all come here.
2. `desktop_app.py:_run_comparison`, on a worker: read panels, get report jobs from `comparison/report_verification.py:report_jobs`, read parts with `input/part.py:extract_part` in OCR mode `cached`, draw previews, then check that no file changed. A PDF that still needs OCR gets a second `auto` read when `read_scanned_pdfs` is on (importing a report turns it on), unless the model is unconfirmed or a long PDF has no known pages.
3. `desktop_app.py:_poll_worker` sees `_prepare_only` and opens `detail_assignment_ui.py:assign_before_verification`, then returns.
4. **Verify assigned details** runs `detail_assignment_ui.py:compare_selected`. It checks file hashes again and calls `comparison/report_verification.py:compare_record` on the linked details only. It uses scope `all` for hand-added parts; report rows follow their own rules. A part with no link gets no check.
5. `_poll_worker` shows the results; `comparison/report_verification.py:detail_row_status` colours report rows.
6. Optional: [manual correction](../objects/verdicts/manual-correction.md) or [ownership](../objects/verdicts/ownership-assignment.md), then **Save JSON Report** (`desktop_app.py:_write_report`).

The compare calls inside `_run_comparison` are skipped in prepare mode, so editing only those changes nothing a person sees.

## If you change this

- **Hits:** hand-picked parts and report rows both pass through steps 1 to 4; test both. The JSON report keeps results from here
- **Does not hit:** BOM Verification, which never compares sizes; the command line, which has its own path in `pipeline/cli.py`

## Surfaces

| Surface | Role |
|---|---|
| Verification tab | all steps |
| JSON report | the saved result |

## See

- Objects: [detail comparison](../objects/verdicts/detail-comparison.md), [report row](../objects/verdicts/report-row.md), [mounting area](../objects/drawings/mounting-area.md)
