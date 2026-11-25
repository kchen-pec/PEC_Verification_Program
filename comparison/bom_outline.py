"""Outline equipment/device hierarchy over a complete, canonical BOM inventory."""

from copy import deepcopy

from comparison.bom_pdf_inventory import _cancelled, validate_inventory
from comparison.material_bom import compare_documents
from comparison.bom_comparison_summary import source_key
from comparison.part_discovery import (
    build_part_tree,
    confirm_equipment_parent,
    device_identity_key,
    read_nameplates,
    refine_outline_locations,
    DISCOVERY_VERSION,
    component_pdf_required,
)
from input.pdf_dimensions import file_digest, PdfExtractionCancelled
from comparison.switch_links import bom_location_indexes, is_control_switch, outline_switches


def _bom_key(row):
    return (
        str(row.get("item", "")).strip(),
        row.get("part_number", "").strip().upper(),
        row.get("page"),
    )


def validate_outline_organization(project):
    organization = project.get("outline_organization")
    if not organization:
        return
    try:
        tree = organization["tree"]
        if tree["bom_sha256"] != project["bom"]["sha256"]:
            raise ValueError("Outline organization belongs to a different BOM")
        if not isinstance(tree["nodes"], list) or not tree["outline"].get(
            "path"
        ):
            raise ValueError("Invalid outline organization")
        tags = set()
        for node in tree["nodes"]:
            if node["tag"] in tags or node["kind"] not in {
                "nameplate",
                "device_part",
            }:
                raise ValueError("Invalid outline node")
            tags.add(node["tag"])
            if not isinstance(node["nameplate"]["text"], str):
                raise ValueError("Invalid outline label")
            if node["kind"] == "device_part":
                device_identity_key(node)
        parents = {n['tag'] for n in tree['nodes'] if n['kind'] == 'nameplate'}
        for node in tree["nodes"]:
            if node.get("parent_tag") and node["parent_tag"] not in parents:
                raise ValueError("Unknown outline parent")
        from comparison.switch_links import location_tags

        bindings = organization.get("switch_bindings", {})
        if not isinstance(bindings, dict):
            raise ValueError("Invalid switch links")
        linked_tags = set()
        for tag, binding in bindings.items():
            device = binding["device_tag"]
            if (
                tag not in parents
                or not isinstance(device, str)
                or location_tags(device) != [device]
                or device in linked_tags
                or not binding["review_note"].strip()
                or not isinstance(binding["outline_sha256"], str)
            ):
                raise ValueError("Invalid reviewed switch link")
            linked_tags.add(device)
        bom_bindings = organization.get('bom_bindings', {})
        if not isinstance(bom_bindings, dict):
            raise ValueError('Invalid reviewed BOM matches')
        items = {item['id']: item for item in project['items']}
        for tag, matches in bom_bindings.items():
            if tag not in parents or not isinstance(matches, list):
                raise ValueError('Invalid reviewed BOM match parent')
            seen = set()
            for match in matches:
                item_id = match['item_id']
                if (item_id in seen or item_id not in items or match['bom'] != items[item_id]['bom']
                    or not match['review_note'].strip() or not isinstance(match['outline_sha256'], str)
                    or type(match['outline_page']) is not int or match['outline_page'] < 1):
                    raise ValueError('Invalid reviewed BOM match source')
                seen.add(item_id)
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Malformed outline organization") from error


def attach_outline_tree(project, tree):
    """Attach source evidence without changing any PDF selection or comparison."""
    result = deepcopy(project)
    result["outline_organization"] = {"tree": deepcopy(tree)}
    if result.get('tag_detail_map') and not any(node.get('tag_detail_source') for node in tree['nodes']):
        result.pop('tag_detail_map')
    prior = project.get("outline_organization") or {}
    if prior.get("tree", {}).get("outline", {}).get("sha256") == tree[
        "outline"
    ].get("sha256"):
        for key in ('switch_bindings', 'bom_bindings'):
            if key == 'bom_bindings' and prior['tree']['outline'].get('page') != tree['outline'].get('page'):
                continue
            if prior.get(key):
                result['outline_organization'][key] = deepcopy(prior[key])
    validate_outline_organization(result)
    return result


