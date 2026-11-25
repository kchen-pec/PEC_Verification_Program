"""Keep useful part drawings prominent and apply project part exclusions."""

from pathlib import Path
import ntpath
from functools import lru_cache
import re

FUSE_SCOPE_NOTE = "Fuses removed from this project's cutout comparison."
PART_SCOPE_NOTE = (
    "Fuses and relays removed from this project's cutout comparison."
)


def is_fuse(row):
    """Use the description, never a short device tag or manufacturer substring."""
    return bool(
        re.search(
            r"\bFUSE(?:S|[ -]*(?:HOLDERS?|BLOCKS?|LINKS?))?\b",
            (row or {}).get("description", ""),
            re.I,
        )
    )


def is_relay(row):
    """Identify relay descriptions without confusing R1-1 pilot-light tags."""
    return bool(
        re.search(r"\bRELAYS?\b", (row or {}).get("description", ""), re.I)
    )


def is_excluded_part(row):
    return is_fuse(row) or is_relay(row)


def apply_part_exclusions(project):
    """Retain source BOM rows for auditing, but remove their active PDF workflow."""
    if project.get("pdf_discovery_only"):
        return
    for item in project["items"]:
        if is_excluded_part(item["bom"]):
            item["required"] = False
            item["scope_note"] = PART_SCOPE_NOTE
            item["candidates"] = []
            item["confirmed_pdf"] = None
            for key in (
                "auto_pdf",
                "measurement_comparison",
                "candidate_comparisons",
                "validation_error",
            ):
                item.pop(key, None)


@lru_cache(maxsize=8192)
def supporting_document(path):
    """Filename evidence that a PDF is primarily a supporting document.

    These remain available for review: a manual can contain dimensions, and a
    filename alone cannot establish whether it is the applicable part drawing.
    """
    name = re.sub(r"[_-]+", " ", Path(path).stem).casefold()
    return bool(
        re.search(
            r"\b(manual|instructions?|order\s*form|brochure|"
            r"wiring|schematic|elementary(?:\s+diagrams?)?|order(?:ing)?\s*form|"
            r"bill\s*of\s*materials?|bom|materials?\s*(?:list|release)|list\s*of\s*materials?|"
            r"inventory\s*list|comments?|responses?|binders?|control\s*circuit|"
            r"controller\s*diagrams?|contact\s*development)\b|^all$",
            name,
        )
    )


@lru_cache(maxsize=8192)
def mounting_document(path):
    """Filename evidence of a mechanical reference, never model approval."""
    name = re.sub(r"[_-]+", " ", Path(path).stem)
    return bool(
        re.search(
            r"\b(?:plates?|cut\s*outs?|mount(?:ing)?|"
            r"dimensions?|dimensional|dimensioned|drill(?:ing)?|"
            r"hole\s+patterns?)\b",
            name,
            re.I,
        )
    )


def _identifier_match(candidate, identifier, *, model=False):
    """Match a whole identifier in the filename or recorded native-text evidence."""
    from input.bom_lookup import _compact, _text_pattern, _type_pattern

    identifier = identifier.strip()
    if not identifier:
        return False
    if candidate.get("identity_in_content") is False:
        return False
    pattern = (_type_pattern if model else _text_pattern)(identifier)
    return (
        bool(
            pattern
            and pattern.search(ntpath.basename(candidate["path"]).upper())
        )
        or (
            candidate.get("identity_in_content") is True
            and any(
                _compact(term) == _compact(identifier)
                for term in candidate.get("content_identifiers", [])
            )
        )
        or (
            candidate.get("evidence") == "native PDF text"
            and any(
                _compact(term) == _compact(identifier)
                for term in (candidate.get("matched_terms") or [])
            )
        )
    )


def part_number_match(candidate, bom):
    """Match the requested identifier, not its folder or a shared number prefix."""
    return _identifier_match(candidate, (bom or {}).get("part_number", ""))


def manufacturer_model_match(candidate, bom):
    from input.bom_lookup import supplier_identities

    return any(
        _identifier_match(candidate, model, model=True)
        for _, model in supplier_identities(
            (bom or {}).get("manufacturer_info", "")
        )
    )


