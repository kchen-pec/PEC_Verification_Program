"""Actual BOM inventory, supplier PDF review, and reproducible comparison inputs."""

from copy import deepcopy
import hashlib
import json
import ntpath
from pathlib import Path
import re
import sqlite3
import time
import uuid

from comparison.part_classification import classify_part
from comparison.pdf_choices import is_excluded_part, apply_part_exclusions, PART_SCOPE_NOTE
from input.bom_lookup import (
    read_bom_rows,
    index_pdfs,
    candidate_matches,
    PdfCatalogue,
)
from input.pdf_search import relevant_text_paths, search_pdf_text, inspect_part_drawings, has_model_reference
from input.pdf_dimensions import file_digest, select_pages, PdfExtractionCancelled
from input.bom_sources import bom_metadata, restore_bom
from input.pdf_folder_index import default_index_directory, text_cache_path
from input.pdf_open import reading_pdf


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise PdfExtractionCancelled("BOM PDF processing canceled")


def item_status(item):
    if is_excluded_part(item["bom"]) or not item["required"]:
        return "EXCLUDED"
    if item.get("validation_error"):
        return "REVIEW"
    if item.get("confirmed_pdf"):
        return "PDF READY"
    return "REVIEW" if item["candidates"] else "PDF MISSING"


def inventory_summary(project):
    items = project["items"]
    statuses = [item_status(i) for i in items]
    return {
        "total": len(items),
        "required": sum(i["required"] for i in items),
        "ready": statuses.count("PDF READY"),
        "missing": statuses.count("PDF MISSING"),
        "review": statuses.count("REVIEW"),
        "excluded": statuses.count("EXCLUDED"),
        "complete": bool(items)
        and "PDF MISSING" not in statuses
        and "REVIEW" not in statuses,
    }


