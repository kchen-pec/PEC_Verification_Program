---
type: object
cluster: verdicts
universe: live
status: verified
entity: comparison/detail_part.py
description: The check of one part record against one panel detail, and what counts as a clean match
---

# Detail comparison

The result of asking: does this part's drawing have a fitting size for everything this panel detail needs?

## Why this shape

The result lists what matched, what is missing and what a person must look at, instead of one yes or no. A wrong part must never look clean, so anything unread or uncovered goes to review.

## Shape

- `compare_detail_to_part` checks one detail. `compare_all_details` runs it for each detail in the panel it is given.
- `requirements_satisfied` can be true with something still left over. `clean_match` also needs no uncompared size. Always decide with `clean_match`.
- Lists: `matched`, `missing_from_part`, `pending_review`, `extra_in_part`, `review_reasons`, `layout_requirements`, `uncompared_sizes`, `unidentified_sizes`.
- Two modes: `verified` sends sizes not marked verified to review (a DXF reader can mark its own sizes, a PDF size needs a person); `displayed_values` accepts printed ones.
- Two scopes. `all` compares everything in the detail: **Verify assigned details** uses it for hand-added parts. `cutout_diameter` uses [comparison scope](comparison-scope.md): report rows and **Assign Detail Components** use it. `compare_selected` ignores the scope it is given.
- A panel size fits when it is inside the part's range (`part_range_mm`, `part_fits_panel`); `FIT_TOLERANCE_MM` is the shared allowance.
- `geometry_verified` is never true for a PDF part.

Citations: `comparison/detail_part.py:compare_detail_to_part`, `comparison/detail_part.py:compare_all_details`, `comparison/detail_part.py:clean_match`, `comparison/detail_part.py:part_range_mm`, `comparison/detail_part.py:part_fits_panel`, `comparison/detail_part.py:measurement_key`, `comparison/detail_part.py:summarize_detail_matches`

## Connected to

- **owned-by:** one [panel detail](../drawings/panel-detail.md) and one [part record](../drawings/part-record.md)
- **joins:** [report row](report-row.md) rules decide what a report shows from it; [ownership assignment](ownership-assignment.md) runs it on the sizes each part owns
- **looks-like-but-is-not:** `comparison/matching.py`, `comparison/linking.py` and `comparison/report.py`, used by the command line; the comparison of material rows with the BOM ([material row](../bom/material-row.md))

## If you change this

- **Hits:** every result on the Verification tab; ownership results; the hidden BOM comparison and its [saved checks](saved-check.md), plus `comparison/bom_auto_compare.py:_result_status`, which repeats the status order; the JSON report; the command line (`pipeline/cli.py` runs the same comparison, `comparison/report.py` uses `part_fits_panel`). `comparison/manual_review.py`, `comparison/detail_matches.py` and `comparison/component_assignment.py` import helpers from here. Result keys are read by name in `desktop_app.py` and `comparison/report_verification.py`
- **Does not hit:** saved [PDF readings](../drawings/pdf-reading.md) and [part lookups](../part-pdfs/part-lookup.md), whose fingerprints do not include this file; which PDF is chosen; the All Parts export

After a change run `tests/test_chance_matches.py`, `tests/test_nothing_left_unchecked.py` and `tests/test_random_part_drawings.py`.

## Surfaces

| Surface | Role |
|---|---|
| Verification tab | shows it |
| **Save JSON Report** | writes it |

## See

- Process: [prepare and verify](../../processes/prepare-and-verify.md)
- Source: `comparison/detail_part.py`
