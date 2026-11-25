"""Trace an outline switch through exact BOM Location tags to its own PDFs."""

from copy import deepcopy
import re

from comparison.pdf_choices import is_excluded_part, visible_pdf_choices
from input.pdf_dimensions import file_digest
from comparison.part_discovery import component_pdf_required


def location_tags(value):
    """Expand printed ranges; preserve zeros and require whole device tags."""
    text = re.sub(r"\([^)]*\)", "", str(value).upper())
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    pattern = re.compile(
        r"(?<![A-Z0-9/-])([A-Z0-9]*[A-Z]|[A-Z0-9]+-)(\d+)"
        r"\s*(?:-|THRU|TO)\s*\1(\d+)(?![A-Z0-9/-])"
    )

    def expand(match):
        start, end = int(match[2]), int(match[3])
        if not 0 <= end - start <= 100:
            return match[0]
        width = len(match[2]) if match[2].startswith("0") else 0
        return ", ".join(
            match[1] + str(n).zfill(width) for n in range(start, end + 1)
        )

    text = pattern.sub(expand, text)
    text = re.sub(r"\s*-\s*", "-", text)
    return sorted(
        set(re.findall(r"[A-Z0-9]+(?:[-/][A-Z0-9]+)*", text))
        - {
            "AND",
            "TO",
            "THRU",
            "LOCATION",
            "N",
            "A",
            "N/A",
        }
    )


def is_control_switch(row):
    return not is_excluded_part(row) and bool(
        re.search(r"\bCONTROL\s+SWITCH\b", row.get("description", ""), re.I)
    )


def bom_location_indexes(project, tag):
    tags = location_tags(tag)
    if len(tags) != 1:
        raise ValueError("Choose one device tag")
    return [
        index
        for index, item in enumerate(project["items"])
        if not is_excluded_part(item["bom"])
        and tags[0] in location_tags(item["bom"].get("location", ""))
    ]


def _valid_binding(project, np_tag):
    organization = project.get("outline_organization") or {}
    binding = organization.get("switch_bindings", {}).get(np_tag)
    if binding and binding.get("outline_sha256") == organization["tree"][
        "outline"
    ].get("sha256"):
        return binding
    return None


def outline_switches(project):
    """Possible tags are suggestions until there is printed or reviewed evidence."""
    tree = (project.get("outline_organization") or {}).get("tree")
    if not tree:
        return []
    bom_switch_tags = {
        tag
        for item in project["items"]
        if is_control_switch(item["bom"])
        for tag in location_tags(item["bom"].get("location", ""))
    }
    switches = []
    for node in tree["nodes"]:
        if node["kind"] != "nameplate" or not component_pdf_required(node):
            continue
        rows = [
            c
            for c in node.get("candidates", [])
            if is_control_switch(c["material"])
        ]
        rows += [
            c
            for n in tree["nodes"]
            if n["kind"] == "device_part" and n.get("parent_tag") == node["tag"]
            for c in n.get("candidates", [])
            if is_control_switch(c["material"])
        ]
        printed_tags = {
            tag
            for tag in bom_switch_tags
            if tag == node["tag"].upper()
            or re.search(
                r"(?<![A-Z0-9/-])" + re.escape(tag) + r"(?![A-Z0-9/-])",
                node["nameplate"]["text"].upper(),
            )
        }
        if (
            not rows
            and not printed_tags
            and not (node.get("role") or "").startswith("control_switch:")
        ):
            continue
        possible = sorted(
            {
                tag
                for c in rows
                for tag in location_tags(c["material"]["device"])
            }
            | printed_tags
        )
        binding = _valid_binding(project, node["tag"])
        if binding and binding["device_tag"] not in possible:
            possible.append(binding["device_tag"])
        location = next(
            (
                loc
                for loc in tree["outline"].get("nameplate_locations", [])
                if loc["tag"] == node["tag"]
            ),
            None,
        )
        # Only a whole tag printed in the outline or nameplate text can resolve this automatically.
        printed = [tag for tag in possible if tag in printed_tags]
        switches.append(
            {
                "np_tag": node["tag"],
                "label": node["nameplate"]["text"],
                "possible_tags": possible,
                "source": deepcopy((location or {}).get("source")),
                "device_tag": binding["device_tag"]
                if binding
                else printed[0]
                if len(printed) == 1
                else None,
                "link_status": "REVIEWED"
                if binding
                else "PRINTED TAG"
                if len(printed) == 1
                else "CHOOSE TAG / REVIEW",
            }
        )
    return switches


