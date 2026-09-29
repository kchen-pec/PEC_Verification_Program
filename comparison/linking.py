"""Merge sourced reference data and apply explicit detail-to-BOM bindings.

An unbound detail remains unresolved: its dimensions never establish identity.
"""

from copy import deepcopy

from comparison.matching import bom_key, identifier, panel_mark, part_index, scoped_bom_index
from comparison.measurements import feature_key

CATEGORY_ALIASES = {
    "cutout_width": "cutout_dimension",
    "cutout_height": "cutout_dimension",
    "horizontal_spacing": "hole_spacing",
    "vertical_spacing": "hole_spacing",
    "overall_width": "part_dimension",
    "overall_height": "part_dimension",
}


def valid_evidence(source):
    return (
        isinstance(source, dict)
        and bool(source.get("pdf"))
        and type(source.get("page")) is int
        and source["page"] > 0
    )


def apply_feature_map(component, mappings):
    """Require an unambiguous selector; never choose the closest numeric value."""
    if not isinstance(mappings, list):
        raise ValueError("feature_map must be a list")
    if not mappings:
        return
    edits, used = [], set()
    measurements = component.get("measurements", [])
    for mapping in mappings:
        selector = mapping["from"]
        target = mapping["to"]
        feature_key(target)
        found = [
            i
            for i, m in enumerate(measurements)
            if m.get("category") == selector.get("category")
            and m.get("feature") == selector.get("feature")
        ]
        if len(found) != 1 or found[0] in used:
            raise ValueError(
                "Feature selector is missing, ambiguous, or used twice"
            )
        used.add(found[0])
        edits.append((found[0], target))
    for index, target in edits:
        measurement = measurements[index]
        measurement["original_feature"] = {
            k: measurement.get(k) for k in ("category", "feature")
        }
        measurement.update(
            category=target["category"], feature=target["feature"]
        )
    keys = [(m.get("category"), m.get("feature")) for m in measurements]
    if len(keys) != len(set(keys)):
        raise ValueError(
            "Multiple measurements identify the same feature; disambiguate before binding"
        )


