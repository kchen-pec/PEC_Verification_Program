---
type: object
cluster: part-pdfs
universe: live
status: verified
entity: comparison/all_parts.py
description: The exported PDF listing every part with links to its drawings, which Verification reads back
---

# All Parts report

A PDF that lists every part and links to its drawings. A hidden JSON file inside it (`PEC All Parts.json`) carries the same data, so the Verification tab can load it.

## Why this shape

It is the hand-over between the two halves of the app: BOM Verification finds PDFs, Verification compares them. Version 2 stores links and SHA-256 hashes instead of copies, so a drawing replaced after the export is refused, not silently used.

## Shape

- Built by `find_all_parts`: `collect_parts` → `scope_outline_parts` → `search_staged_references`. The live `result` holds `records`, `sources`, `errors`, `report_roots`.
- Each record: `id`, `origin` (`BOM`, `Outline material list`, `Enclosure parts list`, `Outline nameplate`, `Outline component callout`), `bom`, `candidates`, `source`, and optional `not_in_bom`, `outline_tags`, `verification_excluded_reason`.
- `export_parts_bundle` drops material-list rows unless `not_in_bom`, and keeps only references that pass `report_reference`. `.pdf` writes version 2; `.zip` writes copies, CSV and HTML.
- `import_parts_pdf` accepts versions 1 and 2. It clears `verified`, `comparison_eligible` and `pdf_review`: importing never approves. With `for_verification=True` a missing or changed PDF becomes `verification_error` on its row; otherwise it stops the import.
- The page layout is in `comparison/all_parts_report.py`.

Citations: `comparison/all_parts.py:collect_parts`, `comparison/all_parts.py:find_all_parts`, `comparison/all_parts.py:search_staged_references`, `comparison/all_parts.py:report_reference`, `comparison/all_parts.py:export_parts_bundle`, `comparison/all_parts.py:import_parts_pdf`, `comparison/all_parts_report.py:render_parts_report`, `comparison/all_parts_report.py:link_reference_files`

## Connected to

- **owns:** records with their [PDF candidates](pdf-candidate.md)
- **owned-by:** one BOM and its other source lists, by SHA-256
- **joins:** [report row](../verdicts/report-row.md): `report_jobs` turns each record into comparisons; [BOM inventory](../bom/bom-inventory.md) lends its candidates
- **looks-like-but-is-not:** `comparison/report.py` (command line only); `comparison/report_verification.py` (reads this report); the JSON saved by **Save JSON Report**

## If you change this

- **Hits:** exports people already have: a new field must be optional on import, and a changed meaning needs a new `pec_all_parts_version`; `report_jobs`; the Verification tab; **Open last report**. Editing `comparison/all_parts.py` also discards saved [part lookups](part-lookup.md)
- **Does not hit:** the BOM inventory JSON; `clean_match` and the comparison rules

## Surfaces

| Surface | Role |
|---|---|
| **Run workflow**, **Export All Parts PDF** | write |
| All Parts window, `all_parts_ui.py` | shows and exports |
| Verification tab, **Import All Parts PDF** | reads |

## See

- Processes: [run workflow](../../processes/run-workflow.md), [prepare and verify](../../processes/prepare-and-verify.md)
- Source: `comparison/all_parts.py`, `comparison/all_parts_report.py`
