"""Connect drawing evidence to the canonical BOM inventory without guessing."""

from copy import deepcopy

from comparison.bom_comparison_summary import comparison_summary, source_key
from comparison.pdf_choices import is_excluded_part


def same_source(left, right):
    return bool(
        left
        and right
        and source_key(left.get("path")) == source_key(right.get("path"))
        and left.get("sha256")
        and left.get("sha256") == right.get("sha256")
    )


def item_index(project, bom):
    """Join a complete row, preserving repeated parts at different locations."""
    matches = [
        i
        for i, item in enumerate((project or {}).get("items", []))
        if item["bom"] == bom
    ]
    return matches[0] if len(matches) == 1 else None


def report_matches(project, report):
    return bool(
        project
        and report
        and same_source(project["bom"], report.get("actual_bom"))
        and [i["bom"] for i in project["items"]]
        == report.get("actual_bom", {}).get("rows")
    )


def tree_matches(project, tree, report=None):
    if not project or not tree:
        return False
    if not same_source(
        project["bom"],
        {"path": tree.get("bom_path"), "sha256": tree.get("bom_sha256")},
    ):
        return False
    return report is None or (
        report_matches(project, report)
        and same_source(tree.get("material_list"), report.get("material_list"))
        and tree["material_list"].get("pages")
        == report["material_list"].get("pages")
        and all(
            type(candidate.get("result_index")) is int
            and 0 <= candidate["result_index"] < len(report["results"])
            and candidate["material"]
            == report["results"][candidate["result_index"]]["material"]
            and candidate.get("bom")
            == report["results"][candidate["result_index"]].get("bom")
            for node in tree["nodes"]
            for candidate in node["candidates"]
        )
    )


def connect_tree(project, tree, *, from_tree=False):
    """Share PDF choices/results; identity review never confirms placement.

    Tree edits may add manual PDFs or explicit identity reviews. Inventory
    updates refresh those same parts everywhere. Similar descriptions are not
    enough to join records, and an ambiguous row is left disconnected.
    """
    if not tree_matches(project, tree):
        raise ValueError("The part tree belongs to a different BOM project")
    tree["indexed_pdfs"] = project["indexed_pdfs"]
    tree["pdf_search_coverage"] = deepcopy(project.get("search_coverage", []))
    tree["pdf_search_errors"] = deepcopy(project.get("search_errors", []))
    report = project.get("material_report")
    material_results = (
        report["results"] if report_matches(project, report) else []
    )
    for node in tree["nodes"]:
        for candidate in node["candidates"]:
            index = item_index(project, candidate.get("bom"))
            candidate["inventory_index"] = index
            if index is None:
                ri = candidate["result_index"]
                source = (
                    material_results[ri]
                    if 0 <= ri < len(material_results)
                    else {}
                )
                if (
                    source.get("material") == candidate["material"]
                    and "pdf_candidates" in source
                ):
                    retained = [
                        pdf
                        for pdf in candidate["pdf_candidates"]
                        if pdf.get("manual")
                        or pdf["path"]
                        == (node.get("confirmed_pdf") or {}).get("path")
                    ]
                    candidate["pdf_candidates"] = deepcopy(
                        source["pdf_candidates"]
                    )
                    by_path = {
                        source_key(pdf["path"]): pdf
                        for pdf in candidate["pdf_candidates"]
                    }
                    for pdf in retained:
                        current = by_path.get(source_key(pdf["path"]))
                        if current is None:
                            candidate["pdf_candidates"].append(deepcopy(pdf))
                        elif pdf.get("manual"):
                            current.update(manual=True, reason=pdf["reason"])
                continue
            item = project["items"][index]
            reviewed_type = candidate.get("classification", {})
            if reviewed_type.get("method") == "Manual review" and (
                from_tree
                or item["classification"].get("method") != "Manual review"
            ):
                # A comparison worker's older snapshot cannot erase a type
                # correction made in the shared tree while PDFs were read.
                item["classification"] = deepcopy(reviewed_type)
            if from_tree and not is_excluded_part(item["bom"]):
                known = {source_key(p["path"]) for p in item["candidates"]}
                for pdf in candidate["pdf_candidates"]:
                    if (
                        pdf.get("manual")
                        and source_key(pdf["path"]) not in known
                    ):
                        item["candidates"].append(deepcopy(pdf))
                        known.add(source_key(pdf["path"]))
                selected = (
                    node.get("selected_result_index")
                    == candidate["result_index"]
                )
                reviewed = node.get("confirmed_pdf") if selected else None
                if (
                    reviewed
                    and node.get("part_link_confirmed")
                    and item["required"]
                ):
                    if (
                        reviewed.get("part_number")
                        != item["bom"]["part_number"]
                        or not reviewed.get("review_note", "").strip()
                        or source_key(reviewed.get("path")) not in known
                        or not reviewed.get("sha256")
                        or not reviewed.get("pages")
                    ):
                        raise ValueError(
                            "The tree PDF review does not identify this BOM row"
                        )
                    item["confirmed_pdf"] = deepcopy(reviewed)
                    if candidate.get("pdf_reviews"):
                        from comparison.pdf_match_memory import validate_review

                        reviews = {
                            review["sha256"]: review
                            for review in item.get("pdf_reviews", [])
                        }
                        for review in candidate["pdf_reviews"]:
                            validate_review(review)
                            reviews[review["sha256"]] = deepcopy(review)
                        item["pdf_reviews"] = list(reviews.values())
                    item.pop("validation_error", None)
            candidate["pdf_candidates"] = item["candidates"]
            candidate["pdf_shortlist"] = item.get("pdf_shortlist")
            candidate["confirmed_pdf"] = item.get("confirmed_pdf")
            candidate["pdf_reviews"] = deepcopy(item.get("pdf_reviews", []))
            candidate["auto_pdf"] = item.get("auto_pdf")
            candidate["measurement_comparison"] = item.get(
                "measurement_comparison"
            )
            candidate["candidate_comparisons"] = item.get(
                "candidate_comparisons", []
            )
            candidate["required"] = item["required"]
            candidate["scope_note"] = item["scope_note"]
            candidate["classification"] = deepcopy(item["classification"])
            if (
                node.get("part_link_confirmed")
                and node.get("selected_result_index")
                == candidate["result_index"]
            ):
                node["confirmed_pdf"] = deepcopy(item.get("confirmed_pdf"))
                node["status"] = (
                    "READY TO COMPARE"
                    if node["confirmed_pdf"]
                    else "PDF NEEDED"
                )
    return tree