def link_measurements(data, catalog, binding_document):
    if any(
        doc.get("schema_version") != 1
        for doc in (data, catalog, binding_document)
    ):
        raise ValueError(
            "Input, catalog, and bindings must use schema_version 1"
        )
    result = deepcopy(data)
    result["input_description"] = result.get("description")
    result["description"] = (
        "Reviewed input enriched with sourced reference measurements and explicit layout/BOM bindings; unresolved coverage remains REVIEW."
    )
    result["link_issues"] = []
    # Keep page-1 materials rows separate from the fabrication list.
    existing_bom = scoped_bom_index(result["bom"])
    for row in binding_document.get("bom_entries", []):
        if not identifier(row.get("item_number")) or not valid_evidence(
            row.get("source")
        ):
            raise ValueError(
                "Additional BOM rows need an item number and source"
            )
        matches = existing_bom.get(bom_key(row), [])
        if matches:
            if len(matches) != 1 or matches[0] != row:
                raise ValueError(
                    "Additional BOM entry conflicts with an existing scoped item"
                )
        else:
            result["bom"].append(deepcopy(row))
            existing_bom[bom_key(row)] = [row]
    # A shared drawing detail can describe multiple physical devices.
    templates = {
        identifier(c.get("instance_id")): c for c in result["components"]
    }
    expanded, consumed = [], set()
    for placement in binding_document.get("layout_instances", []):
        template_id = placement["template_instance_id"]
        if template_id not in templates:
            raise ValueError(f"Unknown detail template: {template_id}")
        if not valid_evidence(placement.get("layout_source")):
            raise ValueError(
                "Layout instances require source PDF and page evidence"
            )
        instance = deepcopy(templates[template_id])
        instance.update(
            {
                k: deepcopy(v)
                for k, v in placement.items()
                if k != "template_instance_id"
            }
        )
        instance["template_instance_id"] = template_id
        instance["record_type"] = "instance"
        instance["item_number"] = None
        instance["mapping_verified"] = False
        if panel_mark(instance) != panel_mark(templates[template_id]):
            raise ValueError(
                "A layout instance cannot be copied to another panel"
            )
        expanded.append(instance)
        consumed.add(template_id)
    if consumed:
        result["detail_templates"] = [
            deepcopy(templates[key]) for key in sorted(consumed)
        ]
        result["components"] = [
            c for c in result["components"] if c["instance_id"] not in consumed
        ] + expanded
    ids = [identifier(c.get("instance_id")) for c in result["components"]]
    if not all(ids) or len(ids) != len(set(ids)):
        raise ValueError(
            "Layout expansion produced missing or duplicate instance IDs"
        )
    if binding_document.get("remaining_records_are_details"):
        for component in result["components"]:
            component.setdefault("record_type", "detail")
    result["link_issues"].extend(binding_document.get("review_issues", []))
    catalog_parts = catalog.get("parts", [])
    lookup = part_index(catalog_parts)
    if any(len(rows) != 1 for rows in lookup.values()):
        raise ValueError(
            "Reference catalog contains ambiguous part numbers or aliases"
        )
    used = set()
    for index, existing in enumerate(result["parts"]):
        matches = lookup.get(identifier(existing.get("part_number")), [])
        if len(matches) == 1:
            reference = matches[0]
            used.add(reference["part_number"])
            if not existing.get("measurements"):
                result["parts"][index] = deepcopy(reference)
            elif existing.get("measurements") != reference.get("measurements"):
                result["link_issues"].append(
                    f"Existing reference measurements retained for {existing['part_number']}; catalog differs"
                )
    result["parts"].extend(
        deepcopy(p) for p in catalog_parts if p["part_number"] not in used
    )
    bom = scoped_bom_index(result["bom"])
    references = part_index(result["parts"])
    binding_index = {}
    for binding in binding_document.get("bindings", []):
        key = identifier(binding.get("instance_id"))
        if not key or key in binding_index:
            raise ValueError("Bindings need unique nonempty instance_id values")
        binding_index[key] = binding
    known_ids = {identifier(c.get("instance_id")) for c in result["components"]}
    unknown_ids = binding_index.keys() - known_ids
    if unknown_ids:
        raise ValueError(
            f"Bindings refer to unknown components: {sorted(unknown_ids)}"
        )
    for index, component in enumerate(result["components"]):
        component["panel_mark"] = panel_mark(component) or None
        component["item_number"] = (
            identifier(component.get("item_number")) or None
        )
        component["link_issues"] = []
        for measurement in component.get("measurements", []):
            category = measurement.get("category")
            if category in CATEGORY_ALIASES:
                measurement["original_category"] = category
                measurement["category"] = CATEGORY_ALIASES[category]
        binding = binding_index.get(identifier(component.get("instance_id")))
        if binding is None:
            if not component["item_number"]:
                component["link_issues"].append(
                    "Detail needs an explicit device/BOM binding; no identity inferred from geometry"
                )
            continue
        candidate = deepcopy(component)
        try:
            target = binding["bom"]
            if panel_mark(target) != panel_mark(component):
                raise ValueError(
                    "Binding target must name the same panel as the component"
                )
            rows = bom.get(bom_key(target), [])
            if len(rows) != 1:
                raise ValueError(
                    "Binding target is not a unique scoped BOM entry"
                )
            matches = references.get(identifier(rows[0].get("part_number")), [])
            if len(matches) > 1:
                raise ValueError("Binding target has ambiguous reference parts")
            if not valid_evidence(binding.get("source")):
                raise ValueError(
                    "Binding requires a source PDF and 1-based page"
                )
            apply_feature_map(candidate, binding.get("feature_map", []))
            candidate.update(
                item_number=bom_key(target)[2],
                bom_scope=bom_key(target)[0],
                mapping_verified=binding.get("verified") is True,
                mapping_source=deepcopy(binding["source"]),
            )
            result["components"][index] = candidate
        except (ValueError, KeyError, TypeError) as exc:
            component["mapping_verified"] = False
            component["link_issues"].append(f"Binding not applied: {exc}")
    return result
