"""Resolve PDF evidence without inventing physical placement links."""

from comparison.part_discovery import device_identity_key
import math


def measurement_evidence(result):
    """Only source-backed measurement locations can become PDF highlights."""
    metadata = result.get('source_pdf') or {}
    entries = []
    for value in result.get('measurements', []):
        source = value.get('source') or {}
        bbox = source.get('bbox')
        if isinstance(bbox, dict):
            bbox = [bbox.get(key) for key in ('x0', 'y0', 'x1', 'y1')]
        if (not metadata.get('path') or not metadata.get('sha256')
            or source.get('sha256', metadata['sha256']) != metadata['sha256']
            or (metadata.get('pages') and source.get('page') not in metadata['pages'])
            or type(source.get('page')) is not int or source['page'] < 1
            or not isinstance(bbox, (list, tuple)) or len(bbox) != 4
            or any(type(v) not in (float, int) or not math.isfinite(v) for v in bbox)
            or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]):
            continue
        entries.append({'path': metadata['path'], 'sha256': metadata['sha256'],
                        'page': source['page'], 'bbox': list(bbox),
                        'coordinate_space': source.get('coordinate_space', 'unrotated'),
                        'label': f"{value.get('category', 'Dimension')}: {value.get('value', value.get('thread', '?'))} {value.get('unit') or '(unit unknown)'} | source evidence; review required"})
    return entries


def _entry(metadata, source, label, coordinate_space="display"):
    bbox = source.get("bbox", {})
    if not metadata.get("path") or not all(
        k in bbox for k in ("x0", "y0", "x1", "y1")
    ):
        return None
    return {
        "path": metadata["path"],
        "sha256": metadata.get("sha256"),
        "page": source.get("page"),
        "bbox": [bbox[k] for k in ("x0", "y0", "x1", "y1")],
        "label": label,
        "coordinate_space": source.get("coordinate_space", coordinate_space),
    }


def resolve_drawing_evidence(
    tree, node, candidate=None, *, assembly=False, report=None
):
    """Return selectable sources for each drawing pane, including missing evidence."""
    result = {
        "Outline": {
            "entries": [],
            "message": "Exact outline location not found; placement needs review.",
        },
        "Material list": {
            "entries": [],
            "message": "No material-row drawing evidence available.",
        },
    }
    tag = node.get("display_tag", node["tag"])
    outline = tree.get("outline", {})
    if node.get("kind") == "device_part":
        source = (node.get("outline_callout") or {}).get("source")
        label = f"{tag}: printed outline location (placement review)"
    else:
        location = next(
            (
                x
                for x in outline.get("nameplate_locations", [])
                if x["tag"] == node["tag"]
            ),
            None,
        )
        source = (
            location["source"] if location else node["nameplate"].get("source")
        )
        label = (
            f"{tag}: printed outline location"
            if location
            else f"{tag}: legend only; placement unresolved"
        )
    if source:
        entry = _entry(outline, source, label)
        if entry:
            result["Outline"]["entries"].append(entry)

    from comparison.drawing_part_links import current_drawing_search

    search = current_drawing_search(tree, node) or {}
    for match in search.get('matches', []):
        if candidate and match.get('bom') != candidate.get('bom'):
            continue
        for entry in match.get('evidence', []):
            if entry not in result['Outline']['entries']:
                result['Outline']['entries'].append(entry)

    material = tree.get("material_list", {})
    if (
        not material.get("path")
        and report
        and report.get("material_list", {}).get("sha256")
        == tree.get("material_sha256")
    ):
        material = report["material_list"]
    nodes = [node]
    if assembly and node.get("kind") == "device_part":
        nodes = [
            n
            for n in tree["nodes"]
            if n.get("kind") == "device_part"
            and device_identity_key(n) == device_identity_key(node)
        ]
    rows = (
        [candidate]
        if candidate
        else [c for n in nodes for c in n.get("candidates", [])]
    )
    seen = set()
    for row in rows:
        key = row["result_index"]
        if key in seen:
            continue
        seen.add(key)
        data = row["material"]
        source = data.get("source", {})
        source = dict(
            source, bbox=source.get("row_bbox", source.get("bbox", {}))
        )
        entry = _entry(
            material,
            source,
            f"{data['device']}: {data['description']}",
        )
        if entry:
            result["Material list"]["entries"].append(entry)

    return result
