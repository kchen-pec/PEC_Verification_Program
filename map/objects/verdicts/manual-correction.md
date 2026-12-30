---
type: object
cluster: verdicts
universe: live
status: verified
entity: comparison/manual_review.py
description: A person's confirmed fix to one size that was read wrong or left unread
---

# Manual correction

One changed size on a panel detail or part, with the person's reason and the original kept beside it.

## Why this shape

A person can see what the reader could not. The original is kept so the change can be checked later, and the correction is refused without a confirmation and a reason.

## Shape

- `correct_measurement` returns a copy. It can change value, unit, category, quantity and feature, and nothing else.
- The item moves into `measurements`. It keeps `original_annotation`; the document gets a `manual_corrections` entry.
- Threads and `detail_selection` items cannot be corrected.
- Afterwards the app compares again the same way as before: `compare_selected` if detail links were made, otherwise `compare_record`.
- Corrections are remembered in memory (`_manual_snapshots`) by file hash. Those on a report row's part are not: they last for the session and the saved JSON only.
- On a report row the same window can confirm the model and pages, which clears `reference_review_required`.

Citations: `comparison/manual_review.py:correct_measurement`, `desktop_app.py:_apply_manual_correction`

## Connected to

- **owned-by:** one item in a [panel detail](../drawings/panel-detail.md) or [part record](../drawings/part-record.md)
- **joins:** [ownership assignment](ownership-assignment.md) keys, which move with the item
- **looks-like-but-is-not:** size decisions in `output/pdf_review.py`; a [PDF review](../part-pdfs/pdf-review.md)

## If you change this

- **Hits:** the results after a correction; the saved JSON report; model confirmation on report rows
- **Does not hit:** the drawings and saved readings, which are never written; the All Parts report

## Surfaces

| Surface | Role |
|---|---|
| **Manual Correction** | writes |
| **Save JSON Report** | keeps the audit list |

## See

- Source: `comparison/manual_review.py`
