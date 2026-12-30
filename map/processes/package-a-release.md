---
type: process
status: verified
description: A version tag becomes a tested Windows zip on GitHub
consumes: []
produces: []
---

# Package a release

A `v*` tag on GitHub becomes a zip people can run without Python.

## Input → Movement → Output

The tagged source and pinned dependencies go in. GitHub tests, builds and zips the app. A release with `PanelPartVerification-Windows-x64.zip` comes out.

## Why this shape

Tests run before the build, so a failing version is never released. The tag is written into the build, so the window title tells which version someone has.

## Steps

All in `.github/workflows/package-windows.yml`:

1. Install with `constraints.txt`, then run the tests.
2. Write the tag to `build/version.txt`. A manual run writes `unreleased build`.
3. PyInstaller packs `desktop_app.py`. Data and version details of the OCR packages are listed by hand (`--collect-*`, `--copy-metadata`).
4. Add `packaging/README-Windows.txt` and zip.
5. Upload the zip; create the GitHub release only for a tag.

`.github/workflows/tests.yml` runs the tests on pushes to `main` and on pull requests.

## If you change this

- **Hits:** a new or upgraded OCR dependency may need its own `--copy-metadata` line. The packed app can then fail only when OCR starts, which the tests do not show. `rules_fingerprint` reads the packed code too, so users may read their PDFs again after an update
- **Does not hit:** running from source with `run_desktop_app.bat`, which shows no version

`release_smoke.py` can drive the packed app; no workflow runs it.

## Surfaces

| Surface | Role |
|---|---|
| GitHub Actions, GitHub Releases | run and publish |

## See

- Rules: `CLAUDE.md`, "Dependencies" and "CI and release"
