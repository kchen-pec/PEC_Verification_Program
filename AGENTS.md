# PEC Panel Part Verification

Windows Tkinter app that checks panel DXF drawings against part and BOM PDFs. See `README.md` for what it does.

## Run and test

- App: `run_desktop_app.bat` (uses the repo's `venv`). Tests: `python -m pytest -q`, about 8 minutes for the full suite; run single files while iterating. CI also runs `ruff check .` (syntax errors and undefined names only).
- Tests block the real PaddleOCR model unless a test is marked `real_ocr` (`tests/conftest.py`). They also point `LOCALAPPDATA` at a temp folder, so they never touch your real caches.
- `test_live_verification_reports_pdf_page_and_cancels_cleanly` waits on threads; if it fails once in a full run, rerun it alone before treating it as a real failure.

## Dependencies

- Keep `pymupdf` below 2 (`requirements.txt`). PyMuPDF 2.x changes table detection and 5 table-reading tests fail on 2.2 until that code is ported.
- `constraints.txt` pins the direct dependencies to the versions CI last passed on; both workflows install with `-c constraints.txt`. To upgrade one, change its line there, run the tests, commit. Transitive packages still float.
- `opencv-contrib-python`, `paddleocr` and `paddlepaddle` are pinned together; don't add `opencv-python`, it overwrites the same cv2 files.

## CI and release

- `.github/workflows/tests.yml` runs the full suite on every push to `main` and on pull requests.
- `.github/workflows/package-windows.yml` runs the tests, builds the exe with PyInstaller and publishes a release, only on `v*` tags or a manual run.
- The window title shows the tag: the package workflow writes it into the build. A source checkout shows no version.
- `gh` is installed at `C:\Program Files\GitHub CLI\gh.exe` and may not be on `PATH` in an old shell.

## Git

- Stage with `git add -u` plus named new files, not `git add -A`. `.claude/` (agent worktrees, 160 MB) is gitignored, but new untracked files such as scratch scripts are not.
- Style is `pyink` (`pyproject.toml`: line length 80). It isn't enforced in CI, and the codebase isn't uniformly formatted, so don't reformat files you aren't otherwise changing.

## Caches

Saved OCR and PDF data live under `app_cache_root()/PanelPartVerification` (`ocr-raw-v1`, `pdf-cache`, `bom-checks`, `folder-index`). `prune_stale_pdf_cache` removes entries unused for 30 days; reading an OCR entry or a saved BOM check counts as use. Saved OCR files are validated on read (`ocr/cache.py`); a bad file must fall back to real OCR, never crash.

## Choosing and reading part PDFs

- A part's PDF with clearly no mounting dimensions is skipped when another has them: `drop_undimensioned` in `comparison/all_parts.py`, fed by `mounting_drawing` in `input/pdf_search.py`. When unsure, the PDF is kept; a page with two sizes on lines of their own counts as unsure (`BARE_DECIMAL` in `input/pdf_search.py`: unit marks, Ø, R and non-breaking spaces count). An unsure re-read clears a stored "none".
- Folder search hashes every library PDF it reads, eight at a time, so a replaced file is noticed.

## BOM rows and Not in BOM

- Terms are in `GLOSSARY.md`.
- A BOM line with a quantity and part number but no readable item number stops the read (`input/bom_tables.py`).
- The All Parts export keeps a material-list row only for an outline device whose tag no BOM row lists, marked `not_in_bom` (`_select_not_in_bom` in `comparison/all_parts.py`). Exporting after Load project goes through the same `scope_outline_parts` as Run workflow. A different model for a listed tag stays a conflict on the BOM row. A BOM row tagged only because its model matches does not list that device.

## Rules and what enforces them

When the user corrects you, fix the mistake and add a row here. If a row has no check and the mistake repeats, add one. Drop a row once the mistake can't happen.

| Rule | Enforced by |
| --- | --- |
| Anything unchecked on a panel detail blocks a clean match. Use `clean_match()`, not `requirements_satisfied` alone | `PANEL_ITEM_KINDS` in `comparison/compatibility_scope.py`: a section or category missing there blocks the match. `tests/test_nothing_left_unchecked.py` tries every one that is listed. A size a person leaves Unassigned blocks too; only their own Panel Layout choice moves it out of the match |
| A detail row is green only if every report row under it is. Only PDFs of one row are alternatives, and the part row shows and opens the best of them | `detail_row_status` in `comparison/report_verification.py`; `tests/test_report_verification.py` |
| Screens compare a loaded part through `compare_record`, which follows the report rules whenever the record has a `report_row`. Only Assign Detail Components uses `compare_assigned_detail`, never for report rows | `tests/test_one_report_comparison.py` (any new file calling the functions beneath fails). Not covered: another `compare_assigned_detail` call inside `desktop_app.py` |
| A module that changes what a PDF reads as is in `rules_fingerprint` | `with_imports` in `comparison/bom_check_cache.py` adds every project import by itself; only the names in `CANNOT_CHANGE_A_READING` are left out. `tests/test_rules_fingerprint_list.py`. Not covered: the hand-written versions in `input/pdf_model_ocr.py` keys |
| README and this file name only real files and buttons. Bold is only for names the app shows | `tests/test_docs_name_real_things.py` (every bold name; code files anywhere, other files in backticks). Not covered: `packaging/README-Windows.txt`, which marks no names |
| A change that alters behaviour, a rule or a decision updates this file and `AGENTS.md` in the same commit. The two stay identical | `tests/test_agents_file_matches.py` (identical only; noticing what needs writing is judgment) |
| Read a PDF with `reading_pdf` from `input/pdf_open.py`, never `pymupdf.open`: MuPDF errors are not `RuntimeError`, so one damaged file aborted a whole search | `tests/test_damaged_inputs.py` |
| Before saying the app shows a result, trace it from a button or run it in the window. A function result is not an app result: the BOM tab is discovery-only and never compares, and Prepare and Assign Parts returns before the automatic ownership suggestions | nothing; judgment |

## Decisions already made

Don't re-propose these unless the trigger changes: no checksum on OCR cache files; no rewrite of the ~1 GB git history; split `bom_pdf_ui.py` and `desktop_app.py` only when already editing them.

A report part with nothing on the Review or Missing tabs shows **VALUES MATCH** even when its model, unread PDF pages and placement are unconfirmed (user's choice, 2026-12-28). A part added with **Add Part Drawings** already shows PASS then.

Don't skip hashing a PDF because its size and date are unchanged, though it would be faster: `tests/test_part_pdf_index.py` requires noticing such a replacement.

Fix a wrong drawing choice with a general rule, not a rejection or special case for one part.
