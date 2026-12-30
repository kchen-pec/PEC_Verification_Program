---
type: object
cluster: verdicts
universe: live
status: verified
entity: comparison/compatibility_scope.py
description: Which panel items a part must match, which are panel layout, and which no rule covers
---

# Comparison scope

The split of a panel detail into what the part must supply and what is only the panel's own layout.

## Why this shape

A part drawing rarely prints the spacing between separate parts, so asking for it would fail good parts. But a silently ignored item could hide a wrong part, so an item no rule names blocks a clean match.

## Shape

- `PANEL_ITEM_KINDS` lists the categories known in each section of a detail. `_NOT_PANEL_ITEMS` names lists that are not requirements. `unknown_items` returns the rest, which blocks.
- `scope_compatibility` works on copies. It keeps cutouts and hole sizes, keeps spacing only when the part names the same spacing feature, and moves the rest to layout with a `context_reason`.
- `panel_layout` collects layout once per detail over all parts, and follows a person's choices from [ownership assignment](ownership-assignment.md).

Citations: `comparison/compatibility_scope.py:PANEL_ITEM_KINDS`, `comparison/compatibility_scope.py:unknown_items`, `comparison/compatibility_scope.py:scope_compatibility`, `comparison/compatibility_scope.py:cutout_requirement`, `comparison/compatibility_scope.py:hole_requirement`, `comparison/compatibility_scope.py:spacing_feature`, `comparison/compatibility_scope.py:panel_layout`

## Connected to

- **owned-by:** each run of [detail comparison](detail-comparison.md) with scope `cutout_diameter`; the unknown-item check runs in both scopes
- **joins:** [panel detail](../drawings/panel-detail.md): its sections and categories must be listed here
- **looks-like-but-is-not:** `comparison/all_parts.py:scope_outline_parts`, which picks report rows; `comparison/report_verification.py:_component_scopes`, which suggests which part of a detail belongs to a report's component

## If you change this

- **Hits:** depends on the part you edit
  - `PANEL_ITEM_KINDS`, `unknown_items`: every verdict, in both scopes
  - `scope_compatibility`: report rows, ownership results and [saved checks](saved-check.md)
  - `panel_layout`: the Panel Layout tab, ownership and the JSON report
- **Does not hit:** `scope_compatibility` does not change **Verify assigned details** for hand-added parts, which uses scope `all`. Nothing here changes what is read from either drawing; saved PDF readings; PDF choice

## Surfaces

| Surface | Role |
|---|---|
| Verification tab, Panel Layout | shows the moved items |

## See

- Source: `comparison/compatibility_scope.py`
