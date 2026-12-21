"""Join reviewed BOM/instance mappings and produce a comparison report.

Extraction candidates are deliberately not treated as approved measurements.
Part numbers join the BOM to references; feature names join dimensions.
"""

from collections import defaultdict

from comparison.detail_part import part_fits_panel
from comparison.measurements import feature_key, length_mm
from comparison.matching import (
    bom_key,
    format_bom_key,
    identifier,
    panel_mark,
    part_index,
    scoped_bom_index,
)


def _in_mm(item, mm):
    """Item restated in mm; a unitless tolerance keeps the item's own unit."""
    tolerance = item.get("tolerance")
    if isinstance(tolerance, dict) and not tolerance.get("unit"):
        tolerance = dict(tolerance, unit=item.get("unit"))
    try:
        value = float(mm)
    except OverflowError:
        raise ValueError("Measurement is too large to compare") from None
    return dict(item, value=value, unit="mm", tolerance=tolerance)


def index_by(records, field):
    result = defaultdict(list)
    for record in records:
        key = identifier(record.get(field))
        if key:
            result[key].append(record)
    return result


def status_of(statuses):
    statuses = list(statuses)
    if "FAIL" in statuses:
        return "FAIL"
    return (
        "PASS" if statuses and all(s == "PASS" for s in statuses) else "REVIEW"
    )


def measurements_by_feature(records, issues):
    result = defaultdict(list)
    for record in records:
        try:
            result[feature_key(record)].append(record)
        except ValueError as exc:
            issues.append(str(exc))
    return result


def compare_component(component, reference):
    issues = []
    if reference.get("identity_verified") is False:
        return {
            "status": "REVIEW",
            "issues": ["Reference PDF identity is not verified"],
            "checks": [],
        }
    if reference.get("coverage_confirmed") is not True:
        issues.append("Reference feature coverage has not been confirmed")
    expected = measurements_by_feature(
        reference.get("measurements", []), issues
    )
    observed = measurements_by_feature(
        component.get("measurements", []), issues
    )
    checks = []
    for key in sorted(expected.keys() | observed.keys()):
        check = {"category": key[0], "feature": key[1], "status": "REVIEW"}
        left, right = expected.get(key, []), observed.get(key, [])
        check.update(expected=left, observed=right)
        if len(left) != 1 or len(right) != 1:
            check["reason"] = "Missing or ambiguous reference/panel feature"
        else:
            try:
                reference_value, panel_value = length_mm(left[0]), length_mm(
                    right[0]
                )
                check.update(
                    expected_mm=str(reference_value),
                    observed_mm=str(panel_value),
                    difference_mm=str(panel_value - reference_value),
                    # Same fit rule as the desktop app: printed tolerance or default band.
                    status="PASS"
                    if part_fits_panel(
                        _in_mm(left[0], reference_value),
                        _in_mm(right[0], panel_value),
                    )
                    else "FAIL",
                )
                if (left[0].get("tolerance") or {}).get("unresolved"):
                    # The lost symbol may be a minus sign: the fit is unknown.
                    check.update(
                        status="REVIEW",
                        reason="Part tolerance could not be read",
                    )
                if "quantity" in left[0] or "quantity" in right[0]:
                    expected_count, observed_count = left[0].get(
                        "quantity", 1
                    ), right[0].get("quantity", 1)
                    if (
                        type(expected_count) is not int
                        or expected_count < 1
                        or type(observed_count) is not int
                        or observed_count < 1
                    ):
                        raise ValueError(
                            "Feature quantities must be positive integers"
                        )
                    check.update(
                        expected_quantity=expected_count,
                        observed_quantity=observed_count,
                    )
                    if expected_count != observed_count:
                        check.update(
                            status="FAIL", reason="Feature quantity differs"
                        )
            except ValueError as exc:
                check["status"] = "REVIEW"
                check["reason"] = str(exc)
        checks.append(check)
    if not checks:
        issues.append("No corresponding measurements are available")
    status = status_of(
        [c["status"] for c in checks] + (["REVIEW"] if issues else [])
    )
    return {"status": status, "issues": issues, "checks": checks}


