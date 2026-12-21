# ocr: read scanned text, with a validated cache

**Reads:** page images from `input`.
**Does:** runs the OCR engine (`engine.py`) and keeps raw results (`cache.py`). A saved file is validated on read; a bad one falls back to real OCR.
**Writes:** text items with positions, and cache files.
**Check:** `tests/test_cache_damage_readers.py`. Tests block the real model unless marked `real_ocr`.
