"""Evidence-ranked drawing suggestions; byte-identical copies share one entry."""

import ntpath
import re
import hashlib
import json

from comparison.pdf_choices import mounting_document, supporting_document, pdf_priority
from input.bom_lookup import is_stock_number
from input.pdf_dimensions import file_digest, PdfExtractionCancelled


def path_key(path):
    return ntpath.normcase(ntpath.normpath(str(path)))


def shortlist_input_key(candidates):
    return hashlib.sha256(
        json.dumps(
            [
                [
                    c.get(k)
                    for k in (
                        "path",
                        "score",
                        "evidence",
                        "manual",
                        "pages_hint",
                        "rejected",
                        "pdf_review",
                        "catalogue_link",
                    )
                ]
                for c in candidates
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()


def current_shortlist(candidates, profile):
    return (
        profile
        if profile
        and profile.get("input_key") == shortlist_input_key(candidates)
        else None
    )


def project_context(project):
    tree = project.get("outline_organization", {}).get("tree", {})
    paths = [
        project.get("bom", {}).get("path", ""),
        project.get("outline_input", {}).get("path", ""),
        tree.get("outline", {}).get("path", ""),
        tree.get("material_list", {}).get("path", ""),
    ]
    ignored = {
        "PDF",
        "BOM",
        "MATERIAL",
        "MATERIALS",
        "LIST",
        "OUTLINE",
        "REV",
        "REVISION",
        "DRAWING",
        "DRAWINGS",
        "ACTUAL",
        "PANEL",
        "PANELS",
        "STATION",
        "PROJECT",
        "SWING",
        "DOOR",
    }
    return sorted(
        {
            word
            for path in paths
            for word in re.findall(r"[A-Z0-9]+", ntpath.basename(path).upper())
            if len(word) >= 5 and word not in ignored and not word.isdigit()
        }
    )


def project_matches(path, context):
    return any(
        re.search(
            r"(?<![A-Z0-9])" + re.escape(word) + r"(?![A-Z0-9])", path.upper()
        )
        for word in context
    )


def drawing_rank(candidate, bom, context=()):
    from input.bom_lookup import _manufacturer_parts, _text_pattern

    path = candidate["path"]
    name = ntpath.basename(path)
    part = bom.get("part_number", "")
    _, model = _manufacturer_parts(bom.get("manufacturer_info", ""))
    exact = any(
        value and (pattern := _text_pattern(value)) and pattern.search(name)
        for value in (part if not is_stock_number(part) else "", model)
    )
    project_match = project_matches(path, context)
    mounting = mounting_document(path) or mounting_document(
        candidate.get("catalogue_link", {}).get("document_type", "")
    )
    identity = (
        0
        if exact
        else 1
        if candidate.get("evidence") == "native PDF text"
        else 2
        if candidate.get("score", 0) >= 30
        else 3
    )
    if mounting and project_match:
        identity = min(identity, 1)
    if candidate.get("catalogue_link"):
        identity = min(identity, 1)
    purpose = (
        0
        if re.search(
            r"\b(?:plates?|cut[ -]*outs?|mount(?:ing)?|drill(?:ing)?)\b",
            name,
            re.I,
        )
        else 1
        if mounting
        else 2
        if re.search(
            r"\b(?:switch|counter|terminal|pilot|light|thermostat|power\s*supply|HMI|motor|contactor|components)\b",
            name,
            re.I,
        )
        else 3
    )
    return (
        candidate.get("pdf_review", {}).get("status") != "approved",
        identity,
        not bool(candidate.get("catalogue_link")),
        purpose,
        not project_match,
        *pdf_priority(candidate),
    )


def component_mismatch(candidate, bom):
    from input.bom_lookup import _manufacturer_parts, _text_pattern
    from comparison.pdf_choices import part_number_match

    if part_number_match(candidate, bom):
        return False

    description = bom.get("description", "").upper()
    name = ntpath.basename(candidate["path"]).upper()
    _, model = _manufacturer_parts(bom.get("manufacturer_info", ""))
    if model and (pattern := _text_pattern(model)) and pattern.search(name):
        return False
    return bool(
        re.search(r"\bMODULE\b", description)
        and (
            re.search(r"\b(?:HMI|SCREEN|DISPLAY|LCC|SWITCHGEAR|SYSTEM)\b", name)
            or not mounting_document(candidate["path"])
        )
        and not re.search(r"\bMODULES?\b", name)
    )


def resolve_pdf_shortlist(
    candidates, bom, context=(), *, cancel=None, hashes=None, pinned=()
):
    """Read only ranked leads until two distinct drawings and an alternative exist.

    Every source stays in candidates. Names alone never establish duplicates;
    unequal same-name files remain distinct, and weak matches stay unconfirmed.
    """
    hashes = {} if hashes is None else hashes
    selected, copies, reasons, errors, unavailable = [], {}, {}, [], []
    digests = {}
    leads = [
        c
        for c in candidates
        if not c.get("rejected")
        and (
            (
                not supporting_document(c["path"])
                and not component_mismatch(c, bom)
            )
            or c.get("manual")
            or c["path"] in pinned
        )
    ]
    leads.sort(
        key=lambda c: (c["path"] not in pinned, drawing_rank(c, bom, context))
    )
    for candidate in leads:
        if cancel is not None and cancel.is_set():
            raise PdfExtractionCancelled("Drawing shortlist canceled")
        path = candidate["path"]
        key = path_key(path)
        if key not in hashes:
            try:
                hashes[key] = file_digest(path)
            except OSError as error:
                hashes[key] = None
                errors.append(f"{path}: {error}")
        digest = hashes[key]
        if digest is None:
            unavailable.append(path)
            continue
        # Keep sources with different applicable page sets separate.
        group = (digest, tuple(candidate.get("pages_hint") or []))
        if group in digests:
            copies[digests[group]].append(path)
            continue
        if len(selected) == 2:
            break
        selected.append(path)
        digests[group] = path
        copies[path] = []
        evidence = []
        if mounting_document(path):
            evidence.append("mounting/cutout drawing")
        if project_matches(path, context):
            evidence.append("current project")
        evidence.append(
            candidate.get("reason") or "part/model lead; review identity"
        )
        reasons[path] = "; ".join(evidence)
    if not selected and unavailable:
        selected = unavailable[:2]
    return {
        "version": 1,
        "paths": selected,
        "copies": copies,
        "reasons": reasons,
        "errors": errors,
        "context": list(context),
        "input_key": shortlist_input_key(candidates),
        "content_hashes": {
            c["path"]: hashes[path_key(c["path"])]
            for c in candidates
            if hashes.get(path_key(c["path"]))
        },
    }


def resolve_project_shortlists(project, *, cancel=None, progress=None):
    from comparison.pdf_choices import is_excluded_part

    context = project_context(project)
    hashes = {}
    for item in project["items"]:
        if not item["required"] or is_excluded_part(item["bom"]):
            continue
        if progress:
            progress(
                f"Finding the best drawing for BOM item {item['bom']['item']}..."
            )
        item["pdf_shortlist"] = resolve_pdf_shortlist(
            item["candidates"],
            item["bom"],
            context,
            cancel=cancel,
            hashes=hashes,
            pinned=[
                item[k]["path"]
                for k in ("confirmed_pdf", "auto_pdf")
                if item.get(k)
            ],
        )
    return project


def shortlisted_candidates(item):
    profile = current_shortlist(item["candidates"], item.get("pdf_shortlist"))
    if not profile:
        return item["candidates"]
    paths = {path_key(p) for p in profile["paths"]}
    return [c for c in item["candidates"] if path_key(c["path"]) in paths]


def shortlist_reason(item, path, *, input_key=None):
    profile = item.get("pdf_shortlist") or {}
    if profile and profile.get("input_key") != (
        input_key
        if input_key is not None
        else shortlist_input_key(item["candidates"])
    ):
        profile = {}
    reason = profile.get("reasons", {}).get(
        path, "Open this PDF and select the applicable model/revision."
    )
    copies = len(profile.get("copies", {}).get(path, []))
    return reason + (
        f"; {copies} byte-identical copies grouped" if copies else ""
    )
