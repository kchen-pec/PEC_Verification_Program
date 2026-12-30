---
type: object
cluster: drawings
universe: live
status: verified
entity: ocr/cache.py
description: Text the OCR model read from an image, saved so the slow model runs once
---

# OCR result

What PaddleOCR returned for one image, saved to disk. There are two kinds of saved file, and they are easy to mix up.

## Why this shape

The model is slow and the parsing rules change often. `CachedOcr` therefore saves the raw output under a key made from the pixels, the model settings and the library versions, with no code hash. Fixing a parsing rule never throws away OCR work.

## Shape

- **Raw output** (`CachedOcr`): one JSON per image in `ocr-raw-v1`. The model loads only on a miss. Used by [PDF reading](pdf-reading.md).
- **Page items** (`read_cached_items`): a list of text boxes tied to the file's SHA-256, used for the outline, the material list, drawing links and model-number search.
- Both are checked when read. A bad file counts as missing, so real OCR runs; it never crashes. A failed save does not fail the OCR.
- Entries unused for 30 days are removed at startup.

Citations: `ocr/cache.py:CachedOcr`, `ocr/cache.py:read_cached_items`, `ocr/cache.py:ocr_identity`, `ocr/engine.py:create_ocr`, `ocr/engine.py:run_ocr`, `input/pdf_folder_index.py:prune_stale_pdf_cache`

## Connected to

- **owned-by:** an image's pixels (raw output) or a PDF's SHA-256 (page items)
- **joins:** [PDF reading](pdf-reading.md), [outline device](../bom/outline-device.md), [material row](../bom/material-row.md), [folder index](../part-pdfs/folder-index.md)
- **looks-like-but-is-not:** a [saved check](../verdicts/saved-check.md) (`BomCheckCache`), which stores a finished comparison

## If you change this

- **Hits:** `create_ocr` or `OCR_SETTINGS`: all saved raw OCR is ignored and read again. `run_ocr`: every OCR reader named above. The `read_cached_items` format: the outline, material, drawing-link and model-search caches
- **Does not hit:** PDFs with readable text on the pages used; panel DXFs

## Surfaces

| Surface | Role |
|---|---|
| **Run workflow**, Verification tab | read and write |
| `pdf-cache\ocr-raw-v1` | saved raw output |

Tests block the real model unless marked `real_ocr` (`tests/conftest.py`).

## See

- Source: `ocr/cache.py`, `ocr/engine.py`