def scanned_part_reference(candidate, bom):
    """An inspected OCR identity is a reference awaiting manual review."""
    from input.bom_lookup import _compact, supplier_identities

    part = (bom or {}).get("part_number", "").strip()
    identifiers = [
        part,
        *(
            model
            for _, model in supplier_identities(
                (bom or {}).get("manufacturer_info", "")
            )
        ),
    ]
    return bool(
        part
        and candidate.get("evidence") == "OCR model field"
        and candidate.get("reference_only")
        and candidate.get("part_document")
        and candidate.get("content_sha256")
        and not candidate.get("project_document")
        and not candidate.get("rejected")
        and any(
            _compact(term) == _compact(identifier)
            for term in candidate.get("matched_terms", [])
            for identifier in identifiers
            if identifier
        )
    )


def type_part_reference(candidate, bom):
    """A generic device tag may have a mounting reference without a model match."""
    from input.bom_lookup import _text_pattern, supplier_identities

    if (bom or {}).get("component_type") and candidate.get(
        "lookup_kind"
    ) == "outline_type_reference":
        from comparison.part_discovery import component_kind

        return bool(
            component_kind(ntpath.basename(candidate["path"]))
            == bom["component_type"]
            and candidate.get("part_document")
            and candidate.get("content_sha256")
            and candidate.get("reference_only")
            and not candidate.get("project_document")
            and not candidate.get("rejected")
        )
    part = (bom or {}).get("part_number", "").strip().upper()
    return bool(
        re.fullmatch(r"[A-Z]{3,12}", part)
        and not any(
            model
            for _, model in supplier_identities(
                (bom or {}).get("manufacturer_info", "")
            )
        )
        and candidate.get("lookup_kind") == "type_reference"
        and candidate.get("reference_only")
        and candidate.get("dimensional_pdf")
        and candidate.get("part_document")
        and candidate.get("content_sha256")
        and not candidate.get("project_document")
        and not candidate.get("rejected")
        and mounting_document(candidate["path"])
        and _text_pattern(part).search(
            ntpath.basename(candidate["path"]).upper()
        )
    )


def part_reference(candidate, bom):
    """Allow an inspected part document with exact identity but no readable cutout."""
    from comparison.pdf_shortlist import component_mismatch

    if candidate.get("family_reference"):
        return bool(
            candidate.get("reference_only")
            and candidate.get("part_document")
            and candidate.get("content_sha256")
            and not candidate.get("project_document")
            and not candidate.get("rejected")
        )
    if scanned_part_reference(candidate, bom) or type_part_reference(
        candidate, bom
    ):
        return True
    if (
        candidate.get("rejected")
        or (
            candidate.get("evidence") == "OCR model field"
            and not candidate.get("pdf_review", {}).get("status") == "approved"
        )
        or not bom
        or not candidate.get("part_document")
        or (
            candidate.get("identity_in_content") is False
            and not candidate.get("manual")
            and candidate.get("pdf_review", {}).get("status") != "approved"
        )
        or (not candidate.get("manual") and component_mismatch(candidate, bom))
    ):
        return False
    return bool(
        candidate.get("manual")
        or candidate.get("pdf_review", {}).get("status") == "approved"
        or (
            re.search(r"\d", bom.get("part_number", ""))
            and part_number_match(candidate, bom)
        )
        or manufacturer_model_match(candidate, bom)
    )


def pdf_priority(candidate, *, pinned=(), bom=None):
    """Order purpose within model evidence; keep family leads unconfirmed."""
    path = candidate["path"]
    mounting = mounting_document(path) or mounting_document(
        candidate.get("catalogue_link", {}).get("document_type", "")
    )
    if path in pinned:
        group = -3
    elif candidate.get("pdf_review", {}).get("status") == "approved":
        group = -2
    elif supporting_document(path):
        group = 4
    elif recommended_pdf(candidate):
        group = 0 if mounting else 1
    else:
        group = 2 if mounting else 3
    priority = (
        group,
        not bool(candidate.get("catalogue_link")),
        -candidate.get("score", 0),
        len(path),
        path.casefold(),
        path,
    )
    return (
        bool(candidate.get("rejected")),
        *(
            (
                path not in pinned,
                candidate.get("pdf_review", {}).get("status") != "approved",
                not part_number_match(candidate, bom),
                not manufacturer_model_match(candidate, bom),
                *priority,
            )
            if bom
            else priority
        ),
    )


def recommended_pdf(candidate):
    if (
        candidate.get("rejected")
        or candidate.get("identity_in_content") is False
        or (
            candidate.get("reference_only")
            and candidate.get("comparison_eligible") is False
        )
        or candidate.get("evidence") == "OCR model field"
        or candidate.get("lookup_kind") == "type_reference"
    ):
        return False
    if candidate.get("manual") or candidate.get(
        "reason", ""
    ).casefold().startswith("manually selected"):
        return True  # Explicitly added by the user.
    if supporting_document(candidate["path"]):
        return False
    return (
        candidate.get("score", 0) >= 85
        or candidate.get("evidence") == "native PDF text"
    )