def validate_inventory(project):
    """Reject malformed saved inventories before they enter the desktop state."""
    try:
        if (
            not isinstance(project, dict)
            or project.get("kind") != "bom_pdf_inventory"
            or project.get("schema_version") != 1
        ):
            raise ValueError("Choose a saved BOM PDF inventory")
        if not isinstance(project["items"], list) or not project["items"]:
            raise ValueError("The saved inventory has no BOM items")
        if (
            "automatic_ocr" in project
            and type(project["automatic_ocr"]) is not bool
        ):
            raise ValueError("Invalid scanned PDF reading setting")
        if not isinstance(project["bom"]["path"], str) or not re.fullmatch(
            r"[a-f0-9]{64}", project["bom"]["sha256"]
        ):
            raise ValueError("Invalid BOM source identity")
        restore_bom(project["bom"])
        if not isinstance(project.get("search_folders"), list) or any(
            not isinstance(r, str) for r in project["search_folders"]
        ):
            raise ValueError("Invalid PDF search folders")
        if "panel" in project and (
            not isinstance(project["panel"], dict)
            or not isinstance(project["panel"].get("path"), str)
        ):
            raise ValueError("Invalid panel source")
        if "outline_input" in project:
            outline = project["outline_input"]
            if (
                not isinstance(outline, dict)
                or not isinstance(outline.get("path"), str)
                or type(outline.get("page")) is not int
                or outline["page"] < 1
            ):
                raise ValueError("Invalid outline input")
        for key, kind in (
            ("part_pdf_index", dict),
            ("lookup_coverage", dict),
            ("drawing_catalogue", dict),
            ("search_coverage", list),
        ):
            if key in project and not isinstance(project[key], kind):
                raise ValueError("Invalid saved search details")
        if any(
            not isinstance(root, dict)
            for root in project.get("search_coverage", [])
        ):
            raise ValueError("Invalid saved search details")
        ids = set()
        for item in project["items"]:
            if item["id"] in ids or not isinstance(item["id"], str):
                raise ValueError("Duplicate or invalid BOM item identity")
            ids.add(item["id"])
            for key in (
                "item",
                "quantity",
                "description",
                "part_number",
                "location",
                "manufacturer_info",
            ):
                if not isinstance(item["bom"][key], str):
                    raise ValueError("Invalid BOM row data")
            if type(item["required"]) is not bool or not isinstance(
                item["scope_note"], str
            ):
                raise ValueError("Invalid BOM comparison scope")
            if not item["required"] and not item["scope_note"].strip():
                raise ValueError("Excluded BOM items require a scope note")
            if item["classification"]["category"] not in {
                "Electrical",
                "Mechanical",
                "Both",
                "Review",
            }:
                raise ValueError("Invalid part type")
            if type(item["bom"]["page"]) is not int or item["bom"]["page"] < 1:
                raise ValueError("Invalid BOM source page")
            if project["bom"].get("sources"):
                origin = item["bom"].get("bom_source")
                source = next(
                    (
                        source
                        for source in project["bom"]["sources"]
                        if source["start_page"]
                        <= item["bom"]["page"]
                        < source["start_page"] + source["page_count"]
                    ),
                    None,
                )
                if not source or origin != {
                    "path": source["path"],
                    "sha256": source["sha256"],
                    "page": item["bom"]["page"] - source["start_page"] + 1,
                }:
                    raise ValueError("Invalid original BOM row provenance")
            for candidate in item["candidates"]:
                if not isinstance(candidate["path"], str) or not isinstance(
                    candidate["reason"], str
                ):
                    raise ValueError("Invalid PDF candidate")
                if "catalogue_link" in candidate:
                    from comparison.drawing_catalogue import validate_link

                    validate_link(candidate["catalogue_link"])
                if "score" in candidate and type(candidate["score"]) not in (
                    int,
                    float,
                ):
                    raise ValueError("Invalid PDF match score")
                if "pdf_review" in candidate and not isinstance(
                    candidate["pdf_review"], dict
                ):
                    raise ValueError("Invalid PDF review")
                if (
                    "rejected" in candidate
                    and type(candidate["rejected"]) is not bool
                ):
                    raise ValueError("Invalid PDF rejection flag")
            if "catalogue_links" in item:
                from comparison.drawing_catalogue import validate_link

                if not isinstance(item["catalogue_links"], list):
                    raise ValueError("Invalid drawing catalogue links")
                for link in item["catalogue_links"]:
                    validate_link(link)
                    if link.get("availability") not in {
                        "available",
                        "not_accessible",
                    }:
                        raise ValueError(
                            "Invalid drawing catalogue availability"
                        )
            from comparison.pdf_match_memory import validate_review

            if not isinstance(item.get("pdf_reviews", []), list):
                raise ValueError("Invalid PDF match history")
            for review in item.get("pdf_reviews", []):
                validate_review(review)
            for candidate in item["candidates"]:
                if candidate.get("pdf_review") is not None:
                    validate_review(candidate["pdf_review"])
            if not isinstance(item.get("source_conflicts", []), list) or any(
                not isinstance(value, str)
                for value in item.get("source_conflicts", [])
            ):
                raise ValueError("Invalid source model conflicts")
            reference = item.get("online_reference")
            if reference is not None:
                from comparison.online_pdf import valid_web_url

                if (
                    not isinstance(reference, dict)
                    or not valid_web_url(reference.get("url"))
                    or reference.get("kind")
                    not in {"pdf", "product_page", "search"}
                    or reference.get("verified") is not False
                    or reference.get("part_number")
                    != item["bom"]["part_number"]
                    or reference.get("manufacturer_info")
                    != item["bom"]["manufacturer_info"]
                    or not isinstance(reference.get("matched_identifier"), str)
                    or not isinstance(reference.get("checked_at"), str)
                    or (
                        reference.get("kind") != "search"
                        and not re.fullmatch(
                            r"[a-f0-9]{64}", str(reference.get("sha256", ""))
                        )
                    )
                ):
                    raise ValueError("Invalid online part reference")
            profile = item.get("pdf_shortlist")
            if profile is not None:
                from comparison.pdf_shortlist import path_key

                if (
                    not isinstance(profile, dict)
                    or profile.get("version") != 1
                    or not isinstance(profile.get("paths"), list)
                    or len(profile["paths"]) > 2
                    or any(not isinstance(p, str) for p in profile["paths"])
                    or len(set(map(path_key, profile["paths"])))
                    != len(profile["paths"])
                    or not isinstance(profile.get("copies", {}), dict)
                    or any(
                        not isinstance(k, str)
                        or not isinstance(v, list)
                        or any(not isinstance(p, str) for p in v)
                        for k, v in profile.get("copies", {}).items()
                    )
                    or not isinstance(profile.get("reasons", {}), dict)
                    or any(
                        not isinstance(k, str) or not isinstance(v, str)
                        for k, v in profile.get("reasons", {}).items()
                    )
                ):
                    raise ValueError(
                        "Invalid drawing shortlist; find PDFs again"
                    )
            selected = item.get("auto_pdf")
            if selected:
                if (
                    not isinstance(selected, dict)
                    or not isinstance(selected.get("path"), str)
                    or not any(
                        c["path"] == selected["path"]
                        for c in item["candidates"]
                    )
                    or not isinstance(selected.get("pages"), list)
                    or not selected["pages"]
                    or any(
                        type(p) is not int or p < 1 for p in selected["pages"]
                    )
                ):
                    raise ValueError(
                        "Invalid automatic comparison PDF selection"
                    )
            confirmed = item.get("confirmed_pdf")
            if confirmed:
                if any(
                    key in confirmed and not isinstance(confirmed[key], str)
                    for key in ("model", "revision")
                ):
                    raise ValueError("Invalid reviewed model or revision")
                if not isinstance(confirmed["path"], str) or not re.fullmatch(
                    r"[a-f0-9]{64}", confirmed["sha256"]
                ):
                    raise ValueError("Invalid reviewed PDF identity")
                if (
                    confirmed["part_number"] != item["bom"]["part_number"]
                    or not confirmed["review_note"].strip()
                ):
                    raise ValueError(
                        "Reviewed PDF does not identify this BOM part"
                    )
                if not confirmed["pages"] or any(
                    type(p) is not int or p < 1 for p in confirmed["pages"]
                ):
                    raise ValueError("Invalid reviewed PDF pages")
        if type(project["indexed_pdfs"]) is not int or not isinstance(
            project["search_errors"], list
        ):
            raise ValueError("Invalid search summary")
        inventory_summary(project)
        if not isinstance(project.get("source_issues", []), list):
            raise ValueError("Invalid source checks")
        for issue in project.get("source_issues", []):
            if (
                not isinstance(issue, dict)
                or issue.get("kind") not in {"duplicate_bom", "model_conflict"}
                or any(
                    not isinstance(issue.get(key), str)
                    for key in ("message", "action")
                )
                or not isinstance(issue.get("sources"), list)
                or any(not isinstance(value, str) for value in issue["sources"])
                or not isinstance(issue.get("items"), list)
                or any(
                    type(index) is not int
                    or not 0 <= index < len(project["items"])
                    for index in issue["items"]
                )
            ):
                raise ValueError("Invalid source check details")
        if project.get("outline_organization"):
            from comparison.bom_outline import validate_outline_organization

            validate_outline_organization(project)
        if "material_report" in project:
            from comparison.bom_workflow import validate_workflow_report

            validate_workflow_report(project)
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Malformed saved BOM PDF inventory") from error
    return project


