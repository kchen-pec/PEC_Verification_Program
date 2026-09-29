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

## Extraction, preview, and desktop failure cases

These cases are also exercised automatically by `pytest`:

| Input or situation | Required behavior |
| --- | --- |
| PDF extraction canceled before page 1, at page progress, or during an OCR tile | Raise `PdfExtractionCancelled`; do not return a partial page result |
| Corrupt page-cache JSON | Recompute that page and replace the unusable cache entry |
| Password-protected PDF | Stop with an actionable password error before extraction |
| Unsupported OCR mode, Boolean/noninteger DPI, or DPI outside 150–600 | Raise `ValueError` instead of a type error or starting extraction |
| Highlight box crosses a PDF page edge | Clip to the page and render the visible portion |
| Highlight has an invalid page or malformed box | Raise a clear `ValueError` |
| Panel source preview fails while a measurement row is selected | Report the preview failure in the app status instead of crashing the UI callback |
| Multi-page project part has no page selection or duplicate page numbers | Reject before creating the output folder |
| Project references a missing parts folder | Reject before creating output |

### Manual Windows release checks

Automated tests cannot verify Tk rendering or every bundled OCR runtime. Before distributing a new EXE, manually check:

1. Open the packaged app, load a panel and a representative DXF and reviewed-JSON part, then click rows in Matched, Review, Missing, and Panel Layout. Confirm source highlights are visible where source handles or PDF evidence coordinates exist.
2. Start extraction on multiple PDFs, abort during a scanned page, and confirm the abort control disables while stopping, the extract button resets when stopped, and extraction can be started again.
3. Confirm any report completed before abort remains readable, and check the packaged app starts on a clean Windows account without relying on the development virtual environment.

These are release checks, not yet automated GUI tests.