def outline_pdf_targets(project):
    """Prioritize NP components and printed callouts, not equipment internals."""
    organization = (project or {}).get("outline_organization")
    if not organization:
        return None
    validate_outline_organization(project)
    tree = organization["tree"]
    outline = tree["outline"]
    if file_digest(outline["path"]) != outline["sha256"]:
        raise ValueError(
            "Outline PDF changed; read the current outline before searching."
        )
    from comparison.pdf_choices import is_excluded_part

    targets = []
    nodes = sorted(
        tree["nodes"],
        key=lambda node: (
            node["kind"] != "nameplate",
            not bool(node.get("parent_tag")),
        ),
    )
    for node in nodes:
        if node["kind"] == "nameplate":
            if not component_pdf_required(node):
                continue
            tag = node["tag"]
            for binding in organization.get("bom_bindings", {}).get(tag, []):
                if binding["outline_sha256"] == outline["sha256"]:
                    item = next(
                        i
                        for i in project["items"]
                        if i["id"] == binding["item_id"]
                    )
                    targets.append((tag, {"bom": item["bom"]}))
        elif node.get("outline_callout") or node.get("part_link_confirmed"):
            tag = (
                node.get("parent_tag") or node.get("display_tag") or node["tag"]
            )
        else:
            continue
        targets.extend(
            (tag, candidate)
            for candidate in node.get("candidates", [])
            if not is_excluded_part(candidate.get("material"))
            and not is_excluded_part(candidate.get("bom"))
        )
    for switch in outline_switches(project):
        for tag in switch["possible_tags"]:
            for index in bom_location_indexes(project, tag):
                targets.append(
                    (switch["np_tag"], {"bom": project["items"][index]["bom"]})
                )
    targets.sort(key=lambda target: not target[0].startswith("NP"))
    return targets


