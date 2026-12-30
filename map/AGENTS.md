# PEC repo map: entry

Cards about what this app is made of and what a change reaches. The code is the truth; when a card and the code disagree, fix the card.

## Where to go

| You want to | Open |
|---|---|
| Change something | [effects/CONTEXT.md](effects/CONTEXT.md), then only the cards it names |
| Know what a thing is | [objects/CONTEXT.md](objects/CONTEXT.md) |
| Follow a flow from start to finish | [processes/_index.md](processes/_index.md) |
| Know the map's limits, or update it | [CONTEXT.md](CONTEXT.md) |

Rules and decisions are in the root `CLAUDE.md`; BOM words are in `GLOSSARY.md`. This map does not repeat them.

## The app in three lines

1. **BOM Verification** tab: BOM, material list and outline → parts → their PDFs → an All Parts report. It never compares sizes.
2. **Verification** tab: panel DXF details and part drawings, or that report → a person links parts to details → a status.
3. Command line (`main.py`, `pipeline/`): its own flow, but it shares the reading and comparison code.

## Names that mislead

| Name | Not to be confused with |
|---|---|
| `input/pdf_dimensions.py`: reads pages, decides which label belongs to which number | `parsing/pdf_dimensions.py`: turns one text into a size; holds `CUTOUT` |
| `comparison/all_parts_report.py`: draws the All Parts PDF | `comparison/report_verification.py`: checks an imported one. `comparison/report.py`: command line only |
| **Run workflow**: `BomWorkflowFrame` in `bom_workflow_ui.py` | `comparison/bom_workflow.py`: helpers that join project data. `pipeline/`: command line |
| Panel detail: a DETAIL view of the DXF | `detail` on an outline device: only a printed name |
| "Review" | five things, listed in [pdf-review](objects/part-pdfs/pdf-review.md) |
| "Candidate": a PDF that may be a part's drawing | `candidates` in a PDF reading: sizes found on its pages |

Four saved things that are easy to mix up:

| Saved | Remade when |
|---|---|
| [OCR result](objects/drawings/ocr-result.md) | the image or OCR settings change |
| [PDF reading](objects/drawings/pdf-reading.md) | the PDF or a module in `rules_fingerprint` changes |
| [part lookup](objects/part-pdfs/part-lookup.md) | the files or a module in `search_rules_fingerprint` change |
| [saved check](objects/verdicts/saved-check.md) | as PDF reading, plus the comparison rules; hidden feature |
