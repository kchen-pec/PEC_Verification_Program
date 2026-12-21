# grouping: assign measurements to a DETAIL

**Reads:** extracted CAD data from `input`, regions from `detection`.
**Does:** splits a drawing into labelled DETAIL views and assigns each measurement, hole callout and thread callout to one (`details.py`, `ownership.py`, `view_detector.py`). A callout whose count is unreadable keeps `quantity_unresolved` and status REVIEW.
**Writes:** the per-detail requirement structure `comparison` reads.
**Check:** `tests/test_detail_part.py` uses its output shape; `tests/test_dxf_callout_edge_cases.py` runs it end to end.
