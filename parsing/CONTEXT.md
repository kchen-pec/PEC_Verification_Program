# parsing: turn drawing text into numbers

**Reads:** dimension and annotation text from `input`.
**Does:** reads a value, unit, tolerance and count from text. A number that cannot be read is returned as unresolved, not guessed.
**Writes:** parsed measurements for `grouping`.
**Check:** `tests/test_cache_damage_readers.py` (huge-number input), `tests/test_edge_cases.py`.
