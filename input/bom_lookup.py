"""Read engineering BOM rows and find candidate reference PDFs by filename."""

import os
from copy import deepcopy
from functools import lru_cache
import re
from pathlib import Path

from comparison.pdf_choices import is_excluded_part, pdf_priority
from input.pdf_catalogue import PdfCatalogue, check_search_cancel
from input.bom_tables import _compact
from input.pdf_open import reading_pdf

DEFAULT_SEARCH_ROOTS = (
    r"\\Synology_NAS\Engineering\Phil's Files\PDF Files",
    r"\\Synology_NAS\Engineering\Master File",
)


def read_bom_rows(pdf_path):
    """Locate searchable BOM columns by their headings, for the selected project."""
    from input.bom_tables import extract_bom_rows
    from input.bom_sources import bundle_sources
    from input.pdf_dimensions import file_digest

    sources = bundle_sources(pdf_path)
    if sources:
        file_digest(pdf_path)
        rows = []
        for source in sources:
            with reading_pdf(source["path"]) as document:
                if document.needs_pass:
                    raise ValueError(
                        f"BOM requires a password: {source['path']}"
                    )
                try:
                    source_rows = extract_bom_rows(document)
                except ValueError as error:
                    raise ValueError(
                        f"{Path(source['path']).name}: {error}"
                    ) from error
            for row in source_rows:
                row["bom_source"] = {
                    "path": source["path"],
                    "sha256": source["sha256"],
                    "page": row["page"],
                }
                row["page"] += source["start_page"] - 1
            rows.extend(source_rows)
        file_digest(pdf_path)
        return rows
    with reading_pdf(pdf_path) as document:
        if document.needs_pass:
            raise ValueError("Actual BOM PDF requires a password")
        return extract_bom_rows(document)


def _plain_windows_path(path):
    text = str(path)
    prefix = "\\\\?\\"
    if text.upper().startswith(prefix + "UNC\\"):
        return "\\\\" + text[8:]
    if (
        text.startswith(prefix)
        and len(text) >= 7
        and text[4].isalpha()
        and text[5:7] == ":\\"
    ):
        return text[4:]
    return text


def _extended_windows_path(path):
    if os.name != "nt":
        return path
    text = os.path.abspath(path)
    prefix = "\\\\?\\"
    if text.startswith(prefix):
        return text
    return prefix + ("UNC\\" + text[2:] if text.startswith("\\\\") else text)


def index_pdfs(roots, *, progress=None, cancel=None, root_reports=None):
    """Return PDF paths below all readable roots, without opening the PDFs."""
    files = []
    errors = []
    seen = set()
    completed_roots = []

    def covered(path):
        if not completed_roots:
            return None
        key = os.path.normcase(os.path.abspath(path))
        return next(
            (
                previous
                for parent, previous in completed_roots
                if key == parent
                or key.startswith(parent.rstrip(os.sep) + os.sep)
            ),
            None,
        )

    next_progress = 1000
    for root in roots:
        if cancel is not None and cancel.is_set():
            break
        root = Path(root)
        report = {
            "path": str(root),
            "pdfs_seen": 0,
            "new_pdfs": 0,
            "status": "searched",
        }
        if root_reports is not None:
            root_reports.append(report)
        previous = covered(root)
        if previous is not None:
            report["covered_by"] = previous
            continue
        error_start = len(errors)
        try:
            readable = Path(_extended_windows_path(root)).is_dir()
        except OSError as error:
            report["status"] = "unavailable"
            errors.append(f"Cannot read folder {root}: {error}")
            continue
        if not readable:
            report["status"] = "unavailable"
            errors.append(f"Cannot read folder: {root}")
            continue

        def on_error(error):
            errors.append(str(error))

        if progress is not None:
            progress(len(files), str(root))
        for folder, directories, filenames in os.walk(
            _extended_windows_path(root), onerror=on_error
        ):
            if cancel is not None and cancel.is_set():
                report["status"] = "cancelled"
                break
            if os.name == "nt":
                folder = _plain_windows_path(folder)
                if not root.is_absolute():
                    folder = os.path.join(
                        root, os.path.relpath(folder, os.path.abspath(root))
                    )
            directories[:] = sorted(
                (
                    name
                    for name in directories
                    if not completed_roots
                    or covered(Path(folder) / name) is None
                ),
                key=str.casefold,
            )
            for filename in filenames:
                if cancel is not None and cancel.is_set():
                    report["status"] = "cancelled"
                    break
                if not filename.lower().endswith(".pdf"):
                    continue
                report["pdfs_seen"] += 1
                path = Path(folder) / filename
                if (
                    os.name == "nt"
                    and len(os.path.abspath(path).encode("utf-16-le")) >= 520
                ):
                    path = Path(_extended_windows_path(path))
                key = str(path).casefold()
                if key in seen:
                    continue
                seen.add(key)
                files.append(path)
                report["new_pdfs"] += 1
            if progress is not None and len(files) >= next_progress:
                progress(len(files), str(root))
                next_progress = len(files) + 1000
        if cancel is not None and cancel.is_set():
            report["status"] = "cancelled"
        if report["status"] != "cancelled" and len(errors) > error_start:
            report["status"] = "partial"
        if report["status"] == "searched":
            completed_roots.append(
                (os.path.normcase(os.path.abspath(root)), str(root))
            )
        if progress is not None:
            progress(len(files), str(root))
    return files, errors