def preferred_pdf_candidates(candidates):
    """Exact mechanical evidence outranks generic references and family leads."""
    candidates = [
        c
        for c in candidates
        if not c.get("rejected") and c.get("evidence") != "OCR model field"
    ]
    exact = [c for c in candidates if recommended_pdf(c)]
    mounting = [
        c
        for c in exact
        if mounting_document(c["path"]) and not supporting_document(c["path"])
    ]
    return mounting or candidates


def _one_per_content(choices, pinned, hashes=None):
    """Only known identical bytes/page scopes share a display entry; no file I/O."""
    names = {}
    for pair in choices:
        candidate = pair[1]
        digest = (
            candidate.get("content_sha256")
            if candidate.get("content_path") == candidate["path"]
            else None
        ) or (hashes or {}).get(candidate["path"])
        review = candidate.get("pdf_review") or {}
        name = (
            (
                digest,
                tuple(review.get("pages") or candidate.get("pages_hint") or []),
                bool(candidate.get("rejected")),
            )
            if digest
            else candidate["path"]
        )
        previous = names.get(name)
        if previous is None or (
            candidate.get("manual")
            and not previous[1].get("manual")
            and previous[1]["path"] not in pinned
        ):
            names[name] = pair
    return list(names.values())


def preferred_pdf_count(bom):
    return (
        1
        if bom
        and (
            bom.get("part_number", "").strip().upper() == "HMI"
            or re.search(
                r"\b(?:HMI|HUMAN[ -]+MACHINE\s+INTERFACE|OPERATOR\s+INTERFACE)\b",
                bom.get("description", ""),
                re.I,
            )
        )
        else 2
    )


def visible_pdf_choices(
    candidates,
    *,
    show_more=False,
    pinned=(),
    query="",
    shortlist=None,
    part_drawings_only=False,
    bom=None,
    all_matches=False,
    batch_cache=None,
):
    """Return original indices so filtering cannot select a different source."""
    if batch_cache is not None:
        pinned = tuple(pinned)
        key = (
            id(candidates),
            show_more,
            frozenset(p for p in pinned if p),
            query.strip().casefold(),
            id(shortlist),
            part_drawings_only,
            all_matches,
            bool(bom),
            tuple(
                (bom or {}).get(field, "")
                for field in ("part_number", "manufacturer_info", "description")
            ),
        )
        if key not in batch_cache:
            batch_cache[key] = visible_pdf_choices(
                candidates,
                show_more=show_more,
                pinned=pinned,
                query=query,
                shortlist=shortlist,
                part_drawings_only=part_drawings_only,
                bom=bom,
                all_matches=all_matches,
            )
        return batch_cache[key]
    pinned = set(pinned)
    query = query.strip().casefold()
    from comparison.pdf_shortlist import current_shortlist

    shortlist = current_shortlist(candidates, shortlist)
    hashes = (shortlist or {}).get("content_hashes", {})
    if part_drawings_only:
        choices = [
            (i, c)
            for i, c in enumerate(candidates)
            if (not c.get("rejected") or show_more)
            and (
                (
                    c.get("dimensional_pdf")
                    and c.get("identity_in_content") is not False
                )
                or part_reference(c, bom)
                or c.get("pdf_review")
                or c.get("evidence") == "OCR model field"
                or c.get("catalogue_link")
                or (c.get("manual") and not c.get("drawing_rejection"))
                or (
                    bom
                    and c["path"] in pinned
                    and c.get("identity_in_content") is False
                    and not c.get("project_document")
                )
            )
        ]
        choices = _one_per_content(
            sorted(
                choices,
                key=lambda pair: pdf_priority(pair[1], pinned=pinned, bom=bom),
            ),
            pinned,
            hashes,
        )
        return (
            choices
            if show_more or all_matches
            else choices[: preferred_pdf_count(bom)]
        )
    if shortlist is not None and not show_more:
        from comparison.pdf_shortlist import path_key

        paths = {path_key(p) for p in shortlist["paths"]}
        choices = [
            (i, c)
            for i, c in enumerate(candidates)
            if not c.get("rejected")
            and (
                path_key(c["path"]) in paths
                or c["path"] in pinned
                or part_number_match(c, bom)
            )
        ]
        return _one_per_content(
            sorted(
                choices,
                key=lambda pair: pdf_priority(pair[1], pinned=pinned, bom=bom),
            ),
            pinned,
            hashes,
        )[:2]
    has_source = any(
        c["path"] in pinned or recommended_pdf(c) for c in candidates
    )
    has_mounting_source = any(
        recommended_pdf(c)
        and mounting_document(c["path"])
        and not supporting_document(c["path"])
        for c in candidates
    )
    suggestions = set()
    if not has_source:
        # Keep a few actionable leads visible while retaining every result in
        # Show more PDFs. Presentation never changes comparison eligibility.
        suggestions = [
            index
            for index, candidate in sorted(
                enumerate(candidates),
                key=lambda pair: pdf_priority(pair[1], bom=bom),
            )
            if candidate.get("lookup_kind")
            in {
                "keyword",
                "folder",
                "type_model",
                "drawing_family",
                "model_family",
            }
            and not supporting_document(candidate["path"])
        ]
        suggestions = set(suggestions[:3])
    visible = [
        (index, candidate)
        for index, candidate in enumerate(candidates)
        if (not candidate.get("rejected") or show_more)
        and (
            show_more
            or part_number_match(candidate, bom)
            or candidate["path"] in pinned
            or recommended_pdf(candidate)
            or (
                not has_mounting_source
                and candidate.get("score", 0) >= 30
                and mounting_document(candidate["path"])
                and not supporting_document(candidate["path"])
                and (
                    candidate.get("comparison_eligible")
                    or candidate.get("lookup_kind")
                    in {"model_family", "drawing_family", "type_model"}
                    or re.search(
                        r"model family|shared drawing|BOM type",
                        candidate.get("reason", ""),
                        re.I,
                    )
                )
            )
            or index in suggestions
            or (query and query in Path(candidate["path"]).name.casefold())
        )
    ]
    return _one_per_content(
        sorted(
            visible,
            key=lambda pair: pdf_priority(pair[1], pinned=pinned, bom=bom),
        ),
        pinned,
        hashes,
    )