def outline_groups(project):
    """Return outline-ordered groups; repeated placements refer to the same BOM row."""
    validate_outline_organization(project)
    tree = project["outline_organization"]["tree"]
    reviewed_switches = {
        binding["device_tag"]: (tag, binding)
        for tag, binding in project["outline_organization"]
        .get("switch_bindings", {})
        .items()
        if binding["outline_sha256"] == tree["outline"].get("sha256")
    }
    groups = []
    by_tag = {}
    devices = {}
    indexes = {}
    for index, item in enumerate(project["items"]):
        indexes.setdefault(_bom_key(item["bom"]), []).append(index)
    for node in tree["nodes"]:
        if node["kind"] == "nameplate":
            legend_order = node['nameplate'].get('source', {}).get('legend_order')
            legend_order = legend_order if type(legend_order) is int and legend_order >= 0 else None
            group = {
                "tag": node["tag"],
                "label": node['nameplate']['text'] if legend_order is not None else node.get('project_description', node["nameplate"]["text"]),
                "legend_order": legend_order,
                "detail": node.get('detail'),
                "tag_detail_source": node.get('tag_detail_source'),
                "component_pdf_required": component_pdf_required(node),
                "node_tag": node["tag"],
                "devices": [],
            }
            groups.append(group)
            by_tag[node["tag"]] = group
    unassigned = {
        "tag": None,
        "label": "Parts without an outline link / Review",
        "node_tag": None,
        "devices": [],
    }
    represented = set()
    for node in tree["nodes"]:
        if node["kind"] != "device_part":
            continue
        switch_binding = reviewed_switches.get(node.get("display_tag"))
        parent_tag = (
            switch_binding[0] if switch_binding else node.get("parent_tag")
        )
        explicit = by_tag.get(node['display_tag'])
        if explicit and (explicit.get('tag_detail_source') or explicit['legend_order'] is not None):
            parent_tag = node['display_tag']
        parent = by_tag.get(parent_tag, unassigned)
        key = (parent["tag"], device_identity_key(node))
        if key not in devices:
            devices[key] = {
                "label": node["display_tag"],
                "node_tag": node["tag"],
                "parts": [],
                "switch": any(
                    is_control_switch(c["material"]) for c in node["candidates"]
                ),
                "association": {
                    "status": "CONFIRMED",
                    "reason": switch_binding[1]["review_note"],
                }
                if switch_binding
                else node.get("equipment_association", {}),
            }
            parent["devices"].append(devices[key])
        device = devices[key]
        device["switch"] |= any(
            is_control_switch(c["material"]) for c in node["candidates"]
        )
        for candidate in node["candidates"]:
            matched = (
                bom_location_indexes(project, node["display_tag"])
                if is_control_switch(candidate["material"])
                else indexes.get(_bom_key(candidate.get("bom") or {}), [])
            )
            if matched:
                for index in matched:
                    reference = {
                        "index": index,
                        "node_tag": node["tag"],
                        "result_index": candidate["result_index"],
                    }
                    if reference not in device["parts"]:
                        device["parts"].append(reference)
                    represented.add(index)
            else:
                reference = {
                    "index": None,
                    "node_tag": node["tag"],
                    "material": candidate["material"],
                    "result_index": candidate["result_index"],
                }
                if reference not in device["parts"]:
                    device["parts"].append(reference)
    # Show possible switch parts immediately. A missing placement confirmation
    # must not hide the exact Location -> BOM -> PDF evidence from the main tree.
    claims = {tag: parent for tag, (parent, _) in reviewed_switches.items()}
    claims.update(
        {
            n["display_tag"]: n["parent_tag"]
            for n in tree["nodes"]
            if n["kind"] == "device_part"
            and n.get("parent_tag") in by_tag
            and n.get("equipment_association", {}).get("status") == "CONFIRMED"
        }
    )
    switches = outline_switches(project)
    claims.update(
        {s["device_tag"]: s["np_tag"] for s in switches if s["device_tag"]}
    )
    for switch in switches:
        parent = by_tag[switch["np_tag"]]
        tags = (
            [switch["device_tag"]]
            if switch["device_tag"]
            else [
                tag
                for tag in switch["possible_tags"]
                if tag not in claims or claims[tag] == switch["np_tag"]
            ]
        )
        if not tags:
            continue
        tags = [tag for tag in tags if not (by_tag.get(tag) or {}).get('tag_detail_source')]
        if not tags:
            continue
        existing = {
            p["index"]
            for d in parent["devices"]
            for p in d["parts"]
            if p["index"] is not None
        }
        matched = sorted(
            {i for tag in tags for i in bom_location_indexes(project, tag)}
            - existing
        )
        parts = [{"index": i, "node_tag": switch["np_tag"]} for i in matched]
        if not matched and not existing:
            node = next(
                n for n in tree["nodes"] if n["tag"] == switch["np_tag"]
            )
            parts = [
                {
                    "index": None,
                    "node_tag": node["tag"],
                    "material": c["material"],
                    "result_index": c["result_index"],
                }
                for c in node["candidates"]
                if is_control_switch(c["material"])
            ]
        if not parts:
            continue
        parent["devices"].append(
            {
                "label": " / ".join(tags),
                "node_tag": switch["np_tag"],
                "parts": parts,
                "switch": True,
                "possible_tags": tags,
                "association": {
                    "status": "CONFIRMED"
                    if switch["link_status"] == "REVIEWED"
                    else "REVIEW",
                    "reason": "Exact BOM Location matches for possible device tags; the individual outline tag needs review.",
                    "suggested": switch["link_status"] != "REVIEWED",
                },
            }
        )
        represented.update(matched)
    for tag, matches in project['outline_organization'].get('bom_bindings', {}).items():
        for match in matches:
            if match['outline_sha256'] != tree['outline'].get('sha256') or match['outline_page'] != tree['outline'].get('page'):
                continue
            index = next(i for i, item in enumerate(project['items']) if item['id'] == match['item_id'])
            parent = by_tag[tag]
            if not any(p['index'] == index for d in parent['devices'] for p in d['parts']):
                label = tag if parent.get('tag_detail_source') else project['items'][index]['bom']['location'] or 'Reviewed BOM match'
                device = next((d for d in parent['devices'] if d.get('bom_match') and d['label'] == label), None)
                if device is None:
                    device = {'label': label, 'node_tag': None, 'parts': [], 'bom_match': True,
                              'association': {'status': 'CONFIRMED', 'reason': match['review_note']}}
                    parent['devices'].append(device)
                device['parts'].append({'index': index, 'node_tag': tag, 'review_note': match['review_note']})
            for device in unassigned['devices']:
                device['parts'] = [p for p in device['parts'] if p['index'] != index]
            represented.add(index)
    unassigned['devices'] = [d for d in unassigned['devices'] if d['parts']]
    from comparison.drawing_part_links import drawing_match_indexes

    for node in tree['nodes']:
        if node['kind'] != 'nameplate' or not component_pdf_required(node):
            continue
        parent = by_tag[node['tag']]
        reviewed = project['outline_organization'].get('bom_bindings', {}).get(node['tag'], [])
        existing = {p['index'] for d in parent['devices'] for p in d['parts']}
        for index, match in drawing_match_indexes(project, node):
            if index in existing or (reviewed and project['items'][index]['id'] not in {m['item_id'] for m in reviewed}):
                continue
            label = project['items'][index]['bom']['location'] or 'Drawing reference'
            device = next((device for device in parent['devices'] if device['node_tag'] == node['tag']), None)
            if device is None:
                device = {'label': label, 'node_tag': node['tag'], 'parts': [],
                          'association': {'status': 'REVIEW', 'reason': 'Drawing keyword -> device/model -> BOM row. Verify physical placement and measurements separately.'}}
                parent['devices'].append(device)
            elif label not in device['label'].split(' / '):
                device['label'] += ' / ' + label
            device['parts'].append({'index': index, 'node_tag': node['tag']})
            represented.add(index)
            existing.add(index)
            for device in unassigned['devices']:
                device['parts'] = [p for p in device['parts'] if p['index'] != index]
    unassigned['devices'] = [d for d in unassigned['devices'] if d['parts']]
    remaining_devices = {}
    for index, item in enumerate(project["items"]):
        if index in represented:
            continue
        binding = item.get("outline_binding") or {}
        parent = (
            by_tag.get(binding.get("parent_tag"))
            if binding.get("outline_sha256") == tree["outline"].get("sha256")
            else None
        )
        parent = parent or unassigned
        label = item["bom"]["location"] or "Other parts"
        key = (parent["tag"], label)
        if key not in remaining_devices:
            device = {
                "label": label,
                "node_tag": None,
                "parts": [],
                "association": {
                    "status": "CONFIRMED"
                    if parent is not unassigned
                    else "UNASSIGNED",
                    "reason": binding.get(
                        "review_note",
                        "No unique outline/material-list evidence",
                    ),
                },
            }
            remaining_devices[key] = device
            parent["devices"].append(device)
        remaining_devices[key]["parts"].append(
            {"index": index, "node_tag": None}
        )
        represented.add(index)
    for group in groups:
        if not group['component_pdf_required']:
            unassigned['devices'].extend(group['devices'])
            group['devices'] = []
    groups.sort(key=lambda group: (group['legend_order'] is None, group['legend_order'] or 0))
    groups.append(unassigned)
    return groups


