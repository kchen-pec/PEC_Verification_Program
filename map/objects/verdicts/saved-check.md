---
type: object
cluster: verdicts
universe: leftover
status: verified
entity: comparison/bom_check_cache.py
description: Saved results of the hidden BOM comparison, and the fingerprint that also guards saved PDF readings
---

# Saved check

A comparison result kept on disk by the BOM comparison that no visible button starts. **The same file holds `rules_fingerprint`, which is live and matters to everyone.**

## Why this shape

A saved answer is only right while the rules that made it are unchanged. So the key contains a hash of the running code, and a rule change makes old answers unreachable without anyone deleting them.

## Shape

- `BomCheckCache` stores `extractions` and `results`. A bad file counts as a miss. Only `comparison/bom_auto_compare.py` uses it. The visible BOM tab is discovery-only; `release_smoke.py` drives the hidden part.
- `rules_fingerprint('extraction')` is **live**: `input/pdf_dimensions.py` puts it in the name of every saved [PDF reading](../drawings/pdf-reading.md).
- `rules_fingerprint('comparison')` adds the comparing and DXF modules, for this cache only.
- `with_imports` follows project imports by itself. `CANNOT_CHANGE_A_READING` lists the few imported names left out.

Citations: `comparison/bom_check_cache.py:BomCheckCache`, `comparison/bom_check_cache.py:rules_fingerprint`, `comparison/bom_check_cache.py:with_imports`, `comparison/bom_check_cache.py:CANNOT_CHANGE_A_READING`, `comparison/bom_auto_compare.py:compare_available_bom_pdfs`

## Connected to

- **owned-by:** a part, a PDF and a panel, by content hash
- **looks-like-but-is-not:** saved [OCR results](../drawings/ocr-result.md); [folder index](../part-pdfs/folder-index.md); [part lookup](../part-pdfs/part-lookup.md), which has its own hand-written fingerprint

## If you change this

- **Hits:** the order or content of the list in `rules_fingerprint` throws away every saved PDF reading, so the next run is slow. A name wrongly added to `CANNOT_CHANGE_A_READING` leaves **old, wrong readings in use**
- **Does not hit:** saved raw OCR; saved part lookups; Verification results, which are not saved here

## Surfaces

| Surface | Role |
|---|---|
| No visible button | the comparison half |
| `%LOCALAPPDATA%\PanelPartVerification\bom-checks` | saved files; pruned by `input/pdf_folder_index.py:prune_stale_pdf_cache` |

## See

- Source: `comparison/bom_check_cache.py`, `comparison/bom_auto_compare.py`
