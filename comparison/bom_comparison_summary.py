"""Read-only group summaries built from individual PDF checks."""

import ntpath

from comparison.bom_measurement_checks import comparison_sources, next_action
from comparison.pdf_choices import is_excluded_part, simple_status, pdf_priority


def source_key(path):
    return ntpath.normcase(ntpath.normpath(str(path))) if path else ""


def comparison_summary(project, indexes=None, *, show_more=False):
    """Count unique BOM parts and retain each PDF's own result, including errors.

    A check means the PDF was attempted. Scans without usable dimensions and
    errors remain distinct from a measurement PASS. Shared device references
    never multiply the canonical part or its source checks.
    """
    items = (project or {}).get("items", [])
    indexes = range(len(items)) if indexes is None else sorted(set(indexes))
    rows = []
    included, checked_parts = 0, 0
    for index in indexes:
        item = items[index]
        if not item.get("required", True) or is_excluded_part(item["bom"]):
            continue
        included += 1
        bom = item["bom"]
        from comparison.pdf_shortlist import current_shortlist

        profile = current_shortlist(
            item["candidates"], item.get("pdf_shortlist")
        )
        active = (
            {source_key(p) for p in profile["paths"]}
            if profile is not None and not show_more
            else None
        )
        if active is not None:
            active.update(
                source_key(item[k]["path"])
                for k in ("confirmed_pdf", "auto_pdf")
                if item.get(k)
            )
        checks = {}
        for check in item.get("candidate_comparisons", []):
            path = (check.get("source_pdf") or {}).get("path") or check.get(
                "path"
            )
            if path and (active is None or source_key(path) in active):
                checks[source_key(path)] = (path, check)
        # Older saved inventories can hold a single result without the list.
        legacy = item.get("measurement_comparison") or {}
        legacy_path = (legacy.get("source_pdf") or {}).get(
            "path"
        ) or legacy.get("path")
        if (
            not checks
            and legacy_path
            and ("comparison" in legacy or "error" in legacy)
            and (active is None or source_key(legacy_path) in active)
        ):
            checks[source_key(legacy_path)] = (legacy_path, legacy)
        checked_parts += bool(checks)
        item_action, item_reason = next_action(item)

        def row(path, result, *, checked):
            action, reason = next_action(item, result if path else None)
            if item_action == "Choose drawing":
                reason = item_reason + " " + reason
            return {
                "key": f"{index}:{source_key(path)}",
                "item_index": index,
                "part": f"Item {bom['item']}: {bom['description']}",
                "part_number": bom["part_number"],
                "location": bom.get("location", ""),
                "path": path,
                "pdf": ntpath.basename(path) if path else "—",
                "checked": checked,
                "status": result.get("status", "WAITING"),
                "result": simple_status(result.get("status", "WAITING")),
                "action": action,
                "reason": reason,
                "drawing_status": item_action,
                "detail": ", ".join(result.get("matched_details") or []),
                "note": result.get("error") or result.get("note", ""),
            }

        for path, check in checks.values():
            rows.append(row(path, check, checked=True))
        sources, status = comparison_sources(item)
        pending = {
            source_key(s["path"]): s
            for s in sources
            if source_key(s["path"]) not in checks
        }
        if profile is not None:
            for path in profile["paths"]:
                if source_key(path) not in checks:
                    pending.setdefault(
                        source_key(path), {"path": path, "review_only": True}
                    )
        for source in pending.values():
            rows.append(
                row(
                    source["path"],
                    {
                        "status": "CHECK MODEL"
                        if source.get("review_only")
                        else "NOT CHECKED"
                    },
                    checked=False,
                )
            )
        if not checks and not pending:
            rows.append(row("", {"status": status}, checked=False))
    candidates = {
        (index, source_key(candidate["path"])): candidate
        for index in indexes
        for candidate in items[index]["candidates"]
    }
    rows.sort(
        key=lambda row: (
            row["item_index"],
            pdf_priority(
                candidates.get(
                    (row["item_index"], source_key(row["path"])),
                    {"path": row["path"]},
                ),
                pinned=tuple(
                    items[row["item_index"]][key]["path"]
                    for key in ("confirmed_pdf", "auto_pdf")
                    if items[row["item_index"]].get(key)
                ),
            ),
        )
    )
    checked = [r for r in rows if r["checked"]]
    return {
        "total_parts": included,
        "checked_parts": checked_parts,
        "checked_pdfs": len(checked),
        "passed_pdfs": sum(r["status"] == "PASS" for r in checked),
        "scan_pdfs": sum(r["status"] == "NEEDS OCR" for r in checked),
        "error_pdfs": sum(r["status"] == "ERROR / REVIEW" for r in checked),
        "rows": rows,
    }


def checked_count(summary):
    return f"{summary['checked_parts']}/{summary['total_parts']} parts checked"