def bind_bom_item(project, parent_tag, index, note):
    """Record one reviewed BOM relationship without approving placement or PDFs."""
    validate_outline_organization(project)
    organization = project.get('outline_organization')
    if not organization or parent_tag not in {
        n['tag'] for n in organization['tree']['nodes'] if n['kind'] == 'nameplate'
    }:
        raise ValueError('Choose an NP equipment row first.')
    if type(index) is not int or not 0 <= index < len(project['items']) or not note.strip():
        raise ValueError('Select a BOM item and enter the evidence for this match.')
    item = project['items'][index]
    matches = organization.setdefault('bom_bindings', {}).setdefault(parent_tag, [])
    match = {'item_id': item['id'], 'bom': deepcopy(item['bom']),
             'outline_sha256': organization['tree']['outline']['sha256'],
             'outline_page': organization['tree']['outline']['page'], 'review_note': note.strip()}
    previous = next((i for i, value in enumerate(matches) if value['item_id'] == item['id']), None)
    if previous is None:
        matches.append(match)
    else:
        matches[previous] = match


def set_outline_group(project, index, parent_tag, note, *, node_tag=None):
    """Move one device assembly or an otherwise unlinked BOM row, retaining peers."""
    if not note.strip():
        raise ValueError("Enter the drawing evidence for this outline group")
    tree = project["outline_organization"]["tree"]
    parents = {n["tag"] for n in tree["nodes"] if n["kind"] == "nameplate"}
    if parent_tag not in parents:
        raise ValueError("Choose an outline label")
    node = next((n for n in tree["nodes"] if n["tag"] == node_tag), None)
    if node and node["kind"] == "device_part":
        confirm_equipment_parent(tree, node, parent_tag, note)
        # A newer manual equipment correction supersedes only this switch's mapping.
        bindings = project["outline_organization"].get("switch_bindings", {})
        for tag in list(bindings):
            if bindings[tag]["device_tag"] == node.get("display_tag"):
                del bindings[tag]
    elif index is not None:
        matches = project['outline_organization'].get('bom_bindings', {}).get(node_tag, [])
        item_id = project['items'][index]['id']
        if any(match['item_id'] == item_id for match in matches):
            bind_bom_item(project, parent_tag, index, note)
            if parent_tag != node_tag:
                matches[:] = [match for match in matches if match['item_id'] != item_id]
        else:
            project["items"][index]["outline_binding"] = {
                "parent_tag": parent_tag,
                "outline_sha256": tree["outline"]["sha256"],
                "review_note": note.strip(),
            }
    else:
        raise ValueError("Select a device or BOM part")


