"""Explicit identities: BOM numbers are local to a panel and BOM source."""

from collections import defaultdict


def identifier(value):
    return "" if value is None else str(value).strip()


def panel_mark(record):
    explicit = identifier(record.get("panel_mark"))
    if explicit:
        return explicit
    # Backward compatibility with the supplied MK.001/detail-A input.
    prefix, separator, _ = identifier(record.get("instance_id")).partition("/")
    return prefix if separator and prefix.startswith("MK.") else ""


def bom_key(record):
    return (
        identifier(record.get("bom_scope")) or "panel",
        panel_mark(record),
        identifier(record.get("item_number")),
    )


def scoped_bom_index(records):
    index = defaultdict(list)
    for record in records:
        key = bom_key(record)
        if key[2]:
            index[key].append(record)
    return index


def part_index(records):
    """Only use declared aliases; never guess from dimension similarity."""
    index = defaultdict(list)
    for record in records:
        aliases = record.get("aliases", [])
        if not isinstance(aliases, list):
            raise ValueError("Part aliases must be a list")
        for key in {
            identifier(v) for v in [record.get("part_number"), *aliases]
        } - {""}:
            index[key].append(record)
    return index


def format_bom_key(key):
    scope, panel, item = key
    return "/".join(piece for piece in (scope, panel, item) if piece)
