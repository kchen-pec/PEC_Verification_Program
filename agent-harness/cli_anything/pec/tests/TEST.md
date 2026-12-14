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

Run on 2026-12-14 with `CLI_ANYTHING_FORCE_INSTALLED=1`.

```
============================= test session starts =============================
platform win32 -- Python 3.11.9, pytest-9.1.1, pluggy-1.6.0 -- <repo>\venv\Scripts\python.exe
hypothesis profile 'default'
rootdir: <repo>
configfile: pyproject.toml
plugins: anyio-4.15.1, hypothesis-6.170.32, platformdirs-4.12.1
collecting ... collected 17 items

agent-harness/cli_anything/pec/tests/test_core.py::test_session_round_trip_and_history PASSED [  5%]
agent-harness/cli_anything/pec/tests/test_core.py::test_project_new_never_overwrites_foreign_files PASSED [ 11%]
agent-harness/cli_anything/pec/tests/test_core.py::test_load_part_json_stale_detection_and_export_guards PASSED [ 17%]
agent-harness/cli_anything/pec/tests/test_core.py::test_load_part_rejects_other_files[a.txt-x] PASSED [ 23%]
agent-harness/cli_anything/pec/tests/test_core.py::test_load_part_rejects_other_files[a.json-[]] PASSED [ 29%]
agent-harness/cli_anything/pec/tests/test_core.py::test_load_part_rejects_other_files[a.json-{"other": 1}] PASSED [ 35%]
agent-harness/cli_anything/pec/tests/test_core.py::test_split_line_keeps_windows_paths PASSED [ 41%]
agent-harness/cli_anything/pec/tests/test_core.py::test_errors_are_json_and_nonzero PASSED [ 47%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_help PASSED  [ 52%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_reviewed_parts_match_app_expectations PASSED [ 58%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_unreviewed_pdf_never_passes PASSED [ 64%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_dxf_part PASSED [ 70%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_change_undo_redo_and_dry_run PASSED [ 76%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_changed_source_blocks_compare PASSED [ 82%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_replaced_source_pdf_blocks_review PASSED [ 88%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_bom_find PASSED [ 94%]
agent-harness/cli_anything/pec/tests/test_full_e2e.py::test_repl PASSED  [100%]

============================= 17 passed in 14.02s =============================
```
