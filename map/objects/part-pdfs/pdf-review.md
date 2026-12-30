---
type: object
cluster: part-pdfs
universe: live
status: verified
entity: comparison/pdf_match_memory.py
description: A person's decision that a PDF is, or is not, the drawing for a part
---

# PDF review

An `approved` or `rejected` decision about one PDF for one part, with a note, pages and time. On this map "PDF review" always means this one.

## Why this shape

The decision is tied to the part's identity and the PDF's content, not to a path or project, so it works again in the next job and stops working when the file changes.

## Shape

- Table `pdf_reviews` in `reviewed-pdfs.sqlite`, keyed by `part_identity` and `sha256`; also copied to `pdf_reviews` on the inventory item.
- `review_identity` uses PEC number plus manufacturer text. With no usable model number it also includes the project, so a vague part cannot teach other projects.
- `restore_pdf_reviews` hashes the files again, follows a moved file by content, and sets `confirmed_pdf` only when exactly one is approved. It never restores where a part goes on the panel.
- The All Parts search and the Verification run restore rejections only (`apply_rejections`).

Citations: `comparison/pdf_match_memory.py:review_identity`, `comparison/pdf_match_memory.py:remember_review`, `comparison/pdf_match_memory.py:reject_bom_pdf`, `comparison/pdf_match_memory.py:propagate_review`, `comparison/pdf_match_memory.py:restore_pdf_reviews`, `comparison/all_parts.py:apply_rejections`

## Connected to

- **owned-by:** a part identity, across projects
- **joins:** [PDF candidate](pdf-candidate.md) by SHA-256; [BOM inventory](../bom/bom-inventory.md) items
- **looks-like-but-is-not:** four other things called "review":
  - `output/pdf_review.py`: decisions about sizes in a reading, made in an exported review file
  - `comparison/manual_review.py`: [manual correction](../verdicts/manual-correction.md)
  - `comparison/assignment_review.py`: saved [ownership assignments](../verdicts/ownership-assignment.md)
  - `REVIEW`: a status word used almost everywhere

## If you change this

- **Hits:** `review_identity` orphans every saved decision; the store path is written out in six modules (grep `reviewed-pdfs.sqlite`); `reviewed-pdfs.sqlite` also holds drawing links (`comparison/drawing_catalogue.py`)
- **Does not hit:** size reading; saved part lookups; exported reports (importing one drops `pdf_review`)

## Surfaces

| Surface | Role |
|---|---|
| **2. Parts & PDFs** tab | writes approvals and rejections |
| Search, project build, Verification run | read |

## See

- Source: `comparison/pdf_match_memory.py`
