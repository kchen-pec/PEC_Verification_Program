---
type: object
cluster: drawings
universe: live
status: verified
entity: input/part.py
description: One part's sizes and threads, the same dict whether it came from a DXF, a PDF or saved JSON
---

# Part record

What one part drawing says, in the single form the comparison accepts: purpose `part_measurements`.

## Why this shape

DXF parts and PDF parts are read completely differently but must be judged by the same rules, so both end as this dict. A PDF fills only `unresolved_dimensions`; its `measurements` start empty because printed text is a candidate until a rule or a person accepts it.

## Shape

- `part_number`, `source` (path, format, SHA-256), `measurements`, `thread_callouts`, `unresolved_dimensions`, `status`.
- `.dxf` → `_dxf_part`; `.pdf` → [PDF reading](pdf-reading.md); `.json` → `load_part_json`, which takes a saved record or a review-decisions file.
- A decisions file is applied only to an extraction with the same id, SHA-256 and pages, never by file name alone.
- `check_source_pdf` refuses a record whose PDF has changed. A PDF that has been moved cannot be checked and still loads (marked `shortcut:` in the code).

Citations: `input/part.py:extract_part`, `input/part.py:_dxf_part`, `input/part.py:load_part_json`, `input/part.py:check_source_pdf`

## Connected to

- **owns:** its measurements
- **owned-by:** one drawing file
- **joins:** [panel detail](panel-detail.md) through [detail comparison](../verdicts/detail-comparison.md); [manual correction](../verdicts/manual-correction.md) edits a copy
- **looks-like-but-is-not:** an [All Parts report](../part-pdfs/all-parts-report.md) record or a [BOM row](../bom/bom-row.md): those say which part, not its sizes

## If you change this

- **Hits:** `comparison/detail_part.py:compare_detail_to_part`, which rejects any other purpose; `comparison/bom_check_cache.py`, which checks the purpose when it loads a saved check; saved JSON files people already have
- **Does not hit:** panel reading; BOM reading; choosing which PDF belongs to a part

## Surfaces

| Surface | Role |
|---|---|
| Verification tab, **Add Part Drawings** | reads files into this record |
| Command line, `pipeline/cli.py` | reads and writes it as JSON |

## See

- Source: `input/part.py`
