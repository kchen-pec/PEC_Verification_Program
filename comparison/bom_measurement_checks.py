"""Candidate drawing checks keep numeric compatibility separate from identity."""

from copy import deepcopy
import re

from comparison.compatibility_scope import cutout_requirement, spacing_feature
from comparison.pdf_choices import recommended_pdf, supporting_document, mounting_document, pdf_priority, preferred_pdf_candidates


def comparison_sources(item):
    """Compare plausible mounting drawings independently; never select a model."""
    from comparison.bom_auto_compare import available_source

    selected, status = available_source(item)
    if selected and (item.get("confirmed_pdf") or item.get("auto_pdf")):
        return [selected], status
    if status in {"EXCLUDED", "SOURCE CONFLICT"}:
        return [], status
    sources = {}
    from comparison.pdf_shortlist import shortlisted_candidates

    candidates = preferred_pdf_candidates(shortlisted_candidates(item))
    strong_source = any(recommended_pdf(c) for c in item["candidates"])
    for candidate in sorted(candidates, key=pdf_priority):
        if (
            candidate.get('identity_in_content') is False
            or candidate.get('project_document')
            or (candidate.get('reference_only') and candidate.get('comparison_eligible') is False)
        ):
            continue
        mounting = mounting_document(candidate["path"])
        if (
            recommended_pdf(candidate)
            or (
                candidate.get("comparison_eligible")
                and not supporting_document(candidate["path"])
            )
            or (
                candidate.get("score", 0) >= 30
                and mounting
                and not supporting_document(candidate["path"])
                and (
                    not strong_source
                    or candidate.get("lookup_kind")
                    in {"model_family", "drawing_family"}
                )
            )
        ):
            sources.setdefault(
                candidate["path"],
                {
                    "path": candidate["path"],
                    "pages": candidate.get("pages_hint"),
                    "identity_confirmed": False,
                },
            )
    return list(sources.values()), status


def next_action(item, check=None):
    """Plain actions keep drawing identity separate from numeric compatibility."""
    if item.get("source_conflicts") and not item.get("confirmed_pdf"):
        return (
            "Needs review",
            "Check conflicting source models before approving a PDF. "
            + "; ".join(item["source_conflicts"]),
        )
    sources, source_status = (
        comparison_sources(item) if check is None else ([], None)
    )
    result = (
        check if check is not None else item.get("measurement_comparison", {})
    )
    status = result.get("status", source_status or "NOT CHECKED")
    if source_status == "EXCLUDED":
        return "Excluded", item.get(
            "scope_note", "Outside the cutout comparison."
        )
    if check is None and not (
        item.get("confirmed_pdf") or item.get("auto_pdf")
    ):
        from comparison.pdf_shortlist import current_shortlist

        profile = current_shortlist(
            item["candidates"], item.get("pdf_shortlist")
        )
        if profile is not None and not profile["paths"] and item["candidates"]:
            return (
                "Dimensions need review",
                "No readable part drawing found; add a mounting/dimensional PDF. Other references remain under Show more PDFs.",
            )
        if source_status == "PDF MISSING":
            return (
                "Missing PDF",
                "Add the part drawing or search another folder.",
            )
        if source_status in {"CHOOSE PDF", "CHECK MODEL"} or len(sources) > 1:
            return (
                "Choose drawing",
                "Select the applicable part/model and revision from the best drawing suggestions; other PDFs remain under Show more PDFs.",
            )
    if status in {"PASS", "VALUES MATCH"} and not (
        result.get("source_pdf") or {}
    ).get("identity_confirmed", bool(item.get("confirmed_pdf"))):
        return (
            "Confirm model",
            "Measurements match; confirm the exact manufacturer model, revision and physical location before approval.",
        )
    if status in {"PASS", "VALUES MATCH"}:
        return (
            "Measurements match",
            "Matches "
            + (", ".join(result.get("matched_details", [])) or "a DXF detail")
            + "; review model and physical location separately.",
        )
    if status == "FAIL":
        return (
            "Measurement mismatch",
            "Inspect the mismatched values and highlighted source; confirm units, hole quantity and spacing, then correct the drawing or choose the applicable PDF.",
        )
    if status in {"WAITING", "NOT CHECKED"} and (sources or check is not None):
        return "Not checked", "Compare the available drawing to the panel DXF."
    return "Dimensions need review", result.get("error") or {
        "NEEDS OCR": "Enable Read scanned PDFs, or inspect the drawing manually.",
        "NO DIMENSIONS": "No usable mounting dimensions were recovered; choose a dimensional drawing.",
        "PARTIAL MATCH": "Some dimensions match, but required values or quantities are missing.",
        "POSSIBLE MATCH": "Possible dimensions need confirmation before a measurement pass.",
    }.get(status, "Check the extracted dimensions, units and DXF detail.")