def is_stock_number(value):
    """Internal stock numbers (W12345, W-123, 73-154-221) stay on this computer
    and never identify a supplier drawing by file name."""
    return bool(re.match(r'^(?:W[ -]*\d|73[ -]+\d)', str(value).strip(), re.I))


def _manufacturer_parts(value):
    parts = re.split(r"\s+[-\u2013\u2014]\s+|\s*:\s*", value, maxsplit=1)
    if len(parts) == 2:
        return tuple(part.strip() for part in parts)
    words = value.strip().split()
    model_start = next(
        (i for i, word in enumerate(words) if re.search(r"\d", word)), None
    )
    if model_start is not None:
        return " ".join(words[:model_start]), " ".join(words[model_start:])
    return value.strip(), ""


def _brand_names(brand):
    """Common vendor spellings; aliases do not establish a component variant."""
    names = [brand] if brand else []
    aliases = {
        "PHOENIXCONTACT": ("PHOENIX",),
        "ELECTROSWITCH": ("ELECTROSWITCH", "ELECTRO SWITCH"),
        "CUTLERHAMMER": ("CUTLER HAMMER", "EATON"),
        "EATON": ("CUTLER HAMMER",),
        "GENERALELECTRIC": ("GE",),
        "BUSSMAN": ("BUSSMANN", "BUSS"),
        "BUSSMMAN": ("BUSSMANN", "BUSS"),
        "BUSSMANN": ("BUSSMAN", "BUSS"),
        "PHOENXCONTACT": ("PHOENIX CONTACT", "PHOENIX"),
        "POTTERBRUMFIELD": ("POTTER", "TYCO"),
        "POTTERBRUMFIELDTYCO": ("POTTER", "TYCO"),
        "SCHWEITZERENGLAB": ("SEL",),
        "RTKINSTRUMENTS": ("RTK",),
        "FRANKLINELECTRICREVG": ("FRANKLIN", "INCON"),
        "FRANKLINELECTRIC": ("INCON",),
        "RSPRO": ("RS PRO", "RS"),
    }
    names.extend(aliases.get(_compact(brand), ()))
    return list(dict.fromkeys(names))


def supplier_identities(value):
    """Keep the ordered supplier code alongside a known manufacturer alias."""
    from input.part_pdf_sources import SUPPLIER_ALIASES

    original = _manufacturer_parts(value)
    alias = SUPPLIER_ALIASES.get(tuple(_compact(v) for v in original))
    return [original, alias] if alias else [original]


def _main_model(model):
    """Separate an ordered model from engraving/options written after it."""
    return re.split(
        r"\s+(?:W/|WITH\b|ENGRAVING\b)|/W\b", model, maxsplit=1, flags=re.I
    )[0].strip()


def _description_models(row):
    """Recover explicit type codes, not shared device words or ratings."""
    text = row.get("description", "").upper()
    codes = re.findall(
        r"\b[A-Z]+(?:[-/][A-Z]+)*[- ]?\d+[A-Z0-9]*(?:[-/]\s*[A-Z0-9]+)*\b",
        text,
    )
    codes += re.findall(r"\b[A-Z]{1,5}/[A-Z]{2,5}\b", text)
    ignored = {"AC/DC", "NO/NC", "N/C", "N/O"}
    return list(
        dict.fromkeys(
            c
            for c in codes
            if c not in ignored
            and not re.match(r"^(?:AT|OF|FOR|ONE|CARD|QTY|SET|INPUTS?)\s", c)
        )
    )


def _internal_family(part):
    """An internal component suffix may share a base assembly drawing."""
    if "W" not in part.upper() and re.fullmatch(
        r"\d{2,3}-\d{3}-\d{3}-\d{3}", part
    ):
        return part.rsplit("-", 1)[0]
    return ""


