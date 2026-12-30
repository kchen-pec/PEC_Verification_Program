---
type: object
cluster: bom
universe: live
status: verified
entity: comparison/switch_links.py
description: Which device tag a control-switch nameplate stands for, and so which BOM rows
---

# Switch link

The link from a control-switch nameplate (`NP...`) to one device tag, and through the BOM `location` column to its parts.

## Why this shape

A switch nameplate says what the switch does, not its tag. One whole tag printed in the text settles it; anything less needs a person, because two switches on a panel often use the same model.

## Shape

- Stored as `switch_bindings[np_tag]` = device tag, outline SHA-256, review note.
- `link_status`: `REVIEWED`, `PRINTED TAG`, or `CHOOSE TAG / REVIEW`.
- One device tag can belong to only one nameplate; a second is refused by name.
- Confirming needs a note and unchanged outline and BOM files.
- `location_tags` splits a location text into tags. `bom_location_indexes` finds the rows.

Citations: `comparison/switch_links.py:outline_switches`, `comparison/switch_links.py:resolve_switch_link`, `comparison/switch_links.py:confirm_switch_link`, `comparison/switch_links.py:location_tags`, `comparison/switch_links.py:bom_location_indexes`

## Connected to

- **owned-by:** an [outline device](outline-device.md) of kind `nameplate`
- **joins:** [BOM row](bom-row.md) through `location`
- **looks-like-but-is-not:** `bom_bindings`, a person's link from any nameplate straight to a BOM row

## If you change this

- **Hits:** `outline_groups` and `outline_pdf_targets`. `location_tags` is used much more widely: outline checking, All Parts scoping and Not in BOM, and `bom_match_ui.py`
- **Does not hit:** PDF choices already made (`clear_switch_link` leaves them); rows that are not control switches, unless `location_tags` changes

## Surfaces

| Surface | Role |
|---|---|
| **2. Parts & PDFs** tab, `bom_pdf_ui.py` | shows, confirms, clears |

## See

- Source: `comparison/switch_links.py`
