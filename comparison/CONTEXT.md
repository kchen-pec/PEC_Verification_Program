# comparison: decide PASS, REVIEW or FAIL

**Reads:** panel details from `grouping`, part and BOM data from `input`.
**Does:** compares each panel requirement with the part (`detail_part.py`), runs the BOM workflows, and builds reports. PASS must never appear when a requirement has no fitting part measurement or an unreadable count. CSV text must not run as a formula (`csv_cells.py`).
**Writes:** comparison results, reports and saved checks.
**Check:** `tests/test_pass_requires_fit.py`, `tests/test_pass_gate_matrix.py`, `tests/test_detail_part.py`. Run `.claude/skills/verify-pass-soundness/check_can_fail.py` after changing `detail_part.py`.