def validate_workflow_report(project):
    """Validate persisted material evidence before the connected UI uses it."""
    report = project.get("material_report")
    if report is None:
        return
    try:
        if not report_matches(project, report):
            raise ValueError("Material comparison belongs to a different BOM")
        source = report["material_list"]
        if not isinstance(source["path"], str) or len(source["sha256"]) != 64:
            raise ValueError("Invalid material-list source")
        if not source["pages"] or any(
            type(p) is not int or p < 1 for p in source["pages"]
        ):
            raise ValueError("Invalid material-list pages")
        if not isinstance(report["results"], list):
            raise ValueError("Invalid material comparison rows")
        statuses = {"MATCH", "DIFFERENCE", "NOT FOUND", "REVIEW"}
        for result in report["results"]:
            if result["status"] not in statuses or not isinstance(
                result["reason"], str
            ):
                raise ValueError("Invalid material comparison result")
            for key in ("device", "description", "manufacturer_info"):
                if not isinstance(result["material"][key], str):
                    raise ValueError("Invalid material row")
            if result["material"]["source"]["page"] not in source["pages"]:
                raise ValueError("Invalid material row page")
            candidates = result.get("pdf_candidates", [])
            if not isinstance(candidates, list) or any(
                not isinstance(pdf, dict)
                or not isinstance(pdf.get("path"), str)
                or not isinstance(pdf.get("reason"), str)
                for pdf in candidates
            ):
                raise ValueError("Invalid drawing material PDF references")
            if (
                result.get("bom") is not None
                and item_index(project, result["bom"]) is None
            ):
                raise ValueError("Material comparison has an unknown BOM row")
        if report["counts"] != {
            s: sum(r["status"] == s for r in report["results"])
            for s in statuses
        }:
            raise ValueError("Invalid material comparison counts")
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Malformed saved material comparison") from error