def _half_step(value):
    """Half of the last printed digit: '5.47' -> 0.005, '(139.0)' -> 0.05."""
    import re

    match = re.search(r"[.,](\d+)", str(value.get("display_value") or ""))
    return 0.5 * 10 ** -(len(match.group(1)) if match else 0)


def _unit_twin(value, others):
    """Find the same size printed in the other unit right beside this value.

    Drawings print "5.47" over "(139.0)", or "Ø 22.3" beside '0.88"'. A twin
    must be stacked or on the same row, on the same page, and agree after
    conversion to the printed precision. Returns (unit, category): a value
    without a unit takes the one its twin implies, and the Ø on either twin
    makes both diameters. Two independent readings that still convert
    correctly are very unlikely to be misreads.
    """
    source = value.get("source", {})
    box = source.get("bbox")
    # Whole numbers are too coarse to prove anything ("10" ~ 0.4" within rounding).
    if (
        value.get("conflicting_text")
        or value.get("value") is None
        or not box
        or _half_step(value) >= 0.5
    ):
        return None
    alternate = value.get("alternate") or {}
    printed = re.search(
        r"[(\[]\s*(\d*\.?\d+)\s*[)\]]\s*$", str(value.get("display_value") or "")
    )
    if not value.get("unit") and alternate.get("value") is not None and printed:
        # Inline "1.00 (25.4)": the bracketed twin has no unit word either.
        step = 0.5 * 10 ** -len(printed[1].partition(".")[2])
        for unit, inch, mm in (
            ("inch", value["value"], alternate["value"]),
            ("mm", alternate["value"], value["value"]),
        ):
            if abs(inch * 25.4 - mm) <= (
                (_half_step(value) if unit == "inch" else step) * 25.4
                + (step if unit == "inch" else _half_step(value))
                + 1e-9
            ):
                return unit, value.get("category")
    height = box[3] - box[1]
    units = [value["unit"]] if value.get("unit") else ["inch", "mm"]
    for twin in others:
        twin_box = twin.get("source", {}).get("bbox")
        if (
            twin is value
            or twin.get("value") is None
            or twin.get("conflicting_text")
            or twin.get("source", {}).get("page") != source.get("page")
            or not twin_box
            or _half_step(twin) >= 0.5
        ):
            continue
        stacked = min(box[2], twin_box[2]) > max(box[0], twin_box[0]) and (
            max(twin_box[1] - box[3], box[1] - twin_box[3]) <= height
        )
        same_row = min(box[3], twin_box[3]) > max(box[1], twin_box[1]) and (
            max(twin_box[0] - box[2], box[0] - twin_box[2]) <= 4 * height
        )
        if not (stacked or same_row):
            continue
        for unit in units:
            other = {"inch": "mm", "mm": "inch"}.get(unit)
            # At least one of the pair must print its unit, or the pair uses the
            # dual-dimension form: "1.41" over "(35.9)", with no unit words.
            bare_pair = (
                not value.get("unit")
                and not twin.get("unit")
                and bool(value.get("parenthesized"))
                != bool(twin.get("parenthesized"))
            )
            if not other or (
                twin.get("unit")
                not in ({other} if not value.get("unit") else {other, None})
                and not bare_pair
            ):
                continue
            inch, mm = (value, twin) if unit == "inch" else (twin, value)
            if abs(inch["value"] * 25.4 - mm["value"]) <= (
                _half_step(inch) * 25.4 + _half_step(mm) + 1e-9
            ):
                category = value.get("category")
                if category == "linear" and twin.get("category") == "diameter":
                    category = "diameter"
                return unit, category
    return None