def resolve_switch_link(project, np_tag, device_tag):
    switch = next(
        (s for s in outline_switches(project) if s["np_tag"] == np_tag), None
    )
    if switch is None:
        raise ValueError("Choose an outline switch")
    tags = location_tags(device_tag)
    if len(tags) != 1:
        raise ValueError("Choose one device tag")
    tag = tags[0]
    indexes = bom_location_indexes(project, tag)
    rows = []
    tree = project["outline_organization"]["tree"]
    material_rows = [
        c
        for n in tree["nodes"]
        if n["kind"] == "device_part" and n.get("display_tag") == tag
        for c in n["candidates"]
    ]
    for index in indexes:
        item = project["items"][index]
        rows.append(
            {
                "index": index,
                "bom": deepcopy(item["bom"]),
                "pdfs": [
                    dict(pdf, candidate_index=i)
                    for i, pdf in visible_pdf_choices(
                        item["candidates"],
                        pinned=[
                            (item.get("confirmed_pdf") or {}).get("path"),
                            (item.get("auto_pdf") or {}).get("path"),
                        ],
                        shortlist=item.get("pdf_shortlist"),
                    )
                ],
            }
        )
    switch_rows = [r for r in rows if is_control_switch(r["bom"])]
    conflict = any(c.get("bom_status") == "DIFFERENCE" for c in material_rows)
    return {
        "outline": switch,
        "device_tag": tag,
        "rows": rows,
        "switch_indexes": [r["index"] for r in switch_rows],
        "location_status": "NO BOM LOCATION"
        if not indexes
        else "NO CONTROL SWITCH / REVIEW"
        if not switch_rows
        else "MULTIPLE SWITCH PARTS / REVIEW"
        if len(switch_rows) > 1
        else "EXACT LOCATION",
        "outline_status": switch["link_status"]
        if switch["device_tag"] == tag
        else "UNCONFIRMED / REVIEW",
        "model_conflict": conflict,
    }


def validate_switch_sources(project):
    tree = project["outline_organization"]["tree"]
    for source in (tree["outline"], project["bom"]):
        if file_digest(source["path"]) != source["sha256"]:
            raise ValueError(
                "Outline or BOM changed. Rebuild the inventory and outline links."
            )


def confirm_switch_link(project, np_tag, device_tag, note):
    """Record one reviewed mapping; conflicting use of the same tag is rejected."""
    if not note or not note.strip():
        raise ValueError("Enter the drawing evidence for this switch tag")
    validate_switch_sources(project)
    link = resolve_switch_link(project, np_tag, device_tag)
    if not link["switch_indexes"]:
        raise ValueError(
            "This device tag has no control switch in the BOM Location field"
        )
    organization = project["outline_organization"]
    for other in outline_switches(project):
        if (
            other["np_tag"] != np_tag
            and other["device_tag"] == link["device_tag"]
        ):
            raise ValueError(
                f"{link['device_tag']} is already linked to {other['np_tag']}; correct that link first"
            )
    organization.setdefault("switch_bindings", {})[np_tag] = {
        "device_tag": link["device_tag"],
        "outline_sha256": organization["tree"]["outline"]["sha256"],
        "review_note": note.strip(),
    }
    return resolve_switch_link(project, np_tag, device_tag)


def clear_switch_link(project, np_tag):
    """Clear one reviewed placement without affecting BOM/PDF selections or peers."""
    project.get("outline_organization", {}).get("switch_bindings", {}).pop(
        np_tag, None
    )
