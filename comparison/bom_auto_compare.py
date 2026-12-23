"""Compare available BOM PDFs without approving their identity or measurements."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pymupdf

from comparison.bom_pdf_inventory import validate_inventory, _cancelled
from comparison.detail_part import compare_all_details
from grouping.details import extract_detail_measurements
from input.bom_lookup import read_bom_rows
from input.dxf import extract_dxf
from input.part import extract_part
from input.pdf_dimensions import file_digest, select_pages, PdfExtractionCancelled
from input.pdf_folder_index import app_cache_root
from comparison.pdf_choices import is_excluded_part, apply_part_exclusions, recommended_pdf, preferred_pdf_candidates
from comparison.bom_measurement_checks import comparison_sources, numeric_part, summarize_checks
from comparison.bom_check_cache import BomCheckCache, cache_key, rules_fingerprint
from comparison.pdf_shortlist import project_context, resolve_project_shortlists, shortlisted_candidates

EXTRACTION_DPI = 300


_panel_digests = {}


def _panel_digest(panel_path):
    """Content hash of the panel, re-read only when size or mtime change."""
    try:
        path = Path(str(panel_path).strip())
        info = path.stat()
        stamp = (str(path), info.st_size, info.st_mtime_ns)
        if stamp not in _panel_digests:
            _panel_digests.clear()
            _panel_digests[stamp] = hashlib.sha256(path.read_bytes()).hexdigest()
        return _panel_digests[stamp]
    except OSError:
        return None  # No file yet: the key still follows the path.


def _pdf_stamp(path):
    """Size and mtime of a part PDF: a revised drawing changes the key."""
    try:
        info = Path(str(path)).stat()
        return [info.st_size, info.st_mtime_ns]
    except (OSError, ValueError):
        return None  # Missing now: the key still follows the path.


def _item_pdf_stamps(item):
    """Stamp only the PDF the comparison reads, not every candidate."""
    try:
        source, _ = available_source(item)
    except (KeyError, TypeError):
        source = None
    path = (source or {}).get("path")
    return {path: _pdf_stamp(path)} if path else {}


def comparison_request_key(project, panel_path):
    """Ignore filters and previous results when deciding whether inputs changed."""
    data = {
        "comparison_version": 7,
        "drawing_context": project_context(project),
        "automatic_ocr": bool(project.get("automatic_ocr", False)),
        "bom": project["bom"],
        "panel": str(panel_path).strip(),
        "panel_sha256": _panel_digest(panel_path),
        "items": [
            dict(
                {
                    k: item.get(k)
                    for k in (
                        "id",
                        "bom",
                        "required",
                        "confirmed_pdf",
                        "auto_pdf",
                        "candidates",
                    )
                },
                pdf_files=_item_pdf_stamps(item),
            )
            for item in project["items"]
        ],
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def available_source(item):
    """Prefer a reviewed source or explicit selection; never guess a revision."""
    if is_excluded_part(item["bom"]) or not item["required"]:
        return None, "EXCLUDED"
    rejected = {c["path"] for c in item["candidates"] if c.get("rejected")}
    if any(
        (item.get(key) or {}).get("path") in rejected
        for key in ("confirmed_pdf", "auto_pdf")
    ):
        return None, "CHECK MODEL"
    if item.get("confirmed_pdf"):
        return dict(item["confirmed_pdf"], identity_confirmed=True), None
    if item.get("source_conflicts"):
        return None, "SOURCE CONFLICT"
    selected = item.get("auto_pdf")
    if selected:
        return dict(selected, identity_confirmed=False), None
    candidates = [
        c
        for c in preferred_pdf_candidates(shortlisted_candidates(item))
        if recommended_pdf(c)
    ]
    if not candidates:
        return None, "CHECK MODEL" if item["candidates"] else "PDF MISSING"
    if len(candidates) != 1:
        return None, "CHOOSE PDF"
    candidate = candidates[0]
    if not (
        candidate.get("manual")
        or candidate.get("score", 0) >= 85
        or candidate.get("evidence") == "native PDF text"
    ):
        return None, "CHECK MODEL"
    return {
        "path": candidate["path"],
        "pages": candidate.get("pages_hint"),
        "identity_confirmed": False,
    }, None


def select_auto_pdf(item, path, pages=""):
    """Record a provisional choice, separately from identity confirmation."""
    if is_excluded_part(item["bom"]) or not item["required"]:
        raise ValueError("Include this BOM item first")
    if not any(
        c["path"] == str(path) and not c.get("rejected")
        for c in item["candidates"]
    ):
        raise ValueError("Select a PDF candidate for this BOM item")
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise ValueError("The part PDF requires a password")
        selected = select_pages(pages if str(pages).strip() else None, len(doc))
    item["auto_pdf"] = {"path": str(path), "pages": selected}
    confirmed = item.get("confirmed_pdf")
    if confirmed and (
        confirmed["path"] != str(path) or confirmed["pages"] != selected
    ):
        item["confirmed_pdf"] = None
    item.pop("measurement_comparison", None)
    item.pop("candidate_comparisons", None)


def _result_status(part, report):
    if not any(
        part.get(k)
        for k in ("measurements", "unresolved_dimensions", "thread_callouts")
    ):
        return "NO DIMENSIONS"
    results = report["results"].values()
    if any(
        r["requirements_satisfied"] and not r.get("uncompared_sizes")
        for r in results
    ):
        return "PASS"
    if any(r.get("unidentified_sizes") for r in results) or any(
        any(r["pending_review"].values())
        and not any(r["missing_from_part"].values())
        for r in results
    ):
        return "POSSIBLE MATCH"
    if any(
        any(r["matched"].values()) or any(r["pending_review"].values())
        for r in results
    ):
        return "PARTIAL MATCH"
    return "NO MATCH / REVIEW"


def compare_available_bom_pdfs(
    project,
    panel_path,
    *,
    progress=None,
    cancel=None,
    on_result=None,
    incremental_results=False,
    cache_dir=None,
):
    """Run real extraction and comparison for available rows; retain every BOM row."""
    _cancelled(cancel)
    validate_inventory(project)
    result = deepcopy(project)
    result.pop("comparison_in_progress", None)
    apply_part_exclusions(result)
    panel = Path(panel_path)
    if panel.suffix.lower() != ".dxf" or not panel.is_file():
        raise ValueError("Choose the panel DXF for automatic comparison")
    if file_digest(project["bom"]["path"]) != project["bom"]["sha256"]:
        raise ValueError("Actual BOM changed; find its PDFs again")
    if [i["bom"] for i in project["items"]] != read_bom_rows(
        project["bom"]["path"]
    ):
        raise ValueError(
            "Inventory does not contain every actual BOM row; search again"
        )
    panel_hash = file_digest(panel)
    resolve_project_shortlists(result, cancel=cancel, progress=progress)
    sources = [comparison_sources(i) for i in result["items"]]
    panel_data = None
    if any(source for source, _ in sources):
        if progress:
            progress("Reading DXF measurements for automatic comparison...")
        panel_data = extract_detail_measurements(extract_dxf(panel))
        if file_digest(panel) != panel_hash:
            raise ValueError("Panel DXF changed during comparison; retry")
    extracted, ocr_engine = {}, []
    cache = BomCheckCache(cache_dir)
    request_key = comparison_request_key(project, panel_path)
    ocr_pending = []
    total_pdfs = sum(len(s) for s, _ in sources)
    checked_pdfs = 0
    for index, (item, (item_sources, status)) in enumerate(
        zip(result["items"], sources)
    ):
        _cancelled(cancel)
        item["candidate_comparisons"] = []
        if not item_sources:
            item["measurement_comparison"] = {"status": status}
            continue
        if progress:
            progress(
                f"Comparing BOM item {item['bom']['item']} ({index+1}/{len(sources)})..."
            )
        for source in item_sources:
            _cancelled(cancel)
            checked_pdfs += 1
            if progress:
                progress(
                    f"Checking PDF {checked_pdfs}/{total_pdfs}: {Path(source['path']).name}"
                )
            checked = _compare_source(
                item,
                source,
                panel_data,
                panel,
                panel_hash,
                extracted,
                cancel,
                ocr_mode="never",
                cache=cache,
                ocr_engine=ocr_engine,
            )
            item["candidate_comparisons"].append(checked)
            if checked.get("needs_ocr") and checked["status"] != "PASS":
                ocr_pending.append(
                    (index, source, len(item["candidate_comparisons"]) - 1)
                )
            _publish_result(
                project,
                item,
                status,
                panel,
                panel_hash,
                request_key,
                on_result,
                cancel,
                incremental=incremental_results,
                changed_check=checked,
            )
    if project.get("automatic_ocr"):
        for index, source, check_index in ocr_pending:
            _cancelled(cancel)
            if progress:
                progress(
                    f"Reading scanned PDF: {Path(source['path']).name}. Completed PDF results remain visible."
                )
            item = result["items"][index]
            item["candidate_comparisons"][check_index] = _compare_source(
                item,
                source,
                panel_data,
                panel,
                panel_hash,
                extracted,
                cancel,
                ocr_mode="auto",
                progress=progress,
                cache=cache,
                ocr_engine=ocr_engine,
            )
            _publish_result(
                project,
                item,
                sources[index][1],
                panel,
                panel_hash,
                request_key,
                on_result,
                cancel,
                incremental=incremental_results,
                changed_check=item["candidate_comparisons"][check_index],
            )
    _cancelled(cancel)
    for item, (_, source_status) in zip(result["items"], sources):
        for comparison in item.get("candidate_comparisons", []):
            source = comparison.get("source_pdf")
            if source:
                try:
                    if file_digest(source["path"]) != source["sha256"]:
                        raise ValueError(
                            "Part PDF changed during comparison; retry"
                        )
                except (OSError, ValueError) as error:
                    comparison.clear()
                    comparison.update(
                        status="ERROR / REVIEW",
                        error=str(error),
                        path=source["path"],
                    )
        if item.get("candidate_comparisons"):
            item["measurement_comparison"] = summarize_checks(
                item["candidate_comparisons"], source_status
            )
    if file_digest(panel) != panel_hash:
        raise ValueError("Panel DXF changed during comparison; retry")
    if file_digest(project["bom"]["path"]) != project["bom"]["sha256"]:
        raise ValueError(
            "Actual BOM changed during comparison; find its PDFs again"
        )
    result["automatic_comparison"] = {
        "panel": {"path": str(panel), "sha256": panel_hash},
        "request_key": comparison_request_key(project, panel_path),
        "compared": sum(
            any("comparison" in c for c in i["candidate_comparisons"])
            for i in result["items"]
        ),
        "pdfs_compared": sum(
            "comparison" in c
            for i in result["items"]
            for c in i["candidate_comparisons"]
        ),
        "total": sum(i["required"] for i in result["items"]),
        "reused_pdfs": sum(
            bool(c.get("cache_hit"))
            for i in result["items"]
            for c in i["candidate_comparisons"]
        ),
    }
    return result


def _publish_result(
    project,
    item,
    status,
    panel,
    panel_hash,
    request_key,
    on_result,
    cancel,
    *,
    incremental=False,
    changed_check=None,
):
    _cancelled(cancel)
    if on_result is None:
        return
    if (
        file_digest(panel) != panel_hash
        or file_digest(project["bom"]["path"]) != project["bom"]["sha256"]
    ):
        raise ValueError("BOM or panel changed during comparison; retry")
    checks = item["candidate_comparisons"]
    update = {
        "request_key": request_key,
        "item_id": item["id"],
        "measurement_comparison": summarize_checks(checks, status),
    }
    if item.get("pdf_shortlist") is not None:
        update["pdf_shortlist"] = deepcopy(item["pdf_shortlist"])
    if incremental:
        update["candidate_comparison"] = deepcopy(changed_check)
    else:
        update["candidate_comparisons"] = deepcopy(checks)
    on_result(update)


def _compare_source(
    item,
    source,
    panel_data,
    panel,
    panel_hash,
    extracted,
    cancel,
    *,
    ocr_mode="never",
    progress=None,
    cache=None,
    ocr_engine=None,
):
    try:
        digest = file_digest(source["path"])
        if source.get("sha256") and source["sha256"] != digest:
            raise ValueError("Reviewed PDF changed; review it again")
        with pymupdf.open(source["path"]) as doc:
            if doc.needs_pass:
                raise ValueError("Part PDF requires a password")
            pages = select_pages(source.get("pages"), len(doc))
        key = (
            str(source["path"]),
            digest,
            tuple(pages),
            item["bom"]["part_number"],
            ocr_mode,
            EXTRACTION_DPI,
        )
        cache = cache or BomCheckCache(None)
        extraction_key = (
            cache_key([key, rules_fingerprint("extraction")])
            if cache.directory
            else None
        )
        result_key = (
            cache_key(
                [
                    extraction_key,
                    str(panel),
                    panel_hash,
                    rules_fingerprint("comparison"),
                ]
            )
            if cache.directory
            else None
        )
        memory_key = ("comparison", key, str(panel), panel_hash)
        saved = extracted.get(memory_key) or cache.read("results", result_key)
        if saved:
            extracted[memory_key] = saved
            saved = deepcopy(saved)
            _cancelled(cancel)
            if file_digest(source["path"]) != digest:
                raise ValueError("Part PDF changed during comparison; retry")
            saved["source_pdf"] = dict(source, sha256=digest, pages=pages)
            saved["panel"] = {"path": str(panel), "sha256": panel_hash}
            saved["cache_hit"] = True
            return saved
        if key not in extracted:
            extracted[key] = cache.read("extractions", extraction_key)
        if not extracted[key]:
            extracted[key] = extract_part(
                source["path"],
                item["bom"]["part_number"],
                pages=pages,
                cancel_event=cancel,
                ocr_mode=ocr_mode,
                dpi=EXTRACTION_DPI,
                ocr_engine=ocr_engine,
                cache_dir=app_cache_root() / 'PanelPartVerification' / 'pdf-cache',
                progress=(
                    lambda page, count: progress(
                        f"Reading scanned PDF: {Path(source['path']).name}, page {page}/{count}. Completed results remain visible."
                    )
                )
                if progress
                else None,
            )
        part = extracted[key]
        _cancelled(cancel)
        if part.get("source", {}).get("sha256") not in {None, digest}:
            raise ValueError("Part PDF changed during extraction; retry")
        if file_digest(source["path"]) != digest:
            raise ValueError("Part PDF changed during comparison; retry")
        numeric, native_values = numeric_part(part)
        report = compare_all_details(
            panel_data,
            numeric if native_values else part,
            comparison_mode="displayed_values" if native_values else "verified",
            comparison_scope="cutout_diameter",
        )
        status = _result_status(part, report)
        needs_ocr = any(
            page.get("needs_ocr")
            and (
                page.get("has_raster_content")
                or not page.get("native_text_count")
            )
            for page in part.get("pages", [])
        )
        if native_values and status == "NO MATCH / REVIEW":
            status = "FAIL"
        if needs_ocr and ocr_mode == "never" and status != "PASS":
            status = "NEEDS OCR"
        checked = {
            "status": status,
            "quality_status": "REVIEW",
            "needs_ocr": needs_ocr,
            "matched_details": [
                name
                for name, detail in report["results"].items()
                if detail["requirements_satisfied"]
                and not detail.get("uncompared_sizes")
            ],
            "source_pdf": dict(source, sha256=digest, pages=pages),
            "panel": {"path": str(panel), "sha256": panel_hash},
            "measurements": part.get("measurements", [])
            + part.get("unresolved_dimensions", []),
            "comparison": report,
            "note": "PASS means the extracted mounting measurements match a DXF detail. Model/revision, page coverage and physical placement review are recorded separately."
            + (
                " This PDF includes scanned or unreadable drawing content. Enable Read scanned PDFs in Details / settings to process it after the readable PDFs."
                if needs_ocr and ocr_mode == "never" and status != "PASS"
                else ""
            ),
        }
        # Transient OCR failures must be retried after OCR becomes available.
        if not (
            ocr_mode != "never"
            and any(page.get("issues") for page in part.get("pages", []))
        ):
            cache.write("extractions", extraction_key, part)
            cache.write("results", result_key, checked)
            extracted[memory_key] = deepcopy(checked)
        return checked
    except PdfExtractionCancelled:
        raise
    except Exception as error:
        return {
            "status": "ERROR / REVIEW",
            "error": str(error),
            "path": source["path"],
        }


def comparison_evidence_text(result):
    """Show source values and DXF comparison evidence without implying approval."""
    lines = [f"Automatic measurements: {result['status']}"]
    from comparison.bom_measurement_checks import next_action

    action, reason = next_action({"candidates": []}, result)
    lines.append(f"Next action: {action}. {reason}")
    if result.get("error"):
        lines.append(result["error"])
    source = result.get("source_pdf")
    if source:
        lines.append(
            f"PDF: {source['path']} | pages {source['pages']} | identity {'reviewed' if source['identity_confirmed'] else 'unconfirmed'}"
        )
    for value in result.get("measurements", []):
        lines.append(
            f"PDF page {value.get('source', {}).get('page', '?')}: {value.get('category', '')} {value.get('value', value.get('thread', '?'))} {value.get('unit') or '(unit unknown)'} (qty {value.get('quantity', 1)})"
        )
    for name, detail in result.get("comparison", {}).get("results", {}).items():
        lines.append(f"DXF {name}: {detail['status']}")
        for section, label in (
            ("matched", "Matched"),
            ("pending_review", "Possible match"),
            ("missing_from_part", "Missing from PDF"),
        ):
            for kind, rows in detail[section].items():
                for row in rows:
                    value = row.get("display_key", row.get("key", []))
                    lines.append(
                        f"  {label}: {' '.join(str(v) for v in value if v is not None)} (qty {row.get('count', 1)})"
                    )
    if result.get("note"):
        lines.append(result["note"])
    return "\n".join(lines)
