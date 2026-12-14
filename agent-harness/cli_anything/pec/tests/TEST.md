# cli-anything-pec tests

## Test plan

- `test_core.py`: no app subprocess. Session create/open/undo/redo/save rules,
  part JSON loading, stale-file detection, export path guards, REPL line
  splitting, CLI errors.
- `test_full_e2e.py`: the installed command running the real app on the captured
  drawings in `tests/fixtures/real_drawings`, with OCR off.

Workflow scenarios:

| Workflow | Operations | Verified |
| --- | --- | --- |
| Check reviewed part drawings | project new, panel set, part add (decisions) x3, compare, report export | statuses equal the app's own regression expectations; report hashes |
| Unreviewed PDF | part add drawing.pdf, compare | unapproved values never PASS |
| DXF part | part add part.dxf | measurement extracted |
| Change and undo | part remove, undo, redo; --dry-run | results cleared on change; inputs restored |
| BOM search | bom find | candidate PDF path returned |
| REPL | project new, panel set, quit over stdin | Windows paths survive; project saved |

Not covered: live OCR, desktop GUI round trip, an agent-driven task.

## Results

Run on 2026-12-14 with `CLI_ANYTHING_FORCE_INSTALLED=1`, on a working tree that also
has uncommitted edits to `input/pdf_dimensions.py` and `ocr/engine.py`.

```
============================= test session starts =============================
platform win32 -- Python 3.11.9, pytest-9.1.1, pluggy-1.6.0 -- <repo>\venv\Scripts\python.exe
hypothesis profile 'default'
rootdir: <repo>
configfile: pyproject.toml
plugins: anyio-4.15.1, hypothesis-6.170.32, platformdirs-4.12.1
collecting ... collected 16 items

agent-harness/cli_anything/pec/tests/test_core.py::test_session_round_trip_and_history PASSED [  6%]
agent-harness/cli_anything/pec/tests/test_core.py::test_project_new_never_overwrites_foreign_files PASSED [ 12%]
agent-harness/cli_anything/pec/tests/test_core.py::test_load_part_json_stale_detection_and_export_guards PASSED [ 18%]
agent-harness/cli_anything/pec/tests/test_core.py::test_load_part_rejects_other_files[a.txt-x] PASSED [ 25%]
agent-harness/cli_anything/pec/tests/test_core.py::test_load_part_rejects_other_files[a.json-[]] PASSED [ 31%]
agent-harness/cli_anything/pec/tests/test_core.py::test_load_part_rejects_other_files[a.json-{"other": 1}] PASSED [ 37%]
agent-harness/cli_anything/pec/tests/test_core.py::test_split_line_keeps_windows_paths PASSED [ 43%]
agent-harness/cli_anything/pec/tests/test_core.py::test_errors_are_json_and_nonzero PASSED [ 50%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_help PASSED  [ 56%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_reviewed_parts_match_app_expectations PASSED [ 62%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_unreviewed_pdf_never_passes PASSED [ 68%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_dxf_part PASSED [ 75%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_change_undo_redo_and_dry_run PASSED [ 81%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_changed_source_blocks_compare PASSED [ 87%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_bom_find PASSED [ 93%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_repl PASSED  [100%]

============================= 16 passed in 13.80s =============================
```