def organize_from_outline(
    project,
    outline_path,
    outline_page,
    *,
    material_path=None,
    material_pages="1",
    material_report=None,
    existing_tree=None,
    progress=None,
    cancel=None,
    on_result=None,
):
    """Reuse reviewed tree links or read outline/material evidence on a worker."""
    _cancelled(cancel)
    validate_inventory(project)
    outline_hash = file_digest(outline_path)
    if file_digest(project["bom"]["path"]) != project["bom"]["sha256"]:
        raise ValueError("Actual BOM changed; find its PDFs again")
    tree = None
    if (
        existing_tree
        and existing_tree.get("discovery_version") == DISCOVERY_VERSION
        and existing_tree.get("bom_sha256") == project["bom"]["sha256"]
        and existing_tree.get("outline", {}).get("sha256") == outline_hash
        and source_key(existing_tree["outline"].get("path"))
        == source_key(outline_path)
        and existing_tree["outline"].get("page") == int(outline_page)
        and (
            not material_report
            or existing_tree.get("material_sha256")
            == material_report.get("material_list", {}).get("sha256")
        )
    ):
        material = existing_tree.get("material_list", {})
        if (
            material.get("path")
            and (
                not material_path
                or source_key(material_path) == source_key(material["path"])
            )
            and file_digest(material["path"]) == material.get("sha256")
        ):
            tree = deepcopy(existing_tree)
    if tree is None:
        report = material_report
        source = str(material_path or outline_path)
        if not (
            report
            and report.get("actual_bom", {}).get("sha256")
            == project["bom"]["sha256"]
            and source_key(report.get("material_list", {}).get("path"))
            == source_key(source)
            and file_digest(source) == report["material_list"].get("sha256")
        ):
            report = compare_documents(
                source,
                project["bom"]["path"],
                material_pages=material_pages,
                progress=progress,
                cancel_event=cancel,
            )
        if report is None:
            raise PdfExtractionCancelled("Outline organization canceled")
        outline = read_nameplates(
            outline_path,
            page_number=int(outline_page),
            progress=progress,
            cancel_event=cancel,
        )
        if outline is not None:
            outline = refine_outline_locations(
                outline, report, progress=progress, cancel_event=cancel
            )
        if outline is None:
            raise PdfExtractionCancelled("Outline organization canceled")
        tree = build_part_tree(outline, report)
        local_tree = project.get("outline_organization", {}).get("tree")
        if existing_tree and (
            existing_tree == local_tree
            or existing_tree.get("bom_path") == project["bom"]["path"]
        ):
            _restore_reviewed_links(tree, existing_tree)
    _cancelled(cancel)
    if not any(n["kind"] == "nameplate" for n in tree["nodes"]):
        raise ValueError(
            "No outline labels were found; check the outline label page"
        )
    for source, expected in (
        (outline_path, outline_hash),
        (project["bom"]["path"], project["bom"]["sha256"]),
        (tree["material_list"]["path"], tree["material_sha256"]),
    ):
        if file_digest(source) != expected:
            raise ValueError(
                "Drawing changed while organizing; rebuild the outline groups"
            )
    from comparison.drawing_part_links import trace_project_parts

    result = attach_outline_tree(project, tree)
    if on_result:
        on_result({'project': deepcopy(result)})
    return trace_project_parts(
        result, progress=progress, cancel=cancel,
        on_result=(lambda tag, search: on_result({'tag': tag, 'search': search})) if on_result else None,
    )