def discovery_status(item, *, candidate=None):
    """Report document availability separately from measurement/placement review."""
    if candidate and candidate.get("rejected"):
        return "Rejected"
    candidates = item["candidates"] if candidate is None else [candidate]
    if not candidates:
        return "No PDF found"
    return (
        "PDF available"
        if any(not pdf.get("rejected") for pdf in candidates)
        else "Rejected"
    )


def discovery_review(item, *, candidate=None):
    """Flag conflicting or unresolved evidence without changing PDF availability."""
    if item.get("source_conflicts") or item.get("validation_error"):
        return "Needs review"
    if candidate is None:
        selected = item.get("confirmed_pdf") or item.get("auto_pdf") or {}
        if selected.get("path"):
            candidate = next(
                (
                    pdf
                    for pdf in item["candidates"]
                    if pdf["path"] == selected["path"]
                ),
                None,
            )
            if candidate is None:
                return "Needs review"
    checks = [item.get("measurement_comparison") or {}]
    checks.extend(
        check
        for check in item.get("candidate_comparisons", [])
        if candidate is None
        or (check.get("source_pdf") or {}).get("path", check.get("path"))
        == candidate["path"]
    )
    if any(
        check.get("quality_status") == "REVIEW"
        or check.get("status")
        not in {
            None,
            "",
            "WAITING",
            "PDF MISSING",
            "EXCLUDED",
            "PASS",
            "VALUES MATCH",
        }
        for check in checks
    ):
        return "Needs review"
    candidates = item["candidates"] if candidate is None else [candidate]
    for pdf in candidates:
        rejection = pdf.get("drawing_rejection")
        if pdf.get("rejected") or (
            rejection
            and rejection != "No readable mounting or cutout dimensions found"
        ):
            return "Needs review"
        if (
            pdf.get("pdf_review", {}).get("status") == "approved"
            or (item.get("confirmed_pdf") or {}).get("path") == pdf["path"]
        ):
            continue
        if pdf.get("identity_in_content") is False:
            return "Needs review"
        if (
            pdf.get("evidence") == "OCR model field"
            or pdf.get("comparison_eligible") is False
            or (
                pdf.get("lookup_kind") == "drawing_family"
                and not part_number_match(pdf, item.get("bom"))
            )
            or not (
                _identifier_match(
                    pdf,
                    (item.get("bom") or {}).get("part_number", ""),
                    model=True,
                )
                or manufacturer_model_match(pdf, item.get("bom"))
            )
        ):
            return "Needs review"
    return ""


