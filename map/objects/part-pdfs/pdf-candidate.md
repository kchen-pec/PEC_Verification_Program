---
type: object
cluster: part-pdfs
universe: live
status: verified
entity: comparison/pdf_choices.py
description: One PDF that might be a part's drawing, with why it was found and how it ranks
---

# PDF candidate

One PDF suggested for one part: a path, a score, the reason, and what was found inside it.

## Why this shape

A file name that matches a model number does not prove the PDF is the right drawing. Each candidate therefore keeps its evidence, and the ranking only orders choices; a person approves. Every place that lists PDFs asks the same functions, so the order is the same on screen, in the search and in the report.

## Shape

- `candidate_matches` creates it from file and folder names: `path`, `score` (110 for a PEC number in the file name, down to about 20 for a supplier reference), `reason`, `lookup_kind`.
- `inspect_part_drawings` adds what the content says: `part_document`, `dimensional_pdf`, `dimension_pages`, `identity_in_content`, `pages_hint`, `mounting_drawing` (`True`, `False`, or `None` for unsure).
- A person adds: `manual`, `rejected`, `pdf_review`.
- `pdf_priority` ranks: not rejected, pinned, approved, PEC number match, model match, then purpose and score.
- `visible_pdf_choices` decides what is shown and removes copies with the same content. It returns **indexes into the original list**.
- `drop_undimensioned` hides a PDF with clearly no mounting sizes when another has them.

Citations: `input/bom_lookup.py:candidate_matches`, `input/pdf_search.py:inspect_part_drawings`, `input/pdf_search.py:mounting_drawing`, `comparison/pdf_choices.py:pdf_priority`, `comparison/pdf_choices.py:visible_pdf_choices`, `comparison/pdf_choices.py:recommended_pdf`, `comparison/all_parts.py:reference_candidates`, `comparison/all_parts.py:drop_undimensioned`

## Connected to

- **owned-by:** a [BOM inventory](../bom/bom-inventory.md) item, or a record in the [All Parts report](all-parts-report.md)
- **joins:** [PDF review](pdf-review.md) by content SHA-256; [folder index](folder-index.md) supplies the paths; [part lookup](part-lookup.md) saves it
- **looks-like-but-is-not:** an unresolved size in a [PDF reading](../drawings/pdf-reading.md), also called a candidate

## If you change this

- **Hits:** the **2. Parts & PDFs** tab; folder search; which PDFs the All Parts export links; `drop_undimensioned` also changes which PDFs of a [report row](../verdicts/report-row.md) are compared. A new field must be added to `MATCH_FIELDS` and to the checks in `PartPdfIndex.get`, or it is lost when a lookup is reused. Editing `comparison/pdf_choices.py`, `input/bom_lookup.py` or `input/pdf_search.py` discards saved [part lookups](part-lookup.md)
- **Does not hit:** how sizes are read or compared once a PDF is chosen; panel DXFs

## Surfaces

| Surface | Role |
|---|---|
| **2. Parts & PDFs** tab, All Parts window | show the choices |
| All Parts report | links the kept ones |

## See

- Process: [find part PDFs](../../processes/find-part-pdfs.md)
- Source: `comparison/pdf_choices.py`, `input/bom_lookup.py`, `input/pdf_search.py`