def _restore_reviewed_links(tree, previous):
    """Keep explicit reviews when the same drawing evidence is parsed again."""
    if any(
        tree.get(k) != previous.get(k)
        for k in ("bom_sha256", "material_sha256")
    ) or any(
        tree["outline"].get(k) != previous.get("outline", {}).get(k)
        for k in ("sha256", "page")
    ):
        return
    parents = {n["tag"] for n in tree["nodes"] if n["kind"] == "nameplate"}
    # Project annotations can add labels beyond the printed legend.
    for old in previous['nodes']:
        if old['kind'] == 'nameplate' and old.get('tag_detail_source') and old['tag'] not in parents:
            tree['nodes'].append(deepcopy(old))
            parents.add(old['tag'])
    for old in previous["nodes"]:
        for node in tree["nodes"]:
            if node["kind"] != old["kind"]:
                continue
            if node["kind"] == "nameplate":
                same_node = node["tag"] == old["tag"]
            else:
                same_node = (
                    device_identity_key(node) == device_identity_key(old)
                    and node["candidates"][0]["material"]
                    == old["candidates"][0]["material"]
                )
            if not same_node:
                continue
            if node['kind'] == 'nameplate' and old.get('tag_detail_source'):
                for key in ('project_description', 'tag_detail_source', 'detail'):
                    if key in old:
                        node[key] = deepcopy(old[key])
            association = old.get("equipment_association") or {}
            if (
                node["kind"] == "device_part"
                and association.get("verified")
                and old.get("parent_tag") in parents
            ):
                confirm_equipment_parent(
                    tree, node, old["parent_tag"], association["reason"]
                )
            selected = next(
                (
                    c
                    for c in old.get("candidates", [])
                    if c["result_index"] == old.get("selected_result_index")
                ),
                None,
            )
            match = next(
                (
                    c
                    for c in node["candidates"]
                    if selected
                    and c["material"] == selected["material"]
                    and c.get("bom") == selected.get("bom")
                ),
                None,
            )
            if match and (
                old.get("part_link_confirmed") or old.get("layout_verified")
            ):
                for key in (
                    "detail",
                    "layout_source",
                    "layout_verified",
                    "part_link_confirmed",
                    "link_review_note",
                    "confirmed_pdf",
                    "status",
                ):
                    node[key] = deepcopy(old.get(key))
                node["selected_result_index"] = match["result_index"]