def pdf_choice_label(candidate):
    if candidate.get("rejected"):
        return "Rejected: " + candidate["pdf_review"]["review_note"]
    if candidate.get("pdf_review", {}).get("status") == "approved":
        review = candidate["pdf_review"]
        return (
            f"Approved: {review['model']} | revision {review['revision'] or 'unspecified'} | pages "
            + ", ".join(map(str, review["pages"]))
        )
    if candidate.get("evidence") == "OCR model field":
        return "Scanned model found; needs review"
    if candidate.get("lookup_kind") == "type_reference":
        return "Mounting reference; exact manufacturer/model needs review"
    if candidate.get("identity_in_content") is False:
        reason = (
            candidate.get("identity_rejection") or "Part identity needs review"
        )
        return (
            "Engineering drawing link; " + reason
            if candidate.get("catalogue_link")
            else reason
        )
    if candidate.get("catalogue_link"):
        link = candidate["catalogue_link"]
        return "Engineering drawing link; review model/revision" + (
            f" | {link['drawing_number']} | revision {link['revision'] or 'unspecified'}"
            if link.get("drawing_number")
            else ""
        )
    if candidate.get("dimensional_pdf"):
        return "Dimensional pages: " + ", ".join(
            map(str, candidate["dimension_pages"])
        )
    if candidate.get("manual") or candidate.get(
        "reason", ""
    ).casefold().startswith("manually selected"):
        return "Added by you"
    if candidate.get("part_document"):
        return "Part reference; no readable cutout dimensions"
    if supporting_document(candidate["path"]):
        return "Supporting PDF"
    if candidate.get("evidence") == "native PDF text":
        return (
            "Mounting drawing; model found inside"
            if mounting_document(candidate["path"])
            else "Model found inside"
        )
    if candidate.get("score", 0) >= 85:
        return (
            "Mounting drawing; model match"
            if mounting_document(candidate["path"])
            else "Model match"
        )
    if mounting_document(candidate["path"]):
        return "Mounting drawing; check model"
    if candidate.get("lookup_kind") == "keyword":
        return "Keyword; check model"
    if candidate.get("lookup_kind") == "folder":
        return "Folder; check model"
    if candidate.get("lookup_kind") == "type_model":
        return "BOM type; check model"
    if candidate.get("lookup_kind") == "drawing_family":
        return "Shared drawing; check part"
    return "Check model"


def pdf_display_name(candidate, candidates, *, name_counts=None):
    """Disambiguate same-name revisions without opening PDFs on the UI thread."""
    name = ntpath.basename(candidate["path"])
    count = (
        name_counts.get(name.casefold(), 0)
        if name_counts is not None
        else sum(
            ntpath.basename(c["path"]).casefold() == name.casefold()
            for c in candidates
        )
    )
    if count < 2:
        return name
    revision = (candidate.get("pdf_review") or {}).get("revision")
    return (
        name
        + (" [Rev " + revision + "]" if revision else "")
        + " | "
        + ntpath.dirname(candidate["path"])
    )


def simple_status(value):
    """User-facing labels; stored comparison and review states stay unchanged."""
    return {
        "PLACEMENT REVIEW": "Check location",
        "REVIEW": "Needs review",
        "PART LINK": "Part linked",
        "READY TO COMPARE": "Ready",
        "CONFIRMED": "Reviewed",
        "PDF READY": "PDF reviewed",
        "PDF MISSING": "Missing PDF",
        "MATCH": "Matched",
        "DIFFERENCE": "Different",
        "NOT FOUND": "Missing",
        "PASS": "Measurements match",
        "FAIL": "Measurement mismatch",
        "VALUES MATCH": "Measurements match",
        "POSSIBLE MATCH": "Dimensions need review",
        "PARTIAL MATCH": "Dimensions need review",
        "NO MATCH / REVIEW": "Dimensions need review",
        "ERROR / REVIEW": "Dimensions need review",
        "NO DIMENSIONS": "Dimensions need review",
        "NEEDS OCR": "Dimensions need review",
        "CHOOSE PDF": "Choose drawing",
        "CHECK MODEL": "Choose drawing",
        "WAITING": "Waiting",
        "NOT CHECKED": "Not checked",
        "EXCLUDED": "Excluded",
    }.get(value, value)
