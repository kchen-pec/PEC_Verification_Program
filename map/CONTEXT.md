# How this map works

**Reads:** the source of this repo. **Holds:** 21 object cards, 5 process cards, one change index. **Checked by:** the commands below.

## State

All cards were checked against the source at commit 62e8261 on 2026-12-30. `status: verified` means the cited code was read, not that every caller was run in the app. The files listed as leftover or command line below have no card.

## Universes

- **live**: a visible button or the running app reaches it.
- **leftover**: code is there, but no visible button starts it. Change it only if that is the task.

Leftover without a card: the measurement comparison inside `bom_pdf_ui.py` (off because `pdf_discovery_only` is set), `part_discovery_ui.py` as a tab (made, never shown), `component_cross_reference_ui.py`, `comparison_summary_ui.py`. Command line only: `pipeline/`, `comparison/linking.py`, `comparison/report.py`, `comparison/measurements.py`, `pdf/rendering.py`.

## Citations

A citation is a file and a name, such as `input/part.py:extract_part`, not a line number. Lines move with every edit; a name breaks only when the thing is renamed or removed, and then `tests/test_map_citations.py` fails.

## Updating

When a change makes a card wrong, fix the card in the same commit. Nothing can check "Hits" and "Does not hit" for you: grep before you write one.

1. Copy a file from `_templates/`. Allowed values are in [_meta/schema.md](_meta/schema.md).
2. From `map/`, run `python -I _tools/index.py objects/drawings objects/bom objects/part-pdfs objects/verdicts processes`.
3. Run `python -I _tools/links.py` from `map/`, and `python -m pytest -q tests/test_map_citations.py` from the repo root.
4. Add a line to [effects/CONTEXT.md](effects/CONTEXT.md) if people would look for it there.
