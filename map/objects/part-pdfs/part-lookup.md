---
type: object
cluster: part-pdfs
universe: live
status: verified
entity: input/part_pdf_index.py
description: The saved answer to "which PDFs did we find for this part", reused if nothing changed
---

# Part lookup

A saved search result for one part: its PDFs and their evidence. In code, an entry in `PartPdfIndex`.

## Why this shape

Reading and checking library PDFs takes most of a search. An answer may be reused only when the folder list, the search rules and the content of every PDF in it are unchanged, so a saved answer cannot hide a new or replaced file that the folder list knows about.

## Shape

- Saved under `parts` inside the folder-index folder, one file per scope (folders, mode, and all parts in the search).
- `generation` covers the paths and index time; `rules` is `search_rules_fingerprint()`; `sha256` checks the file itself.
- `get` returns `None` for any mismatch, and that part is searched again.
- `save` hashes PDFs eight at a time, twice: before and after. A PDF that changes in between stops the search with an error.

Citations: `input/part_pdf_index.py:PartPdfIndex`, `input/part_pdf_index.py:search_rules_fingerprint`, `input/part_pdf_index.py:MATCH_FIELDS`

## Connected to

- **owns:** saved copies of [PDF candidates](pdf-candidate.md)
- **owned-by:** a [folder index](folder-index.md)
- **looks-like-but-is-not:** a [PDF review](pdf-review.md), which is a person's decision and survives rule changes

## If you change this

- **Hits:** the time taken by the next search. Its fingerprint is a **hand-written list** of modules, separate from `rules_fingerprint`, and does not follow imports: add a module there if it starts to affect searching
- **Does not hit:** saved PDF readings, saved OCR, saved reviews; the hidden comparison cache

## Surfaces

| Surface | Role |
|---|---|
| **Run workflow** and All Parts search | read and write; no screen shows it |

## See

- Source: `input/part_pdf_index.py`