def build_bom_inventory(
    bom_path,
    roots,
    *,
    progress=None,
    cancel=None,
    search_text=False,
    automatic_text=True,
    cache_path=None,
    previous=None,
    pdf_discovery_only=False,
    folder_index_directory=None,
    refresh_folders=False,
    material_report=None,
    review_store=None,
    on_result=None,
    deep_scan=False,
    defer_pdf_search=False,
):
    _cancelled(cancel)
    path = Path(bom_path)
    digest = file_digest(path)
    same_bom = bool(
        previous
        and previous.get("bom", {}).get("sha256") == digest
        and ntpath.normcase(ntpath.normpath(previous["bom"]["path"]))
        == ntpath.normcase(ntpath.normpath(str(path)))
    )
    if (
        pdf_discovery_only
        and not defer_pdf_search
        and previous
        and previous.get("outline_organization")
        and not same_bom
    ):
        raise ValueError(
            "BOM changed; run the workflow to read its outline before searching."
        )
    rows = read_bom_rows(path)
    if progress:
        progress(
            "Checking BOM sources and manufacturer models before PDF search..."
        )
    _cancelled(cancel)
    items = []
    for index, bom in enumerate(rows):
        _cancelled(cancel)
        items.append(
            {
                "id": f"{index}:{bom['item']}",
                "bom": bom,
                "classification": classify_part({}, bom),
                "required": True,
                "scope_note": "",
                "confirmed_pdf": None,
                "candidates": [],
            }
        )
    material_items = []
    material_report = deepcopy(
        material_report
        or (previous.get("material_report") if same_bom else None)
    )
    if material_report:
        from comparison.bom_workflow import validate_workflow_report, item_index

        context = {
            "bom": bom_metadata(path, digest),
            "items": items,
            "material_report": material_report,
        }
        validate_workflow_report(context)
        material_source = material_report["material_list"]
        if file_digest(material_source["path"]) != material_source["sha256"]:
            raise ValueError(
                "Drawing material list changed; compare its current pages with the BOM again."
            )
        for result in material_report["results"]:
            _cancelled(cancel)
            material = result["material"]
            index = (
                item_index(context, result.get("bom"))
                if result["status"] == "MATCH"
                else None
            )
            row = {
                "part_number": items[index]["bom"]["part_number"]
                if index is not None
                else "",
                "manufacturer_info": material["manufacturer_info"],
                "description": material["description"],
                "location": material["device"],
                "bom_source": {
                    "path": material_source["path"],
                    "sha256": material_source["sha256"],
                    "page": material["source"]["page"],
                },
            }
            material_items.append(
                {"bom": row, "candidates": [], "inventory_index": index}
            )
    search_items = items + material_items
    if pdf_discovery_only and same_bom and previous.get("outline_organization"):
        from comparison.bom_outline import outline_pdf_targets
        from comparison.bom_workflow import item_index

        scoped = {}
        for _, candidate in outline_pdf_targets(previous):
            index = item_index({"items": items}, candidate.get("bom"))
            if index is not None:
                scoped[id(items[index])] = items[index]
            result_index = candidate.get("result_index")
            if type(result_index) is int and 0 <= result_index < len(
                material_items
            ):
                material_items[result_index]["candidates"] = deepcopy(
                    material_report["results"][result_index].get(
                        "pdf_candidates", []
                    )
                )
                scoped[id(material_items[result_index])] = material_items[
                    result_index
                ]
        search_items = list(scoped.values())
        for item, prior in zip(items, previous["items"]):
            if item["bom"] == prior["bom"]:
                item["candidates"] = deepcopy(prior.get("candidates", []))
    from comparison.bom_source_checks import check_bom_sources

    source_issues = check_bom_sources(
        rows, bom_metadata(path, digest), material_report
    )
    for issue in source_issues:
        if progress:
            progress(issue["message"] + " " + issue["action"])
        for index in issue["items"]:
            items[index].setdefault("source_conflicts", []).append(
                issue["message"]
            )
    from comparison.pdf_match_memory import read_reviews, restore_pdf_reviews
    from comparison.drawing_catalogue import read_links, apply_drawing_links

    store = review_store or (
        Path(folder_index_directory).parent / "reviewed-pdfs.sqlite"
        if folder_index_directory is not None
        else None
    )
    saved_reviews, catalogue_links, catalogue_errors = {}, [], []
    try:
        saved_reviews = read_reviews(store)
        catalogue_links = read_links(store, catalogue_errors)
    except (OSError, ValueError, TypeError, sqlite3.DatabaseError) as error:
        catalogue_errors.append(
            f"Saved PDF reviews/drawing catalogue unavailable: {error}"
        )
    review_errors = restore_pdf_reviews(
        items, digest, saved_reviews, cancel=cancel
    )
    last_update, published_match, last_items = 0, False, None

    def publish(_stage=None):
        nonlocal last_update, published_match, last_items
        if on_result is None:
            return
        now = time.monotonic()
        if not published_match:
            published_match = any(has_model_reference(item) for item in items)
            if published_match:
                last_update = 0
        if now - last_update >= 0.5:
            last_update = now
            visible_items = items
            if pdf_discovery_only:
                from comparison.all_parts import reference_candidates

                visible_items = [
                    dict(
                        item,
                        candidates=[
                            *reference_candidates(item),
                            *(
                                c
                                for c in item["candidates"]
                                if c.get("rejected")
                            ),
                        ],
                    )
                    for item in items
                ]
            if visible_items == last_items:
                return
            update = dict(
                kind="bom_pdf_inventory",
                schema_version=1,
                bom=bom_metadata(path, digest),
                search_folders=[str(root) for root in roots],
                items=deepcopy(visible_items),
                native_text_search=search_text,
                pdf_discovery_only=pdf_discovery_only,
                source_issues=deepcopy(source_issues),
                lookup_in_progress=True,
                indexed_pdfs=0,
                search_coverage=[],
                search_errors=[],
                text_search_coverage={},
            )
            last_items = update["items"]
            on_result(update)

    from input.search_folders import staged_search_folders

    staged_result = None
    if (
        not defer_pdf_search
        and pdf_discovery_only
        and (
            len(staged_search_folders(roots)) > 1
            or (same_bom and previous.get("outline_organization"))
        )
    ):
        from comparison.all_parts import search_staged_references

        cache_path = cache_path or text_cache_path()
        sources = [bom_metadata(path, digest)]
        if material_report:
            sources.append(material_source)
        staged_result = dict(records=search_items, sources=sources, errors=[])
        apply_drawing_links(search_items, digest, [], [], cancel=cancel)
        search_staged_references(
            staged_result,
            roots,
            bom_path=path,
            cache_path=cache_path,
            directory=folder_index_directory or default_index_directory(),
            refresh=refresh_folders,
            progress=progress,
            cancel=cancel,
            drawing_links=catalogue_links,
            review_store=store,
            on_result=publish,
            deep_scan=deep_scan,
        )
        coverage = staged_result["search_coverage"]
        errors = [*review_errors, *catalogue_errors, *staged_result["errors"]]
        text_report = dict(staged_result["text_search"], mode="staged")
        reused = staged_result["reused_lookups"]
        part_index = None
        paths = []
        needs_folder_search = bool(coverage)
    else:
        coverage = []
        scan = index_pdfs
        scan_options = {}
        if folder_index_directory is not None:
            from input.pdf_folder_index import indexed_pdfs

            scan = indexed_pdfs
            scan_options = {
                "directory": folder_index_directory,
                "refresh": refresh_folders,
            }
        needs_folder_search = not defer_pdf_search and (
            search_text
            or any(not item.get("confirmed_pdf") for item in search_items)
        )
        if needs_folder_search:
            paths, errors = scan(
                roots,
                **scan_options,
                root_reports=coverage,
                cancel=cancel,
                progress=lambda count, root: progress(
                    f"Indexed {count} PDFs in {root}"
                )
                if progress
                else None,
            )
        else:
            paths, errors = [], []
            coverage.extend(
                dict(
                    path=str(root),
                    status="deferred" if defer_pdf_search else "catalogue_only",
                    pdfs_seen=0,
                    new_pdfs=0,
                )
                for root in roots
            )
            if progress:
                progress(
                    "PDF library search will run once for the complete All Parts inventory."
                    if defer_pdf_search
                    else "Reviewed catalogue covers all parts; folder search is not needed."
                )
        errors.extend(review_errors)
        errors.extend(catalogue_errors)
        apply_drawing_links(
            search_items, digest, catalogue_links, paths, cancel=cancel
        )
        text_report = {
            "mode": "all" if search_text or automatic_text else "off"
        }
        from input.part_pdf_index import PartPdfIndex

        part_index = PartPdfIndex(
            folder_index_directory,
            roots,
            paths,
            coverage,
            search_items,
            text_report["mode"],
            pdf_discovery_only,
            cancel=cancel,
        )
        pending, reused = [], 0
        for item in search_items:
            if item.get("confirmed_pdf") and not search_text:
                continue
            matches = None if deep_scan else part_index.get(item["bom"])
            if matches is None:
                pending.append(item)
            else:
                reused += 1
                known = {c["path"]: c for c in item["candidates"]}
                for candidate in matches:
                    if candidate["path"] in known:
                        known[candidate["path"]].update(candidate)
                    else:
                        item["candidates"].append(candidate)
        if progress and part_index.path is not None:
            progress(
                f"Saved part lookup: {reused}/{len(search_items)} lookups reused"
            )
        if pending:
            catalogue = PdfCatalogue(paths, cancel=cancel)
            for item in pending:
                matches = candidate_matches(
                    item["bom"],
                    catalogue,
                    limit=None,
                    cancel=cancel,
                    include_excluded=pdf_discovery_only,
                )
                known = {c["path"]: c for c in item["candidates"]}
                for candidate in matches:
                    if candidate["path"] in known:
                        known[candidate["path"]].update(candidate)
                    else:
                        item["candidates"].append(candidate)
        if paths and pending and (search_text or automatic_text or deep_scan):
            if cache_path is None:
                cache_path = text_cache_path()
            text_paths = (
                paths
                if search_text
                else relevant_text_paths(
                    search_items,
                    catalogue,
                    cancel=cancel,
                    include_excluded=pdf_discovery_only,
                )
            )
            text_paths = list(dict.fromkeys([*text_paths, *paths]))
            if pdf_discovery_only and automatic_text and not search_text:
                from input.pdf_search import cached_identifier_paths

                try:
                    cached_paths = cached_identifier_paths(
                        pending,
                        paths,
                        cache_path,
                        cancel=cancel,
                        progress=progress,
                        report=text_report,
                    )
                    text_paths = list(
                        dict.fromkeys([*cached_paths, *text_paths])
                    )
                except (OSError, ValueError, sqlite3.DatabaseError) as error:
                    errors.append(
                        f"Whole-cache PDF search unavailable: {error}"
                    )
            errors.extend(
                search_pdf_text(
                    pending,
                    text_paths,
                    cache_path,
                    progress=progress,
                    cancel=cancel,
                    report=text_report,
                    include_excluded=pdf_discovery_only,
                    source_digests=part_index.hashes
                    if pdf_discovery_only or part_index.path is not None
                    else None,
                    search_scanned=True,
                    on_result=publish,
                    deep_scan=deep_scan,
                )
            )
    discovered = [
        dict(bom=item["bom"], candidates=list(item["candidates"]))
        for item in search_items
        if not any(
            c.get("manual") or c.get("catalogue_link")
            for c in item["candidates"]
        )
    ]
    _cancelled(cancel)
    if file_digest(path) != digest:
        raise ValueError("BOM changed during search; search again")
    if same_bom:
        old = {i["id"]: i for i in previous["items"]}
        for item in items:
            prior = old.get(item["id"])
            if prior and prior["bom"] == item["bom"]:
                for key in (
                    "classification",
                    "required",
                    "scope_note",
                    "confirmed_pdf",
                    "auto_pdf",
                    "outline_binding",
                    "validation_error",
                    "online_reference",
                    "pdf_reviews",
                ):
                    if key in prior:
                        item[key] = deepcopy(prior[key])
                if item.get("source_conflicts", []) != prior.get(
                    "source_conflicts", []
                ):
                    item["confirmed_pdf"] = None
                known = {c["path"] for c in item["candidates"]}
                chosen = {
                    prior[key]["path"]
                    for key in ("auto_pdf", "confirmed_pdf")
                    if prior.get(key)
                }
                for candidate in prior["candidates"]:
                    if (
                        candidate.get("manual") or candidate["path"] in chosen
                    ) and candidate["path"] not in known:
                        retained = deepcopy(candidate)
                        retained["manual"] = True
                        retained["reason"] = (
                            "Previous PDF choice; check source availability and revision"
                        )
                        item["candidates"].append(retained)
                        known.add(candidate["path"])
    if pdf_discovery_only:
        inspection = (
            search_items
            if staged_result is None
            else [
                dict(
                    bom=item["bom"],
                    candidates=[
                        c
                        for c in item["candidates"]
                        if not c.get("reference_inspected") or c.get("manual")
                    ],
                )
                for item in search_items
            ]
        )
        errors.extend(
            inspect_part_drawings(
                inspection,
                cache_path or text_cache_path(),
                progress=progress,
                cancel=cancel,
                source_digests=part_index.hashes
                if part_index is not None and part_index.path is not None
                else None,
            )
        )
    if material_report:
        for result, reference in zip(
            material_report["results"], material_items
        ):
            for candidate in reference["candidates"]:
                candidate["material_source"] = {
                    "path": material_source["path"],
                    "sha256": material_source["sha256"],
                    "page": result["material"]["source"]["page"],
                    "device": result["material"]["device"],
                    "manufacturer_info": result["material"][
                        "manufacturer_info"
                    ],
                }
            result["pdf_candidates"] = reference["candidates"]
            index = reference["inventory_index"]
            if index is not None:
                known = {
                    ntpath.normcase(ntpath.normpath(c["path"])): c
                    for c in items[index]["candidates"]
                }
                for candidate in reference["candidates"]:
                    key = ntpath.normcase(ntpath.normpath(candidate["path"]))
                    if key not in known:
                        items[index]["candidates"].append(deepcopy(candidate))
                        known[key] = items[index]["candidates"][-1]
                    else:
                        known[key].setdefault(
                            "material_source",
                            deepcopy(candidate["material_source"]),
                        )
        if file_digest(material_source["path"]) != material_source["sha256"]:
            raise ValueError(
                "Drawing material list changed during PDF search; compare its current pages again."
            )
    result = {
        "kind": "bom_pdf_inventory",
        "schema_version": 1,
        "bom": bom_metadata(path, digest),
        "search_folders": [str(r) for r in roots],
        "indexed_pdfs": staged_result["indexed_pdfs"]
        if staged_result
        else len(paths),
        "search_coverage": coverage,
        "search_errors": errors,
        "native_text_search": search_text,
        "text_search_coverage": text_report,
        "part_pdf_index": {
            "path": str(part_index.path)
            if part_index is not None and part_index.path
            else None,
            "hits": reused,
            "lookups": sum(
                stage["parts_searched"]
                for stage in staged_result["search_stages"]
            )
            if staged_result is not None
            else len(search_items),
        },
        "automatic_ocr": bool(
            previous and previous.get("automatic_ocr", False)
        ),
        "items": items,
        "source_issues": source_issues,
        "pdf_discovery_only": pdf_discovery_only,
        "lookup_coverage": dict(
            native_text_complete=not defer_pdf_search
            and bool(search_text or automatic_text),
            deep_scan=deep_scan,
            scan_scope="all PDFs"
            if deep_scan
            else "candidate PDFs; first two model pages",
            other_scans_require_deep_scan=not deep_scan,
        ),
    }
    if material_report:
        result["material_report"] = material_report
    if pdf_discovery_only:
        for item in items:
            if item["scope_note"] == PART_SCOPE_NOTE:
                item["required"] = True
                item["scope_note"] = ""
    apply_part_exclusions(result)
    if same_bom and previous.get("outline_organization"):
        result["outline_organization"] = deepcopy(
            previous["outline_organization"]
        )
    if same_bom and "outline_input" in previous:
        result["outline_input"] = deepcopy(previous["outline_input"])
    if same_bom and "tag_detail_map" in previous:
        result["tag_detail_map"] = deepcopy(previous["tag_detail_map"])
    errors.extend(
        restore_pdf_reviews(items, digest, saved_reviews, cancel=cancel)
    )
    result["drawing_catalogue"] = {
        "folder_search_skipped": not needs_folder_search,
        "linked_parts": sum(bool(i.get("catalogue_links")) for i in items),
        "reviewed_parts": sum(bool(i.get("confirmed_pdf")) for i in items),
        "unavailable_links": sum(
            link["availability"] == "not_accessible"
            for i in items
            for link in i.get("catalogue_links", [])
        ),
    }
    apply_part_exclusions(result)
    from comparison.pdf_shortlist import resolve_project_shortlists

    resolve_project_shortlists(result, cancel=cancel, progress=progress)
    from input.part_pdf_index import only_unusable_pdfs

    if part_index is not None and only_unusable_pdfs(errors):
        part_index.save(discovered, {"path": str(path), "sha256": digest})
    if staged_result is not None:
        result["search_stages"] = staged_result["search_stages"]
    return result


