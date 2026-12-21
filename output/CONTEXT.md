# output: write results to disk safely

**Reads:** results from `comparison`.
**Does:** writes files atomically (`serialization.py`: `atomic_write`, `create_temp_file`) and applies PDF review marks (`pdf_review.py`). A folder that denies writes must raise at once, not hang.
**Writes:** project, progress and report files.
**Check:** `tests/test_atomic_write_denied.py`.