@lru_cache(maxsize=4096)
def _text_pattern(value):
    """Match a whole identifier while allowing filename punctuation to vary."""
    pieces = re.findall(r"[A-Z]+|[0-9]+", value.upper())
    if not pieces:
        return None
    # The first character leads so re can skip straight to it; a leading
    # lookbehind is tried at every position, ~15x slower over cached PDF text.
    first, rest = pieces[0][0], pieces[0][1:]
    return re.compile(
        first
        + r"(?<![A-Z0-9].)"
        + r"[^A-Z0-9]*".join([rest, *pieces[1:]])
        + r"(?![A-Z0-9])"
    )


@lru_cache(maxsize=4096)
def _type_pattern(value):
    """A short type must not identify a longer hyphenated model variant."""
    pattern = _text_pattern(value)
    return (
        re.compile(pattern.pattern + r"(?![-/][A-Z0-9])") if pattern else None
    )


def _model_fallbacks(model):
    """Return conservative shortened model keys for review-only suggestions."""
    tokens = re.findall(r"[A-Z0-9]+", model.upper())
    suffix = (
        tokens[-1]
        if len(tokens) >= 2 and len(tokens[-1]) >= 4 and tokens[-1].isdigit()
        else None
    )
    first = tokens[0] if tokens else ""
    family_match = re.match(r"^([A-Z]*\d{4,})(?:[A-Z]|$)", first)
    family = family_match.group(1) if family_match else None
    if family == first and len(tokens) == 1:
        family = None
    if family is None and re.fullmatch(r"[A-Z]+\d{3,}[A-Z]{2,}", first):
        # "MRL125DLB": catalogues print the base "MRL125DL"; the last letter
        # is usually an ordered option such as colour (B = blue).
        family = first[:-1]
    return suffix, family


def _lookup_keywords(row):
    """Specific device terms, avoiding broad words such as ground or circuit.

    These establish a possible type of part, never its manufacturer or variant.
    Short alphabetic BOM codes are useful search terms (HMI, PLC, MSM), but
    vendor-number rows follow the manufacturer lookup rule instead.
    """
    part = row.get("part_number", "").strip().upper()
    description = row.get("description", "").upper()
    terms = []
    if "W" not in part and re.fullmatch(r"[A-Z]{3,12}", part):
        terms.append(part)
    categories = (
        ("HMI", "HUMAN MACHINE INTERFACE", "OPERATOR INTERFACE"),
        ("PLC", "PROGRAMMABLE LOGIC CONTROLLER"),
        ("RTU", "REMOTE TERMINAL UNIT"),
        ("POWER SUPPLY",),
        (
            "PILOT LIGHT",
            "INDICATOR LIGHT",
            "PILOT LIGHTS",
            "LED LAMP",
            "INDICATION LAMP",
        ),
        ("CONTROL SWITCH",),
        ("SELECTOR SWITCH",),
        ("PUSH BUTTON", "PUSHBUTTON"),
        ("TERMINAL BLOCK",),
        ("THERMOSTAT",),
        ("TEST SWITCH", "TEST SWITCHES"),
        ("STRIP HEATER", "HEATER UNIT", "HEATER"),
        ("ANNUNCIATOR",),
        ("TOGGLE", "TOGGLE SWITCH", "TOGGLE SWITCHES"),
        ("COUNTER", "COUNTERS"),
        ("SOCKET", "SOCKETS"),
        ("T HANDLE", "T-HANDLE", "QUARTER TURN", "1/4 TURN", "0.25 TURN"),
        ("RELAY", "RELAYS"),
        ("CONTACTOR", "CONTACTORS"),
        ("FUSE", "FUSES"),
        ("BULB", "BULBS"),
        ("MINI CIRCUIT BREAKER", "MINIATURE CIRCUIT BREAKER", "MCB"),
    )
    keyword_source = description + (" " + part if "W" not in part else "")
    for aliases in categories:
        # MCB-10/MCB-01 are ABB pushbutton contact types, not circuit breakers.
        triggers = aliases[:-1] if aliases[-1] == "MCB" else aliases
        if any(_text_pattern(term).search(keyword_source) for term in triggers):
            terms.extend(aliases)
    return list(dict.fromkeys(terms))


