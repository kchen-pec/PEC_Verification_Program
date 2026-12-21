# input: read the files the app is given

**Reads:** panel and part DXF files, part and BOM PDFs, search folders, annotation files.
**Does:** extracts raw drawing data (`dxf.py`, `part.py`, `panels.py`), finds and indexes PDFs (`pdf_search.py`, `pdf_folder_index.py`, `part_pdf_index.py`), and reads BOM tables (`bom_*.py`). Every saved cache read is validated; a damaged one is treated as a miss and re-read, never a crash.
**Writes:** dictionaries for `grouping` and `comparison`, plus caches under `app_cache_root()`.
**Check:** `tests/test_dxf.py`, `tests/test_cache_damage_readers.py`, `tests/test_dxf_callout_edge_cases.py`.
