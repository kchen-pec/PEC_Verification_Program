---
type: object
cluster: verdicts
universe: live
status: verified
entity: comparison/report_verification.py
description: One part from an imported All Parts report, with its own comparison rules and status
---

# Report row

One record of an All Parts report as the Verification tab checks it. One row can have several PDFs, and one PDF can serve several rows.

## Why this shape

A report part brings doubts a hand-picked file does not: is this the ordered model, do the sources agree, was the right page read? Report rules keep the numbers visible while such a doubt keeps the part unapproved.

## Shape

- `report_jobs` turns each record into jobs, one per PDF after `drop_undimensioned`. The `report_row` on a job is what switches the report rules on.
- Rows that cannot be compared get a status instead: `PDF MISSING`, `NO DIMENSIONED PDF`, `REJECTED`, `PDF UNAVAILABLE`, `INVALID PAGES`.
- `compare_record` is the one entry for screens: with a `report_row` it uses `compare_report_part`, otherwise `compare_all_details`.
- `detail_links` in a report limit a row to named requirements. **Verify assigned details** removes them first, so only a manual correction made while no part is linked still uses them.
- A source conflict or unconfirmed model still compares, but cannot be satisfied.
- `detail_row_status`: PDFs of one row are alternatives, so the best counts; between rows the worst counts.
- `is_parts_report` checks the hidden manifest, never the file name.

Citations: `comparison/report_verification.py:report_jobs`, `comparison/report_verification.py:compare_record`, `comparison/report_verification.py:compare_report_part`, `comparison/report_verification.py:detail_row_status`, `comparison/report_verification.py:report_result_status`, `comparison/report_verification.py:is_parts_report`

## Connected to

- **owned-by:** one [All Parts report](../part-pdfs/all-parts-report.md), by SHA-256
- **joins:** [PDF candidates](../part-pdfs/pdf-candidate.md); [mounting area](../drawings/mounting-area.md); [detail comparison](detail-comparison.md)
- **looks-like-but-is-not:** `comparison/report.py` (command line only); `comparison/all_parts_report.py`, which draws the PDF

## If you change this

- **Hits:** every report result, its colour and its order; `detail_assignment_ui.py:compare_selected`; the saved JSON. A new status word must be added to `_ROW_ORDER`, or `status_rank` treats it as the worst
- **Does not hit:** parts added with **Add Part Drawings**; how the report is written; [ownership assignment](ownership-assignment.md)

A new file that calls the comparison functions beneath `compare_record` fails `tests/test_one_report_comparison.py`.

## Surfaces

| Surface | Role |
|---|---|
| **Import All Parts PDF**, **Verify parts** | load it |
| Verification tab | shows it |

## See

- Process: [prepare and verify](../../processes/prepare-and-verify.md)
- Source: `comparison/report_verification.py`