def add_pdf_candidate(item, path, *, include_excluded=False):
    if not include_excluded and is_excluded_part(item["bom"]):
        raise ValueError(PART_SCOPE_NOTE)
    path = Path(path)
    if path.suffix.lower() != ".pdf" or not path.is_file():
        raise ValueError("Choose an available PDF")
    if not any(c["path"] == str(path) for c in item["candidates"]):
        item["candidates"].append(
            {
                "path": str(path),
                "score": 0,
                "reason": "Manually selected; review model and revision",
                "manual": True,
            }
        )


def confirm_bom_pdf(
    item,
    path,
    pages,
    note,
    *,
    model=None,
    revision="",
    project_key="",
    store=None,
    include_excluded=False,
):
    if not include_excluded and is_excluded_part(item["bom"]):
        raise ValueError(PART_SCOPE_NOTE)

    if not item["required"]:
        raise ValueError("Include this BOM item in the panel comparison first")
    if not any(c["path"] == str(path) for c in item["candidates"]):
        raise ValueError("Select a PDF candidate for this BOM item")
    if not str(pages).strip() or not note.strip():
        raise ValueError(
            "Enter applicable PDF pages and an identity/revision review note"
        )
    digest = file_digest(path)
    with reading_pdf(path) as doc:
        if doc.needs_pass:
            raise ValueError("The part PDF requires a password")
        selected = select_pages(pages, len(doc))
    if file_digest(path) != digest:
        raise ValueError("Part PDF changed during review; review again")
    source = {
        "path": str(path),
        "sha256": digest,
        "pages": selected,
        "part_number": item["bom"]["part_number"],
        "bom_item": item["bom"]["item"],
        "review_note": note.strip(),
    }
    from comparison.pdf_match_memory import remember_review

    review = remember_review(
        item,
        source,
        "approved",
        model=model,
        revision=revision,
        project_key=project_key,
        store=store,
    )
    item["confirmed_pdf"] = dict(
        source, model=review["model"], revision=review["revision"]
    )
    item.pop("auto_pdf", None)
    item.pop("measurement_comparison", None)
    item.pop("candidate_comparisons", None)
    item.pop("pdf_shortlist", None)
    item.pop("validation_error", None)


