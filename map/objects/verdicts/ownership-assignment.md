---
type: object
cluster: verdicts
universe: live
status: verified
entity: comparison/component_assignment.py
description: Which part must supply each size or hole of a detail, when several parts share it
---

# Ownership assignment

A map from each requirement of a detail to its owner: a part file, the panel itself (`assembly`), or nobody yet (`None`).

## Why this shape

Several parts can share one detail. Putting their sizes in one pool would let two wrong parts pass together, so each requirement has one owner. A person decides; the app only suggests.

## Shape

- Key: `section:handle`, from `requirement_id`. Without a handle it is `section:unlocated:<index>`.
- There are **two** assignment steps. *Detail links* say which parts belong to which detail (`detail_assignment_ui.py`, stored in `_reviewed_detail_parts`). *Ownership*, this card, goes one level deeper, to each size.
- `suggest_assignments` suggests an owner only when exactly one part can supply the item. It never moves a hole to Panel Layout. **Prepare and Assign Parts** returns before this code, so the normal flow does not reach it.
- `compare_assigned_detail` refuses unknown ids. An unassigned item or an unreviewed suggestion stays in review.
- `restore_assignments` needs the same panel hash, the same requirement ids and the same part file hashes.

Citations: `comparison/component_assignment.py:requirement_id`, `comparison/component_assignment.py:requirements`, `comparison/component_assignment.py:suggest_assignments`, `comparison/component_assignment.py:compare_assigned_detail`, `comparison/assignment_review.py:restore_assignments`, `detail_assignment_ui.py:assign_before_verification`, `detail_assignment_ui.py:compare_selected`, `desktop_app.py:_apply_component_assignments`

## Connected to

- **owned-by:** one [panel detail](../drawings/panel-detail.md)
- **joins:** [detail comparison](detail-comparison.md), run per part; [manual correction](manual-correction.md), which moves a key when it moves an item
- **looks-like-but-is-not:** [report row](report-row.md) `detail_links`, which come from the report and which **Verify assigned details** drops in favour of the person's links; `comparison/switch_links.py`, which links outline switches to BOM rows

## If you change this

- **Hits:** changing `requirement_id` breaks saved ownership maps, `detail_links` in reports (`comparison/report_verification.py:compare_report_part` uses the same ids) and Panel Layout choices
- **Does not hit:** what is read from drawings; results of report rows, which never use `compare_assigned_detail`

## Surfaces

| Surface | Role |
|---|---|
| Assign parts to details window | writes detail links |
| **Assign Detail Components** | writes ownership; disabled for report rows |
| **Save JSON Report** | writes both |

## See

- Process: [prepare and verify](../../processes/prepare-and-verify.md)
- Source: `comparison/component_assignment.py`, `comparison/assignment_review.py`, `detail_assignment_ui.py`