def build_report(data):
    if data.get("schema_version") != 1:
        raise ValueError("Comparison input must have schema_version 1")
    for field in ("bom", "parts", "components"):
        if not isinstance(data.get(field), list) or not all(
            isinstance(r, dict) for r in data[field]
        ):
            raise ValueError(f"{field} must be a list of records")
        for record in data[field]:
            measurements = record.get("measurements", [])
            if not isinstance(measurements, list) or not all(
                isinstance(m, dict) for m in measurements
            ):
                raise ValueError("measurements must be a list of records")
    bom = scoped_bom_index(data["bom"])
    parts = part_index(data["parts"])
    instances = index_by(data["components"], "instance_id")
    results, issues = [], list(data.get("link_issues", []))
    if data.get("bom_coverage_confirmed") is not True:
        issues.append(
            "BOM coverage and mechanical scope have not been confirmed"
        )
    if not data["bom"]:
        issues.append("No BOM entries supplied")
    if any(not identifier(row.get("item_number")) for row in data["bom"]):
        issues.append("BOM entry is missing its item number")
    for component in data["components"]:
        instance_id = identifier(component.get("instance_id"))
        item_number = identifier(component.get("item_number"))
        result = {
            "instance_id": instance_id,
            "item_number": item_number or None,
            "panel_mark": panel_mark(component) or None,
            "bom_scope": bom_key(component)[0],
            "status": "REVIEW",
            "issues": [],
            "checks": [],
        }
        for field in (
            "device_tag",
            "layout_source",
            "mapping_source",
            "template_instance_id",
            "record_type",
        ):
            if field in component:
                result[field] = component[field]
        rows = bom.get(bom_key(component), [])
        if component.get("reference_candidates"):
            result["reference_candidates"] = component["reference_candidates"]
        result["issues"].extend(component.get("link_issues", []))
        if not instance_id or len(instances[instance_id]) != 1:
            result["issues"].append(
                "Missing or duplicate component instance ID"
            )
        if len(rows) != 1:
            result["issues"].append(
                "Missing or ambiguous BOM item within this panel and BOM scope"
            )
        elif rows[0].get("in_scope") is not True:
            result["issues"].append(
                "Component is not mapped to a mechanical-scope BOM entry"
            )
        elif (
            component.get("mapping_verified") is not True
            or rows[0].get("verified") is not True
        ):
            result["issues"].append(
                "BOM or component-to-item mapping is not verified"
            )
        else:
            part_number = identifier(rows[0].get("part_number"))
            result["part_number"] = part_number
            result["bom_entry"] = rows[0]
            references = parts.get(part_number, [])
            if not references:
                result["issues"].append(
                    f"Reference PDF measurements are missing for {part_number}"
                )
            elif len(references) != 1:
                result["issues"].append(
                    f"Multiple reference records match {part_number}"
                )
            elif not result["issues"]:
                result.update(compare_component(component, references[0]))
        results.append(result)
    for key, rows in bom.items():
        item_number = format_bom_key(key)
        if len(rows) != 1:
            issues.append(f"Duplicate BOM item: {item_number}")
        for row in rows:
            if row.get("in_scope") is False:
                if not row.get("exclusion_reason"):
                    issues.append(
                        f"Excluded BOM item {item_number} needs a reason"
                    )
                continue
            if row.get("in_scope") is not True:
                issues.append(
                    f"BOM item {item_number} has unresolved mechanical scope"
                )
            quantity = row.get("quantity")
            count = sum(
                bom_key(c) == key
                and c.get("record_type", "instance") == "instance"
                for c in data["components"]
            )
            if type(quantity) is not int or quantity < 1:
                issues.append(
                    f"BOM item {item_number} needs a positive integer quantity"
                )
            elif count != quantity:
                issues.append(
                    f"BOM item {item_number}: expected {quantity} instances, found {count}"
                )
    counts = {
        s: sum(r["status"] == s for r in results)
        for s in ("PASS", "FAIL", "REVIEW")
    }
    return {
        "schema_version": 1,
        "comparison": "exact",
        "normalized_unit": "mm",
        "number_format": "exact integer or rational string (numerator/denominator)",
        "wiring_diagrams_in_scope": False,
        "status": status_of(
            [r["status"] for r in results] + (["REVIEW"] if issues else [])
        ),
        "summary": counts,
        "issues": issues,
        "components": results,
        "reference_parts_needed": sorted(
            {
                r["part_number"]
                for r in results
                if r.get("part_number") and not parts.get(r["part_number"])
            }
        ),
    }