def with_twin_units(part):
    """A copy of the part with missing units read from printed inch/mm twins.

    Order is kept and nothing is accepted or verified, so these stay pending.
    """
    pending = part.get("unresolved_dimensions", [])
    if part.get("source", {}).get("format") != "PDF" or any(
        value.get("unit_twin_confirmed") for value in pending
    ):
        return part  # numeric_part has already paired these
    # Pair against the printed units only, so one inferred unit never seeds another.
    twins = [
        None if value.get("unit") else _unit_twin(value, pending)
        for value in pending
    ]
    if not any(twins):
        return part
    return dict(
        part,
        unresolved_dimensions=[
            dict(value, unit=twin[0], category=twin[1]) if twin else value
            for value, twin in zip(pending, twins)
        ],
    )


def numeric_part(part, *, all_dimensions=False):
    """Accept clear native drawing values for numeric checks, retaining review flags.

    The original extraction is never modified or marked verified. OCR, edited
    evidence, uncertain numbers and unspecified units remain pending review,
    except a value confirmed by its printed inch/mm twin, which also supplies
    a missing unit (e.g. "Ø 22.3" beside '0.88"' is 22.3 mm).
    """
    result = deepcopy(part)
    accepted, unresolved = [], []
    pending = result.get("unresolved_dimensions", [])
    # Pair against the printed units only, so one inferred unit never seeds another.
    twins = [_unit_twin(value, pending) for value in pending]
    for value, twin in zip(pending, twins):
        if twin:
            value["unit_twin_confirmed"] = True
            value["unit"], value["category"] = twin
        usable = (
            (
                value.get("source", {}).get("extraction") == "native_text"
                or twin is not None
            )
            and value.get("value") is not None
            and value.get("unit") in {"inch", "mm", "cm", "degree"}
            and value.get("feature_evidence", {}).get("extraction")
            in {None, "native_text"}
            and not any(
                value.get(key)
                for key in (
                    "bare_integer",
                    "parse_incomplete",
                    "conflicting_text",
                    "requires_source_confirmation",
                    "reference",
                )
            )
            and (
                all_dimensions
                or value.get("category") == "diameter"
                or cutout_requirement(value)
                or spacing_feature(value)
            )
        )
        if usable:
            accepted.append(value)
        else:
            unresolved.append(value)
    result["measurements"] = result.get("measurements", []) + accepted
    result["unresolved_dimensions"] = unresolved
    return result, bool(accepted)


def summarize_checks(checks, source_status):
    if len(checks) == 1:
        return deepcopy(checks[0])
    statuses = [check["status"] for check in checks]
    status = next(
        (
            s
            for s in ("PASS", "VALUES MATCH", "POSSIBLE MATCH", "PARTIAL MATCH")
            if s in statuses
        ),
        None,
    )
    if status is None:
        status = (
            "FAIL"
            if statuses and all(s == "FAIL" for s in statuses)
            else "REVIEW"
        )
    return {
        "status": status,
        "quality_status": "REVIEW",
        "model_status": source_status,
        "matched_details": sorted(
            {d for c in checks for d in c.get("matched_details", [])}
        ),
        "note": "Each candidate PDF was compared separately. PASS means its extracted mounting measurements match a DXF detail. Choose the applicable model/revision; physical placement remains subject to review.",
    }
