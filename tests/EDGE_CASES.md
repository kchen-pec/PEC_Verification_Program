# Workflow edge cases

Run `venv\Scripts\python.exe -m unittest tests.test_workflow_edge_cases -v`.

These regression cases were added after reproducing failures in the existing implementation:

| Input or situation | Required behavior |
| --- | --- |
| Zero, negative, fractional, Boolean, or infinite quantities | Cannot erase or satisfy a requirement; report invalid evidence |
| Negative, nonfinite, Boolean, or overflowing measurement values | REVIEW, no numeric match |
| Unsupported units or angle/length unit conflicts | REVIEW |
| Missing/invalid thread text or quantity | Validation result, no callback crash |
| Hole-only requirements without a measurement comparison | REVIEW, no empty PASS |
| Enough verified matches plus an unrelated unverified duplicate | PASS remains possible |
| Part has a different cutout size plus a matching overall size | Overall size cannot replace the explicitly identified cutout |
| CUTOUT text without a uniquely associated dimension | Keep unresolved CUTOUT evidence visible for review |
| All requirements assigned to a passing part, with another unused part loaded | Unused part does not prevent the detail from completing |
| Duplicate PDF candidate IDs or malformed review decisions | Reject with a validation error |
| Same PDF measurement imported twice | Count its evidence once |
| Two distinct PDF measurements with the same value | Preserve both occurrences |

The suite includes parameterized inputs within tests. The existing real DXF/PDF workflow and unit tests run alongside it. This is a bounded regression suite, not a claim that every possible drawing or OCR error has been covered.