def set_item_scope(item, required, note):
    if required and is_excluded_part(item["bom"]):
        raise ValueError(PART_SCOPE_NOTE)
    if not required and not note.strip():
        raise ValueError(
            "Explain why this BOM item has no panel cutout or mounting requirement"
        )
    item["required"] = bool(required)
    item["scope_note"] = note.strip()


def prepare_bom_comparison(
    project,
    panel_path,
    output_dir,
    *,
    progress=None,
    cancel=None,
    available_only=False,
):
    """Copy reviewed pages into separate part inputs; shared catalogs stay distinct."""
    import pymupdf

    apply_part_exclusions(project)
    _cancelled(cancel)
    panel = Path(panel_path)
    if panel.suffix.lower() != ".dxf" or not panel.is_file():
        raise ValueError("Choose the panel DXF")
    if file_digest(project["bom"]["path"]) != project["bom"]["sha256"]:
        raise ValueError("Actual BOM changed; search its PDFs again")
    if [i["bom"] for i in project["items"]] != read_bom_rows(
        project["bom"]["path"]
    ):
        raise ValueError(
            "Inventory does not contain every row of the actual BOM; search again"
        )
    pending = [
        i
        for i in project["items"]
        if item_status(i) not in {"PDF READY", "EXCLUDED"}
    ]
    if pending and not available_only:
        raise ValueError(
            f"{len(pending)} BOM items still need PDF review. Resolve them or mark items without panel mounting requirements as excluded."
        )
    required = [
        i
        for i in project["items"]
        if i["required"]
        and (not available_only or item_status(i) == "PDF READY")
    ]
    if not required:
        raise ValueError("No BOM items are included in the panel comparison")
    if any(
        not i.get("scope_note", "").strip()
        for i in project["items"]
        if not i["required"]
    ):
        raise ValueError("Every excluded BOM item requires a scope note")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    inputs = {}
    for index, item in enumerate(required):
        _cancelled(cancel)
        source = item["confirmed_pdf"]
        if progress:
            progress(
                f"Preparing BOM item {item['bom']['item']} ({index+1}/{len(required)})"
            )
        try:
            if source["part_number"] != item["bom"]["part_number"]:
                raise ValueError("Confirmed PDF is for a different BOM part")
            if file_digest(source["path"]) != source["sha256"]:
                raise ValueError("Part PDF changed; review it again")
            key = json.dumps(
                [source["sha256"], source["pages"], source["part_number"]]
            )
            identity = hashlib.sha256(key.encode()).hexdigest()[:20]
            safe_part = (
                re.sub(r"[^A-Za-z0-9_-]", "_", source["part_number"])[:70]
                or "part"
            )
            staged = output / f"{safe_part}-{identity}.pdf"
            if identity not in inputs:
                with reading_pdf(source["path"]) as doc:
                    if doc.needs_pass:
                        raise ValueError("Part PDF requires a password")
                    selected = select_pages(source["pages"], len(doc))
                    with pymupdf.open() as part:
                        for page in selected:
                            _cancelled(cancel)
                            part.insert_pdf(
                                doc, from_page=page - 1, to_page=page - 1
                            )
                        temporary = staged.with_name(
                            staged.stem + "-" + uuid.uuid4().hex + ".tmp.pdf"
                        )
                        try:
                            part.save(temporary, garbage=4, deflate=True)
                            if file_digest(source["path"]) != source["sha256"]:
                                raise ValueError(
                                    "Part PDF changed while preparing comparison"
                                )
                            temporary.replace(staged)
                        finally:
                            temporary.unlink(missing_ok=True)
                if file_digest(source["path"]) != source["sha256"]:
                    raise ValueError(
                        "Part PDF changed while preparing comparison"
                    )
                inputs[identity] = {
                    "pdf": {
                        "path": str(staged),
                        "sha256": file_digest(staged),
                        "part_number": source["part_number"],
                        "pages": list(range(1, len(selected) + 1)),
                    },
                    "source_pdf": deepcopy(source),
                    "bom_items": [],
                }
            inputs[identity]["bom_items"].append(deepcopy(item["bom"]))
        except PdfExtractionCancelled:
            raise
        except (OSError, ValueError, RuntimeError) as error:
            item["validation_error"] = str(error)
            raise ValueError(
                f"BOM item {item['bom']['item']}: {error}"
            ) from error
    if file_digest(project["bom"]["path"]) != project["bom"]["sha256"]:
        raise ValueError(
            "Actual BOM changed while preparing comparison; search again"
        )
    manifest = deepcopy(project)
    manifest["panel"] = {"path": str(panel), "sha256": file_digest(panel)}
    manifest["comparison_inputs"] = list(inputs.values())
    manifest["coverage"] = inventory_summary(project)
    manifest["pending_bom_items"] = [i["id"] for i in pending]
    (output / "bom-pdf-inventory.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return list(inputs.values()), manifest