def candidate_matches(
    row,
    pdf_paths,
    *,
    limit=None,
    cancel=None,
    include_excluded=False,
    include_family_references=False,
):
    """Suggest PDFs; every result still requires human identity review."""
    if not include_excluded and is_excluded_part(row):
        return []
    check_search_cancel(cancel)
    catalogue = (
        pdf_paths
        if isinstance(pdf_paths, PdfCatalogue)
        else PdfCatalogue(pdf_paths, cancel=cancel)
    )
    lookup_key = tuple(
        row.get(key, "")
        for key in ("part_number", "manufacturer_info", "description")
    ) + (include_family_references,)
    if lookup_key in catalogue.candidate_matches:
        return deepcopy(catalogue.candidate_matches[lookup_key][:limit])
    part = row["part_number"].strip()
    manufacturer = row.get("manufacturer_info", "")
    brand, model = _manufacturer_parts(manufacturer)
    brand_patterns = [_text_pattern(name) for name in _brand_names(brand)]
    model_pattern = _type_pattern(model) if len(_compact(model)) >= 5 else None
    base_model = _main_model(model)
    base_pattern = (
        _type_pattern(base_model)
        if base_model != model and len(_compact(base_model)) >= 4
        else None
    )
    type_patterns = [
        (code, _type_pattern(code)) for code in _description_models(row)
    ]
    internal_family = _internal_family(part)
    internal_pattern = (
        _text_pattern(internal_family) if internal_family else None
    )
    suffix, family = _model_fallbacks(model)
    suffix_pattern = _text_pattern(suffix) if suffix else None
    family_pattern = _text_pattern(family) if family else None
    # "Vulcan OS14.pdf" names the OS14 series that OS1408-400B belongs to.
    series_match = re.match(r"([A-Z]{2,}\d{2})\d{2,}", _compact(model))
    series = series_match.group(1) if series_match else None
    # The series must stand alone: "AF09-30-01-123" is another variant, not the AF09 series.
    series_pattern = (
        re.compile(_text_pattern(series).pattern + r"(?![-/.]?[0-9])") if series else None
    )
    part_pattern = (
        _text_pattern(part)
        if len(_compact(part)) >= 4
        and sum(char.isdigit() for char in part) >= 2
        else None
    )
    keyword_patterns = [
        (term, _text_pattern(term)) for term in _lookup_keywords(row)
    ]
    reference_words = set(
        re.findall(r"[A-Z]{3,}", row.get("description", "").upper())
    ) - {
        "THE",
        "AND",
        "FOR",
        "WITH",
        "TYPE",
        "POLE",
        "POLES",
        "VOLT",
        "VOLTS",
        "AMP",
        "AMPS",
        "VAC",
        "VDC",
        "COLOR",
        "COLOUR",
        "GREY",
        "GRAY",
        "BLACK",
        "WHITE",
        "RED",
        "BLUE",
        "GREEN",
        "SIZE",
        "LONG",
        "WIDE",
        "HIGH",
        "RATED",
    }
    folder_brands = {}
    folder_parts = {}
    name_keys = tuple(
        dict.fromkeys(
            key
            for value in (
                part if part_pattern else "",
                model if model_pattern else "",
                base_model if base_pattern else "",
                suffix or "",
                family or "",
                series or "",
                internal_family or "",
                *(code for code, _ in type_patterns),
                *(term for term, _ in keyword_patterns),
                *(
                    _brand_names(brand)
                    if include_family_references and reference_words
                    else []
                ),
            )
            if (key := _compact(value))
        )
    )

    def part_in_folder(folder_text):
        if folder_text not in folder_parts:
            folder_parts[folder_text] = bool(
                part_pattern and part_pattern.search(folder_text)
            )
        return folder_parts[folder_text]

    def has_brand(name, folder_text):
        if any(pattern.search(name) for pattern in brand_patterns):
            return True
        if folder_text not in folder_brands:
            folder_brands[folder_text] = any(
                pattern.search(folder_text) for pattern in brand_patterns
            )
        return folder_brands[folder_text]

    scored = []
    records = catalogue.matching_records(name_keys, part_pattern, cancel=cancel)
    for index, record in enumerate(records):
        if index % 256 == 0:
            check_search_cancel(cancel)
        name = record.name
        score = 0
        reason = ""
        lookup_kind = ""
        matched_terms = []
        if part_pattern and part_pattern.search(name):
            score, reason = 110, "PEC number in filename"
        elif model_pattern and model_pattern.search(name):
            branded = has_brand(name, record.folder_text)
            score = 100 if branded else 85
            reason = (
                "Full manufacturer model"
                if branded
                else "Full model; check brand"
            )
        elif (
            suffix_pattern
            and suffix_pattern.search(name)
            and has_brand(name, record.folder_text)
        ):
            score, reason = 70, "Short model; check variant"
            lookup_kind, matched_terms = "model_family", [suffix]
        elif (
            family_pattern
            and family_pattern.search(name)
            and has_brand(name, record.folder_text)
        ):
            score, reason = 40, "Model family; check variant"
            lookup_kind, matched_terms = "model_family", [family]
        elif (
            series_pattern
            and series_pattern.search(name)
            and has_brand(name, record.folder_text)
        ):
            score, reason = 40, "Model series in filename; check variant"
            lookup_kind, matched_terms = "model_family", [series]
        elif base_pattern and base_pattern.search(name):
            score, reason = (
                80 if has_brand(name, record.folder_text) else 60,
                "Base manufacturer model; check ordered options",
            )
            lookup_kind, matched_terms = "type_model", [base_model]
        elif part_in_folder(record.folder_text):
            score, reason = (
                75,
                f"Internal number {part} in folder; check PDF model",
            )
            lookup_kind, matched_terms = "folder", [part]
        else:
            type_terms = [
                code for code, pattern in type_patterns if pattern.search(name)
            ]
            matched_terms = [
                term
                for term, pattern in keyword_patterns
                if pattern.search(name)
            ]
            if type_terms:
                score = 80 if has_brand(name, record.folder_text) else 60
                reason = (
                    "BOM type: "
                    + ", ".join(type_terms)
                    + "; check supplier number and variant"
                )
                lookup_kind, matched_terms = "type_model", type_terms
            elif internal_pattern and internal_pattern.search(name):
                score, reason = (
                    55,
                    f"Shared drawing number {internal_family}; check component suffix {part}",
                )
                lookup_kind, matched_terms = "drawing_family", [internal_family]
            elif matched_terms:
                score = 50 if has_brand(name, record.folder_text) else 30
                reason = (
                    "Keyword: "
                    + ", ".join(matched_terms)
                    + "; check manufacturer and model"
                )
                lookup_kind = "keyword"
        if score:
            match = {"path": record.text, "score": score, "reason": reason}
            if lookup_kind:
                match.update(
                    lookup_kind=lookup_kind, matched_terms=matched_terms
                )
            if lookup_kind == "type_model" and has_brand(
                name, record.folder_text
            ):
                match["comparison_eligible"] = True
            scored.append(match)
        elif (
            include_family_references
            and brand_patterns
            and has_brand(name, record.folder_text)
        ):
            terms = [
                term
                for term in sorted(reference_words)
                if _text_pattern(term).search(name)
                or _text_pattern(term + "S").search(name)
            ]
            if terms:
                scored.append(
                    dict(
                        path=record.text,
                        score=20 + len(terms),
                        reason="Supplier/type reference; exact ordered variant needs review",
                        lookup_kind="model_family",
                        matched_terms=terms,
                        comparison_eligible=False,
                    )
                )
    check_search_cancel(cancel)
    aliases = supplier_identities(manufacturer)[1:]
    known = {c["path"]: c for c in scored} if aliases else {}
    for alias_brand, alias_model in aliases:
        for candidate in candidate_matches(
            dict(row, manufacturer_info=f"{alias_brand} - {alias_model}"),
            catalogue,
            cancel=cancel,
            include_excluded=include_excluded,
            include_family_references=include_family_references,
        ):
            previous = known.get(candidate["path"])
            if previous is None or candidate.get("score", 0) > previous.get(
                "score", 0
            ):
                candidate["supplier_alias"] = dict(
                    ordered=manufacturer,
                    manufacturer_info=f"{alias_brand} - {alias_model}",
                )
                known[candidate["path"]] = candidate
    if aliases:
        scored = list(known.values())
    scored.sort(key=pdf_priority)
    catalogue.candidate_matches[lookup_key] = scored
    return deepcopy(scored[:limit])


def find_bom_pdfs(bom_path, roots, *, progress=None, cancel=None):
    """Read the BOM and return its rows with candidate PDF paths."""
    rows = [row for row in read_bom_rows(bom_path) if not is_excluded_part(row)]
    pdf_paths, errors = index_pdfs(roots, progress=progress, cancel=cancel)
    if cancel is not None and cancel.is_set():
        return [], errors, len(pdf_paths)
    catalogue = PdfCatalogue(pdf_paths, cancel=cancel)
    for row in rows:
        row["candidates"] = candidate_matches(row, catalogue, cancel=cancel)
    return rows, errors, len(pdf_paths)
