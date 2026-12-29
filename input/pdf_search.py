"""Search relevant supplier drawings using native text and page evidence."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import sqlite3

import pymupdf

from comparison.pdf_choices import (
    is_excluded_part,
    pdf_priority,
)
from input.bom_lookup import (
    _brand_names,
    _compact,
    _description_models,
    _internal_family,
    _lookup_keywords,
    _main_model,
    _model_fallbacks,
    _manufacturer_parts,
    _text_pattern,
    _type_pattern,
    supplier_identities,
)
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from pdf import check_pdf_diagnostics
from parsing.pdf_dimensions import declared_units, parse_annotation
from input.pdf_catalogue import PdfCatalogue
from input.pdf_open import reading_pdf

NATIVE_TEXT_CACHE_VERSION = 2


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise PdfExtractionCancelled('PDF text search canceled')


def _queries(items, include_excluded=False):
    queries = []
    for item in items:
        row = item['bom']
        if not include_excluded and is_excluded_part(row):
            continue
        identities = supplier_identities(row.get('manufacturer_info', ''))
        brand, model = identities[0]
        brands = [
            _text_pattern(name)
            for name in dict.fromkeys(
                name for brand, _ in identities for name in _brand_names(brand)
            )
        ]
        keys = []
        part = row['part_number']
        if len(_compact(part)) >= 4 and sum(c.isdigit() for c in part) >= 2:
            keys.append((part, _text_pattern(part), 'internal'))
        if len(_compact(model)) >= 4:
            keys.append((model, _type_pattern(model), 'supplier'))
        for _, alias in identities[1:]:
            keys.append((alias, _type_pattern(alias), 'supplier'))
        base = _main_model(model)
        types = _description_models(row) + ([base] if base != model else [])
        # A catalogue prints the family ("MRL125DL", "OS1408"), not the ordered
        # variant; a lettered family is specific enough to find, never approve.
        family = _model_fallbacks(model)[1]
        if family and re.search(r'[A-Z]', family) and len(_compact(family)) >= 5:
            types.append(family)
        for code in dict.fromkeys(types):
            if len(_compact(code)) >= 3 and code != model:
                keys.append((code, _type_pattern(code), 'type'))
        if keys:
            queries.append((item, brands, keys))
    return queries


def cached_identifier_paths(
    items,
    paths,
    cache_path,
    *,
    cancel=None,
    progress=None,
    report=None,
    include_family_references=False,
    cached_files=None,
):
    """Search the whole text cache for leads, without opening every library PDF.

    Callers must revalidate these files against their current bytes. Cached text
    never establishes identity, availability, or approval.
    """
    import os

    if not Path(cache_path).is_file():
        return []
    queries = _queries(items, include_excluded=True)
    keys, anchor_groups = {}, set()
    for _, brands, identifiers in queries:
        for identifier, pattern, kind in identifiers:
            seed = _compact(identifier)
            if len(seed) >= 4:
                keys.setdefault(seed, []).append((pattern, kind, brands))
                anchor_groups.add(
                    tuple(
                        sorted(
                            set(
                                re.findall(r'[A-Z]+|[0-9]+', identifier.upper())
                            ),
                            key=len,
                            reverse=True,
                        )
                    )
                )
    if include_family_references:
        for item in items:
            brand, _ = _manufacturer_parts(
                item['bom'].get('manufacturer_info', '')
            )
            brands = [_text_pattern(name) for name in _brand_names(brand)]
            if brands:
                for term in _lookup_keywords(item['bom']):
                    if len(_compact(term)) >= 4:
                        keys.setdefault(_compact(term), []).append(
                            (_text_pattern(term), 'family', brands)
                        )
                        anchor_groups.add(
                            tuple(
                                sorted(
                                    set(
                                        re.findall(
                                            r'[A-Z]+|[0-9]+', term.upper()
                                        )
                                    ),
                                    key=len,
                                    reverse=True,
                                )
                            )
                        )
    if not keys:
        return []
    allowed = {os.path.normcase(os.path.abspath(p)): p for p in paths}
    found = []
    count = 0
    _cancelled(cancel)
    # Read-only mode sees committed WAL entries; a busy writer must not turn a
    # cache lead into an incomplete or stale approved result.
    with sqlite3.connect(
        Path(cache_path).resolve().as_uri() + '?mode=ro', uri=True, timeout=0.1
    ) as cache:
        # A whole identifier requires every letter/number group before parsing.
        prefilter = cached_files is None and len(anchor_groups) <= 500
        for path, size, modified in cache.execute(
            'SELECT path,size,modified FROM pdf_text'
        ):
            _cancelled(cancel)
            count += 1
            if count % 500 == 0 and progress:
                progress(
                    f'Searching all cached PDF text: {count} documents checked'
                )
            key = os.path.normcase(os.path.abspath(path))
            if key not in allowed:
                continue
            saved = cache.execute(
                'SELECT pages FROM pdf_text WHERE path=?', (path,)
            ).fetchone()
            if saved is None:
                continue
            raw = saved[0]
            if prefilter and isinstance(raw, str):
                upper = (
                    re.sub(
                        r'\\u([0-9a-fA-F]{4})',
                        lambda m: chr(int(m[1], 16)),
                        raw,
                    ).upper()
                    if r'\u' in raw
                    else raw.upper()
                )
                if not any(
                    all(piece in upper for piece in group)
                    for group in anchor_groups
                ):
                    continue
            try:
                payload = json.loads(raw)
                pages = (
                    payload.get('pages')
                    if isinstance(payload, dict)
                    else payload
                )
                if not isinstance(pages, list) or not all(
                    isinstance(p, str) for p in pages
                ):
                    continue
            except (ValueError, TypeError):
                continue
            if (
                cached_files is not None
                and isinstance(payload, dict)
                and payload.get('version') == NATIVE_TEXT_CACHE_VERSION
            ):
                cached_files[str(allowed[key])] = (size, modified)
            if _project_document(Path(path), pages):
                continue
            text = '\n'.join(pages).upper()
            compact = _compact(text)
            # Test every seed: one alternation regex skips a part number that
            # sits inside or across another row's, losing that row's PDF.
            if any(
                pattern.search(text)
                and (
                    kind == 'internal'
                    or not brands
                    or any(b.search(text) for b in brands)
                )
                for seed, rows in keys.items()
                if seed in compact
                for pattern, kind, brands in rows
            ):
                found.append(allowed[key])
    if report is not None:
        report.update(
            cached_documents_checked=count, cached_identifier_leads=len(found)
        )
    return found


def relevant_text_paths(items, paths, *, cancel=None, include_excluded=False):
    """Prioritize supplier PDFs before searching the remaining library files.

    Match all filenames first. Native text then checks candidate files, shared
    internal drawing families, supplier-titled PDFs/catalogs, and supplier folders.
    No arbitrary prefix of a supplier stock number is used as a model identity.
    """
    known = {
        c['path']
        for i in items
        if include_excluded or not is_excluded_part(i['bom'])
        for c in i['candidates']
    }
    brand_ids = {}
    for item in items:
        if not include_excluded and is_excluded_part(item['bom']):
            continue
        brand, _ = _manufacturer_parts(item['bom'].get('manufacturer_info', ''))
        for name in _brand_names(brand):
            brand_ids[name] = _compact(brand)
    brand_patterns = [_text_pattern(name) for name in brand_ids]
    family_values = (
        f
        for i in items
        if (include_excluded or not is_excluded_part(i['bom']))
        and (f := _internal_family(i['bom']['part_number']))
    )
    families = [_text_pattern(f) for f in dict.fromkeys(family_values)]
    document_type = re.compile(
        r'\b(?:catalog(?:ue)?|manual|guide|data\s*sheet|spec\s*sheet|mounting|dimensions?|components)\b',
        re.I,
    )
    mounting_title = re.compile(
        r'\b(?:mounting|drilling|dimensional|dimensions?|cutouts?)\b', re.I
    )
    # A mixed supplier library often includes files named only by document ID.
    # Recognize such folders from multiple BOM vendors' titled PDFs, then read
    # their unnamed siblings too. Folder membership never approves a part.
    suppliers_by_folder = {}
    catalogue = (
        paths
        if isinstance(paths, PdfCatalogue)
        else PdfCatalogue(paths, cancel=cancel)
    )
    supplier_titles = set()
    supplier_records = catalogue.matching_records(
        tuple(_compact(name) for name in brand_ids), None, cancel=cancel
    )
    for index, record in enumerate(supplier_records):
        if index % 256 == 0:
            _cancelled(cancel)
        for pattern, vendor in zip(brand_patterns, brand_ids.values()):
            if pattern.match(record.name):
                suppliers_by_folder.setdefault(record.folder, set()).add(vendor)
                supplier_titles.add(record.text)
            elif pattern.search(record.name) and document_type.search(
                record.name
            ):
                supplier_titles.add(record.text)
    supplier_libraries = {
        folder
        for folder, vendors in suppliers_by_folder.items()
        if len(vendors) >= 2
    }
    selected = []
    folder_matches = {}
    for index, record in enumerate(catalogue.records):
        if index % 256 == 0:
            _cancelled(cancel)
        name = record.name
        if record.folder not in folder_matches:
            folder_matches[record.folder] = any(
                pattern.match(parent.name.upper())
                for parent in (record.folder, *record.folder.parents)
                for pattern in brand_patterns
            )
        supplier_folder = folder_matches[record.folder]
        if (
            record.text in known
            or mounting_title.search(name.replace('_', ' '))
            or record.text in supplier_titles
            or supplier_folder
            or record.folder in supplier_libraries
            or any(pattern.search(name) for pattern in families)
        ):
            selected.append(record.path)
    _cancelled(cancel)
    return selected


def _read_pages(
    path,
    cache,
    cancel,
    cache_errors,
    *,
    source_digest=None,
    reference_only=False,
    warnings=None,
    raster_pages=None,
):
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    stat = path.stat()
    saved = None
    try:
        saved = cache.execute(
            'SELECT pages, sha256 FROM pdf_text WHERE path=? AND size=? AND modified=?',
            (str(path), stat.st_size, stat.st_mtime_ns),
        ).fetchone()
    except sqlite3.DatabaseError as error:
        if str(error) not in cache_errors:
            cache_errors.append(str(error))
    pages = None
    image_pages = None
    diagnostics = []

    def check(location):
        try:
            check_pdf_diagnostics(location)
        except ValueError as error:
            if not reference_only:
                raise
            diagnostics.append(str(error))

    if saved and (source_digest is None or saved[1] == source_digest):
        try:
            payload = json.loads(saved[0])
            stored_images = (
                payload.get('raster_pages')
                if isinstance(payload, dict)
                else None
            )
            if isinstance(stored_images, list) and all(
                type(number) is int and number > 0 for number in stored_images
            ):
                image_pages = stored_images
            pages = (
                payload.get('pages')
                if isinstance(payload, dict)
                and payload.get('version') == NATIVE_TEXT_CACHE_VERSION
                and (reference_only or not payload.get('reference_warnings'))
                else None
            )
            if not isinstance(pages, list) or any(
                not isinstance(t, str) for t in pages
            ):
                pages = None
            elif payload.get('reference_warnings'):
                stored = payload['reference_warnings']
                if not isinstance(stored, list) or not all(
                    isinstance(v, str) for v in stored
                ):
                    pages = None
                else:
                    diagnostics.extend(stored)
        except ValueError:
            pass
    hit = pages is not None
    if pages is None:
        pymupdf.TOOLS.mupdf_warnings()
        with reading_pdf(path) as doc:
            if doc.needs_pass:
                raise ValueError('PDF requires a password')
            if doc.is_repaired:
                if not reference_only:
                    raise ValueError(
                        'PDF required repair; needs review before using extracted text'
                    )
                diagnostics.append(
                    'PDF required repair; reference only, needs review'
                )
            check('open')
            pages = []
            image_pages = []
            for number, page in enumerate(doc, 1):
                _cancelled(cancel)
                text = page.get_text()
                check(f'page {number}')
                pages.append(text)
                if page.get_image_info():
                    image_pages.append(number)
    metadata_missing = raster_pages is not None and image_pages is None
    if metadata_missing:
        with reading_pdf(path) as document:
            image_pages = []
            for number, page in enumerate(document, 1):
                _cancelled(cancel)
                if page.get_image_info():
                    image_pages.append(number)
    if raster_pages is not None:
        raster_pages.extend(image_pages or [])
    _cancelled(cancel)
    after = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('PDF changed while searching; search again')
    if not hit or metadata_missing:
        try:
            cache.execute(
                'INSERT OR REPLACE INTO pdf_text (path,size,modified,pages,sha256) VALUES (?,?,?,?,?)',
                (
                    str(path),
                    stat.st_size,
                    stat.st_mtime_ns,
                    json.dumps(
                        dict(
                            version=NATIVE_TEXT_CACHE_VERSION,
                            pages=pages,
                            raster_pages=image_pages or [],
                            **(
                                {'reference_warnings': diagnostics}
                                if diagnostics
                                else {}
                            ),
                        )
                    ),
                    source_digest,
                ),
            )
            # Release the cache write lock before any slow model OCR starts.
            cache.commit()
        except sqlite3.DatabaseError as error:
            if str(error) not in cache_errors:
                cache_errors.append(str(error))
            try:
                cache.execute('ROLLBACK')
            except sqlite3.DatabaseError:
                pass
    if warnings is not None:
        warnings.extend(diagnostics)
    return pages, hit


def _read_ahead(paths, look, workers=8):
    """Yield (path, future of look(path)) in order, a few files ahead.

    Hashing reads a whole file over the network and mostly waits, so several
    at once is faster than one at a time.
    """
    pool = ThreadPoolExecutor(workers)
    try:
        queue = deque()
        for path in paths:
            queue.append((path, pool.submit(look, path)))
            if len(queue) > workers:
                yield queue.popleft()
        yield from queue
    finally:
        pool.shutdown(cancel_futures=True)


def _open_text_cache(cache_path):
    errors = []
    cache_path = Path(cache_path)
    cache = None
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache = sqlite3.connect(cache_path, timeout=0.1)
        try:
            cache.execute('PRAGMA journal_mode=WAL')
        except sqlite3.DatabaseError:
            pass  # A busy existing cache can still use short per-file writes.
        cache.execute(
            'CREATE TABLE IF NOT EXISTS pdf_text (path TEXT PRIMARY KEY, size INTEGER, modified INTEGER, pages TEXT)'
        )
        cache.execute(
            'SELECT path, size, modified, pages FROM pdf_text LIMIT 0'
        )
        if 'sha256' not in {
            row[1] for row in cache.execute('PRAGMA table_info(pdf_text)')
        }:
            cache.execute('ALTER TABLE pdf_text ADD COLUMN sha256 TEXT')
    except (sqlite3.DatabaseError, OSError) as error:
        if cache is not None:
            cache.close()
        if getattr(error, 'sqlite_errorcode', 0) & 255 in {
            sqlite3.SQLITE_BUSY,
            sqlite3.SQLITE_LOCKED,
        }:
            try:
                cache = sqlite3.connect(
                    cache_path.resolve().as_uri() + '?mode=ro',
                    uri=True,
                    timeout=0.1,
                )
                return cache, [
                    f'PDF text cache unavailable for writes; stored text remains reusable: {error}'
                ]
            except sqlite3.DatabaseError:
                pass
        errors.append(
            f'PDF text cache unavailable; reading without cached data: {error}'
        )
        cache = sqlite3.connect(':memory:')
        cache.execute(
            'CREATE TABLE pdf_text (path TEXT PRIMARY KEY, size INTEGER, modified INTEGER, pages TEXT, sha256 TEXT)'
        )
    return cache, errors


def _document_headings(pages):
    return '\n'.join(
        re.split(
            r'^\s*(?:TABLE\s+OF\s+)?CONTENTS\b',
            text,
            maxsplit=1,
            flags=re.I | re.M,
        )[0]
        for text in pages[:3]
    )


def _project_document(path, pages):
    project = re.compile(
        r'\b(?:BOM|BILL\s+(?:OF\s+)?MATERIALS?|'
        r'MATERIALS?\s+(?:LIST|RELEASE)|LIST\s+OF\s+MATERIALS?|'
        r'INVENTORY|STOCK\s+(?:LIST|REPORT)|INVOICE|PURCHASE\s+ORDER|GIS\s+SPEC(?:IFICATION)?S?|'
        r'NAMEPLATE\s+(?:LEGEND|SCHEDULE)|PANEL\s+(?:LAYOUT|ARRANGEMENT)|'
        r'AS\s+BUILT|PROJECT|LCC|REDMARK(?:ED|S)?|'
        r'(?:COMBINED|CONSOLIDATED|CUSTOMER)\s+COMMENTS)\b|\bMATERIALS?$',
        re.I,
    )
    name = re.sub(r'[_-]+', ' ', path.stem)
    title = _document_headings(pages)
    manual = re.search(
        r'\b(?:MANUAL|INSTALLATION|INSTRUCTIONS?|GUIDE)\b',
        name + '\n' + title,
        re.I,
    )
    electrical = re.compile(
        r'\b(?:GENERAL\s+ARRANGEMENT|SCHEMATIC|WIRING\s+DIAGRAM|ELEMENTARY\s+DIAGRAM)\b',
        re.I,
    )
    project_title = re.compile(
        r'^\s*(?:ENGINEERING\s+|SUMMARIZED\s+|STOCK\s+)?'
        r'(?:BOM|BILL\s+(?:OF\s+)?MATERIALS?|LIST\s+OF\s+MATERIALS?|'
        r'MATERIALS?\s+(?:LIST|RELEASE)|INVENTORY|STOCK\s+(?:LIST|REPORT)|INVOICE|PURCHASE\s+ORDER|'
        r'NAME\s*PLATE\s+(?:LEGEND|SCHEDULE)|'
        r'PANEL\s+(?:LAYOUT|ARRANGEMENT)|AS\s+BUILT)\b',
        re.I | re.M,
    )
    return bool(
        project.search(name)
        or project_title.search(title)
        or (
            not manual
            and (
                electrical.search(name)
                or re.search(r'^\s*GENERAL\s+ARRANGEMENT\b', title, re.I | re.M)
            )
        )
    )


def _inch_mm_twin(value, following):
    """'1.46' over '(37.1)', or '1.00 (25.4)': a unitless value that converts
    to its printed twin is inch, with the twin in mm."""
    twins = [(value.get('alternate') or {}).get('value')] + [
        (parse_annotation(line) or {}).get('value')
        for line in following
        if re.fullmatch(r'\(\s*\d*\.?\d+\s*\)', line.strip())
    ]
    printed = re.search(r'\.(\d+)', str(value.get('display_value') or ''))
    if not printed:  # whole numbers are too coarse to prove a conversion
        return False
    step = 0.5 * 10 ** -len(printed[1]) * 25.4 + 0.05
    return any(
        twin is not None and abs(value['value'] * 25.4 - twin) <= step
        for twin in twins
    )


MOUNTING_PURPOSE = re.compile(
    r'\b(?:CUT\s*[- ]?\s*OUTS?|MOUNTING|DRILLING|DIMENSION(?:S|AL)?|HOLE\s+PATTERN)\b',
    re.I,
)


# A size on a line of its own, however a drawing dresses it. Spaces may be
# non-breaking, and a comma takes at most two digits so 1,000 is a count.
_GAP = r'[^\S\n]*'
_SIZE = r'(?:\d*\.\d+|\d+,\d{1,2}(?!\d))'
BARE_DECIMAL = re.compile(
    # Each gap follows a required token. Two optional gaps side by side would
    # backtrack for minutes on a long run of spaces.
    rf'^{_GAP}(?:\d+X{_GAP})?(?:\({_GAP})?(?:[RØø⌀]{_GAP})?{_SIZE}{_GAP}'
    rf"""(?:(?:["”″]|''|(?:IN|INCH|INCHES|MM|DIA)\b\.?){_GAP})?"""
    rf'(?:(?:±{_GAP}{_SIZE}|\[{_GAP}{_SIZE}{_GAP}\]){_GAP})?(?:\){_GAP})?$',
    re.M | re.I,
)


def _mounting_heading(line):
    return bool(MOUNTING_PURPOSE.search(line)) and not re.sub(
        r'\b(?:PANEL|RECOMMENDED|DRAWING|TEMPLATE)\b|[\s:.-]',
        '',
        MOUNTING_PURPOSE.sub('', line),
        flags=re.I,
    )


def _has_artwork(page):
    """A drawing or picture, not just a border and title block."""
    area = abs(page.rect)
    return len(page.get_drawings()) >= 100 or any(
        abs(pymupdf.Rect(image['bbox'])) > area / 10
        for image in page.get_image_info()
    )


def mounting_drawing(path, pages, found):
    """True: shows mounting dimensions. False: clearly none. None: unsure.

    Data sheets often draw their numbers as lines, so a "Dimensions" heading
    over a drawing counts. Only used to choose between a part's PDFs.
    """
    from comparison.pdf_choices import mounting_document

    if found:
        return True
    headed = {
        number
        for number, text in enumerate(pages)
        if any(_mounting_heading(line.strip()) for line in text.splitlines())
    }
    if not headed and (
        not pages
        or not all(text.strip() for text in pages)
        or any(MOUNTING_PURPOSE.search(text) for text in pages)
        or mounting_document(str(path))
        # Bare decimals are how a plain drawing writes its sizes.
        or any(len(BARE_DECIMAL.findall(text)) >= 2 for text in pages)
    ):
        return None
    with reading_pdf(path) as document:
        if headed:
            return True if any(_has_artwork(document[n]) for n in headed) else None
        return None if any(map(_has_artwork, document)) else False


def read_mounting_drawing(path):
    """mounting_drawing for a PDF no search has inspected."""
    try:
        with reading_pdf(path) as document:
            pages = [page.get_text() for page in document]
        return mounting_drawing(
            Path(path), pages, dimensional_pages(Path(path), pages)[0]
        )
    except (OSError, ValueError, RuntimeError):
        return None


def dimensional_pages(path, pages):
    """Locate dimensional evidence, excluding recognizable project documents."""
    from comparison.pdf_choices import mounting_document

    # OCR evidence is kept separate and always requires review.
    if _project_document(path, pages):
        return [], 'Project, BOM, layout or electrical drawing'
    purpose = MOUNTING_PURPOSE
    found = []
    for number, text in enumerate(pages, 1):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        unit = declared_units(text)
        headings = [
            i for i, line in enumerate(lines) if _mounting_heading(line)
        ]
        for i, line in enumerate(lines):
            marked = purpose.search(line)
            if not (
                marked
                or mounting_document(str(path))
                or any(abs(i - j) <= 3 for j in headings)
            ):
                continue
            if not marked and any(
                re.search(
                    # Screen sizes and panel properties (wall thickness,
                    # evenness) are not mounting or cutout sizes.
                    r'\b(?:SCREEN|DISPLAY|DIAGONAL|TOUCHSCREEN|THICKNESS'
                    r'|EVENNESS|FLATNESS|ROUGHNESS)\b',
                    neighbor,
                    re.I,
                )
                and not purpose.search(neighbor)
                for neighbor in lines[max(0, i - 1) : i + 2]
            ):
                continue
            if not marked and any(
                re.search(
                    r'\b(?:SEE|REFER|SEPARATE\s+DRAWING)\b', neighbor, re.I
                )
                for neighbor in lines[max(0, i - 1) : i + 2]
            ):
                continue
            annotation = purpose.sub('', line)
            annotation = re.sub(
                r'\b(?:PANEL|WIDTH|HEIGHT|SIZE|SPACING|DEPTH|LENGTH)\b',
                '',
                annotation,
                flags=re.I,
            ).strip(' :=')
            # A ratio such as "SCALE 1:2" has no space after its colon.
            # "... cutout for this variant: 130.8 ±1 mm x 86.8 ±1 mm"
            annotation = re.sub(r'^.*:\s+(?=[\d.Ø⌀∅])', '', annotation)
            parts = re.split(r'\s*[xX\u00d7]\s*', annotation)
            values = [parse_annotation(part.strip(), unit) for part in parts]
            explicit_units = {
                v['unit'] for v in values if v and v.get('explicit_unit')
            }
            if len(parts) > 1 and unit is None and len(explicit_units) == 1:
                values = [
                    parse_annotation(part.strip(), next(iter(explicit_units)))
                    for part in parts
                ]
            if values and all(
                v
                and v['category'] in {'linear', 'diameter', 'radius'}
                and v.get('value') is not None
                and v['value'] > 0
                and (
                    v.get('unit')
                    or v['category'] == 'diameter'
                    or _inch_mm_twin(v, lines[i + 1 : i + 2])
                )
                for v in values
            ):
                found.append(number)
                break
    return (
        found,
        '' if found else 'No readable mounting or cutout dimensions found',
    )


def _part_content_identity(
    path, pages, keys, *, separate_fields=False, manufacturer_info=''
):
    """A component mention in another assembly is not the part's identity."""
    hits = [
        (
            identifier,
            [n for n, text in enumerate(pages, 1) if pattern.search(text)],
        )
        for identifier, pattern, kind in keys
        if kind != 'type'
    ]
    primary_patterns = [pattern for _, pattern, kind in keys if kind != 'type']
    if separate_fields:
        for identifier, _, kind in keys:
            if kind != 'supplier':
                continue
            fields = re.sub(
                r'\bENGRAVING(?:\s+CODE)?\s*:?\s*', '', identifier, flags=re.I
            ).split()
            if len(fields) == 2 and all(
                re.search(r'[A-Z]', field, re.I) and re.search(r'\d', field)
                for field in fields
            ):
                patterns = [_type_pattern(field) for field in fields]
                primary_patterns.append(patterns[0])
                hits.append(
                    (
                        identifier,
                        [
                            n
                            for n, text in enumerate(pages, 1)
                            if all(pattern.search(text) for pattern in patterns)
                        ],
                    )
                )
    identifiers = [identifier for identifier, numbers in hits if numbers]
    numbers = sorted({n for _, found in hits for n in found})
    if not identifiers:
        return [], [], 'Requested part/model not found in readable PDF contents'
    brands = [
        _text_pattern(name)
        for brand, _ in supplier_identities(manufacturer_info)
        for name in _brand_names(brand)
    ]
    manufacturers = re.findall(
        r'^\s*(?:MANUFACTURER|MFR)\b\.?[ \t]*'
        r'(?::[ \t]*(?:\r?\n[ \t]*)?|\r?\n[ \t]*)([^\r\n]+)$',
        _document_headings([pages[number - 1] for number in numbers]),
        re.I | re.M,
    )
    if (
        brands
        and manufacturers
        and not any(
            pattern.search(value.upper())
            for pattern in brands
            for value in manufacturers
        )
    ):
        return (
            identifiers,
            numbers,
            'Printed manufacturer differs from the requested supplier',
        )
    if _project_document(path, pages) or all(
        _project_document(path, [pages[number - 1]]) for number in numbers
    ):
        return (
            identifiers,
            numbers,
            'Project, BOM, inventory or electrical document',
        )
    applicable = []
    for number in numbers:
        primary = re.findall(
            r'^\s*MODEL\b(?:\s+(?:NO\.?|NUMBER|#))?'
            r'[ \t:=-]*(?:\r?\n[ \t]*)?([A-Z0-9][A-Z0-9./_ -]*)$',
            _document_headings([pages[number - 1]]),
            re.I | re.M,
        )
        primary = [value for value in primary if re.search(r'\d', value)]
        if (
            not primary
            or not any(kind == 'supplier' for _, _, kind in keys)
            or any(
                pattern.search(value.upper())
                for pattern in primary_patterns
                for value in primary
            )
        ):
            applicable.append(number)
    if not applicable:
        return (
            identifiers,
            numbers,
            'Printed primary model differs from the requested part/model',
        )
    numbers = applicable
    headings = (
        _document_headings(pages)
        + '\n'
        + _document_headings([pages[number - 1] for number in numbers])
    )
    assembly = re.search(
        r'\bASSEMBL(?:Y|IES)\b|\bCONTROL\s+CABINET\b', path.stem, re.I
    )
    assembly = assembly or re.search(
        r'^\s*(?:(?:GENERAL|FINAL|MAIN|PANEL)\s+)?ASSEMBLY\b|^\s*CONTROL\s+CABINET\b',
        headings,
        re.I | re.M,
    )
    if assembly:
        # shortcut: text title blocks only; ambiguous assemblies need manual identity review.
        scope = re.split(
            r'^\s*(?:PARTS\s+LIST|BILL\s+OF\s+MATERIALS?|COMPONENTS)\b',
            headings,
            maxsplit=1,
            flags=re.I | re.M,
        )[0]
        primary = re.findall(
            r'^\s*(?:MODEL(?:\s+(?:NO\.?|NUMBER))?|'
            r'(?:PART|DRAWING|DWG\.?|ASSEMBLY)\s*(?:NO\.?|NUMBER|#))'
            r'[ \t:#-]*(?:\r?\n[ \t]*)?([A-Z0-9][A-Z0-9./_ -]*)$',
            scope,
            re.I | re.M,
        )
        primary.extend(
            re.findall(
                r'^\s*(?:ASSEMBLY|DRAWING|DWG\.?)\s*(?:NO\.?|NUMBER|#)'
                r'[ \t:#-]*(?:\r?\n[ \t]*)?([A-Z0-9][A-Z0-9./_ -]*)$',
                headings,
                re.I | re.M,
            )
        )
        if not any(
            pattern.search(value.upper())
            for _, pattern, kind in keys
            if kind != 'type'
            for value in primary
        ):
            return (
                identifiers,
                numbers,
                'Assembly reference; requested component is not the primary part',
            )
    return identifiers, numbers, ''


def related_mounting_pages(pages, identity_pages):
    """Follow printed family headings from model pages to their mounting plans."""

    def headings(text):
        if re.search(
            r'\bINDEX\b|TABLE OF CONTENTS|ORDERING DETAILS', text, re.I
        ):
            return set()
        # Section contents pages list "Dimensions" with dot leaders but carry
        # no drawing; they are navigation, not mounting evidence.
        if re.search(r'\bCONTENTS\b', text, re.I) and len(
            re.findall(r'(?:\.\s?){5,}', text)
        ) >= 3:
            return set()
        return {
            ' '.join(line.upper().split(',')[0].replace('\u2014', '-').replace('\u2013', '-').split())
            for line in text.splitlines()
            if re.fullmatch(
                r'(?:[A-Z][A-Z0-9 -]{1,60}\b(?:RANGE|SERIES|FAMILY)|[A-Z0-9]+ SERIES|TOGGLE SWITCHES[- ]+[A-Z0-9]+)',
                line.strip().split(',')[0].replace('\u2014', '-').replace('\u2013', '-'),
                re.I,
            )
        }

    families = set().union(
        *(
            headings(pages[p - 1])
            for p in identity_pages
            if 1 <= p <= len(pages)
        )
    )
    if not families:
        return []

    def subtitles(text):
        return {
            ' '.join(m.group(1).upper().split())
            for line in text.splitlines()
            if (m := re.fullmatch(r'[A-Z0-9]+ SERIES\s*,\s*(.+)', line.strip(), re.I))
        }

    def singular(words):
        return re.sub(r'(?:ES|S)\b', '', words)

    # "E10 Series, Toggle Switches" vs "E10 Series, Hesitation Switches and
    # Actuators": a sibling product's page is not this part's dimension page.
    own = {
        name
        for p in identity_pages
        if 1 <= p <= len(pages)
        for s in subtitles(pages[p - 1])
        if (name := singular(s).strip())  # a subtitle of just "S" is empty
    }

    def sibling_product(text):
        others = subtitles(text)
        return bool(own and others) and not any(
            any(o in singular(s) for o in own) for s in others
        ) and any(
            singular(o).split()[-1] in singular(s) for o in own for s in others
        ) and not any(
            re.search(r'\bDIMENSION', line, re.I)
            and any(o in singular(line.upper()) for o in own)
            for line in text.splitlines()
        )

    related = [
        number
        for number, text in enumerate(pages, 1)
        if number not in identity_pages
        and families & headings(text)
        and re.search(
            r'\b(?:DIMENSIONS|DRILLING PLAN|CUTOUT|PANEL CUT[- ]?OUT|MOUNTING (?:HOLE|DIMENSIONS?|PATTERN|PLAN))\b'
            # A specification row: "Mounting\nOne hole with threaded 0.468 in-32 bushing"
            r'|\bMOUNTING\s*\n[^\n]*\d(?:\.\d+)?\s*(?:IN|MM)\b',
            text,
            re.I,
        )
        and re.search(r'\d', text)
        and not sibling_product(text)
    ]
    if len(related) <= 4:
        return related
    # A large family section mentions dimensions on most pages; keep the pages
    # titled as dimension/mounting sections, else the explicit figures.
    titled = [
        number for number in related
        if re.search(
            r'^[^\n]*\b(?:SERIES|RANGE|FAMILY)\b[^\n]*,[^\n]*\b(?:DIMENSIONS|MOUNTING|CUT[- ]?OUT|DRILLING)',
            pages[number - 1], re.I | re.M,
        )
    ]
    if not titled:
        titled = [
            number for number in related
            if re.search(r'APPROXIMATE DIMENSIONS|PANEL CUT[- ]?OUT|DRILLING PLAN|MOUNTING HOLE', pages[number - 1], re.I)
        ] or related
    nearest = sorted(titled, key=lambda n: min(abs(n - p) for p in identity_pages))[:6]
    return sorted(nearest)


def shared_drawing_covers(name, part):
    """'73-350-074 Rev 02' covers 73-350-074-856; '73-350-074 801-809' does not."""
    base, _, mark = part.strip().rpartition('-')
    named = re.search(
        rf'(?<!\d){re.escape(base)}(?!\d)(?:[-_ ]+(\d{{3}})(?!\d)(?:-(\d{{3}})(?!\d))?)?',
        name,
    )
    if not named:
        return False
    first, last = named.groups()
    return first is None or int(first) <= int(mark) <= int(last or first)


def inspect_part_drawings(
    items,
    cache_path,
    *,
    progress=None,
    cancel=None,
    source_digests=None,
    reference_only=False,
    allow_model_ocr=False,
):
    """Reuse native-text cache and inspect each candidate path once per search."""
    by_path = {}
    queries = {
        id(item): keys
        for item, _, keys in _queries(
            [item for item in items if item.get('bom')],
            include_excluded=True,
        )
    }
    ocr_paths = set()
    if allow_model_ocr:
        for item in items:
            exact = [
                c
                for c in item['candidates']
                if not c.get('rejected')
                and not c.get('manual')
                and c.get('pdf_review', {}).get('status') != 'approved'
                and any(
                    kind == 'internal'
                    and pattern.search(Path(c['path']).stem.upper())
                    for _, pattern, kind in queries.get(id(item), [])
                )
            ]
            ocr_paths.update(
                c['path'] for c in sorted(exact, key=pdf_priority)[:2]
            )
            ocr_paths.update(
                c['path']
                for c in item['candidates']
                if c.get('evidence') == 'OCR model field'
                and not c.get('manual')
                and not c.get('rejected')
            )
    ocr_engine, ocr_failed = [], False
    for item in items:
        for candidate in item['candidates']:
            keys = queries.get(id(item), []) if item.get('bom') else None
            by_path.setdefault(candidate['path'], []).append(
                (candidate, keys, item.get('bom', {}))
            )
    cache, cache_errors = _open_text_cache(cache_path)
    errors = []
    try:
        for index, (path_text, candidates) in enumerate(by_path.items(), 1):
            _cancelled(cancel)
            path = Path(path_text)
            project_document = False
            pages = []
            if progress:
                progress(
                    f'Finding dimensional part documents {index}/{len(by_path)}: {path.name}'
                )
            try:
                digest = (source_digests or {}).get(path_text) or file_digest(
                    path
                )
                warnings = []
                pages, _ = _read_pages(
                    path,
                    cache,
                    cancel,
                    cache_errors,
                    source_digest=digest,
                    reference_only=reference_only,
                    warnings=warnings,
                )
                project_document = _project_document(path, pages)
                found, reason = dimensional_pages(path, pages)
                drawing = None
                if warnings:
                    found, reason = [], '; '.join(warnings)
                elif not project_document:
                    drawing = mounting_drawing(path, pages, found)
                if file_digest(path) != digest:
                    raise ValueError(
                        'PDF changed while screening; search again'
                    )
            except PdfExtractionCancelled:
                raise
            except (OSError, ValueError, RuntimeError) as error:
                found, reason = [], f'Unable to read part drawing: {error}'
                drawing = None
                digest = None
                errors.append(f'{path}: {error}')
            upper_pages = [text.upper() for text in pages]
            fields = []
            ocr_pages = list(upper_pages)
            if (
                allow_model_ocr
                and digest
                and path_text in ocr_paths
                and not project_document
                and not ocr_failed
            ):
                from input.pdf_model_ocr import model_field_text, readable

                has_scanned_reference = any(
                    c.get('evidence') == 'OCR model field'
                    for c, _, _ in candidates
                )
                if has_scanned_reference or not any(
                    readable(text) for text in pages[:2]
                ):
                    try:
                        cache.commit()
                        fields = model_field_text(
                            path,
                            pages,
                            digest,
                            Path(cache_path).parent / 'model-ocr',
                            ocr_engine,
                            cancel=cancel,
                            progress=progress,
                            full_document=False,
                        )
                        for field in fields:
                            ocr_pages[field['page'] - 1] += (
                                '\n' + field['text'].upper()
                            )
                        if _project_document(path, ocr_pages):
                            project_document = True
                            found, reason = (
                                [],
                                'Project, BOM, inventory or electrical document',
                            )
                    except PdfExtractionCancelled:
                        raise
                    except (
                        OSError,
                        ValueError,
                        RuntimeError,
                        ImportError,
                        sqlite3.DatabaseError,
                    ) as error:
                        errors.append(
                            f'{path}: Selective drawing OCR unavailable: {error}'
                        )
                        ocr_failed = not ocr_engine
            for candidate, keys, row in candidates:
                if keys is not None:
                    identifiers, identity_pages, identity_reason = (
                        _part_content_identity(
                            path,
                            upper_pages,
                            keys,
                            manufacturer_info=row.get('manufacturer_info', ''),
                        )
                    )
                    candidate.update(
                        identity_in_content=bool(identifiers)
                        and not identity_reason
                        and bool(digest),
                        content_identifiers=identifiers,
                        identity_pages=identity_pages,
                        identity_rejection=identity_reason,
                    )
                    candidate['mounting_pages'] = related_mounting_pages(
                        pages, identity_pages
                    )
                    candidate.pop('family_reference', None)
                    if (
                        candidate.get('lookup_kind') == 'model_family'
                        and digest
                        and not project_document
                    ):
                        from input.bom_lookup import _model_fallbacks

                        brand, model = _manufacturer_parts(
                            row.get('manufacturer_info', '')
                        )
                        suffix, family = _model_fallbacks(model)
                        family = family or suffix
                        family_pages = [
                            n
                            for n, text in enumerate(upper_pages, 1)
                            if family and _text_pattern(family).search(text)
                        ]
                        # A scan has no text to check; its filename named the series.
                        scanned = not any(t.strip() for t in upper_pages)
                        branded = (
                            any(
                                _text_pattern(name).search(
                                    path.stem.upper() + '\n' + '\n'.join(upper_pages)
                                )
                                for name in _brand_names(brand)
                            )
                            if brand
                            else False
                        )
                        candidate['family_reference'] = bool(
                            (family_pages or scanned) and branded
                        )
                        if candidate['family_reference']:
                            candidate.update(
                                reference_only=True,
                                comparison_eligible=False,
                                identity_pages=family_pages,
                                mounting_pages=related_mounting_pages(
                                    pages, family_pages
                                ),
                            )
                    if (
                        candidate.get('lookup_kind') == 'drawing_family'
                        and digest
                        and not project_document
                        and shared_drawing_covers(
                            path.stem, row.get('part_number', '')
                        )
                    ):
                        mark = row['part_number'].strip().rsplit('-', 1)[-1]
                        candidate.update(
                            family_reference=True,
                            reference_only=True,
                            comparison_eligible=False,
                            identity_pages=[
                                n
                                for n, text in enumerate(upper_pages, 1)
                                if re.search(rf'(?<![\d.]){mark}(?!\d)', text)
                            ],
                        )
                    if (
                        allow_model_ocr
                        and candidate.get('evidence') == 'OCR model field'
                    ):
                        for field in (
                            'evidence',
                            'matched_terms',
                            'model_fields',
                            'pages_hint',
                        ):
                            candidate.pop(field, None)
                    if fields and not candidate['identity_in_content']:
                        scanned, numbers, rejection = _part_content_identity(
                            path,
                            ocr_pages,
                            keys,
                            separate_fields=True,
                            manufacturer_info=row.get('manufacturer_info', ''),
                        )
                        if scanned and not rejection and path_text in ocr_paths:
                            candidate.update(
                                evidence='OCR model field',
                                matched_terms=scanned,
                                model_fields=fields,
                                pages_hint=numbers,
                                reference_only=True,
                                comparison_eligible=False,
                            )
                if reference_only and digest and reason.startswith('PDF '):
                    candidate.update(
                        reference_only=True, comparison_eligible=False
                    )
                # Unsure replaces a stored answer too, not only True or False.
                candidate.pop('mounting_drawing', None)
                candidate.update(
                    dimensional_pdf=bool(found),
                    dimension_pages=found,
                    drawing_rejection=reason,
                    **({} if drawing is None else {'mounting_drawing': drawing}),
                    dimension_sha256=digest,
                    content_sha256=digest,
                    content_path=path_text,
                    project_document=project_document,
                    part_document=reason
                    in {'', 'No readable mounting or cutout dimensions found'},
                )
                if keys and digest and found:
                    applicable = set(candidate.get('identity_pages', [])) | set(
                        candidate.get('mounting_pages', [])
                    )
                    if not applicable.intersection(found) or not candidate.get(
                        'identity_in_content'
                    ):
                        candidate.update(
                            dimensional_pdf=False,
                            reference_only=True,
                            comparison_eligible=False,
                            drawing_rejection='Mounting dimensions are not tied to the requested model; needs review',
                        )
                if candidate.get('lookup_kind') == 'type_reference':
                    candidate.pop('lookup_kind')
                if (
                    not keys
                    and digest
                    and pages
                    and not project_document
                    and row.get('component_type')
                ):
                    from comparison.part_discovery import component_kind

                    if component_kind(path.stem) == row[
                        'component_type'
                    ] and not re.search(
                        r'\bBRACKET|\bPLATE|\bROD|\bLINK|\bASSEMBL',
                        path.stem,
                        re.I,
                    ):
                        candidate.update(
                            lookup_kind='outline_type_reference',
                            part_document=True,
                            reference_only=True,
                            comparison_eligible=False,
                        )
                if not keys and digest and found and not project_document:
                    from comparison.pdf_choices import mounting_document

                    part = row.get('part_number', '').strip().upper()
                    if (
                        re.fullmatch(r'[A-Z]{3,12}', part)
                        and mounting_document(path_text)
                        and _text_pattern(part).search(path.stem.upper())
                        and not any(
                            model
                            for _, model in supplier_identities(
                                row.get('manufacturer_info', '')
                            )
                        )
                        and not re.search(
                            r'\bASSEMBL(?:Y|IES)\b', path.stem, re.I
                        )
                        and not re.search(
                            r'^\s*(?:(?:GENERAL|FINAL|MAIN|PANEL)\s+)?ASSEMBLY\b|^\s*CONTROL\s+CABINET\b',
                            _document_headings(pages),
                            re.I | re.M,
                        )
                    ):
                        candidate.update(
                            lookup_kind='type_reference',
                            reference_only=True,
                            comparison_eligible=False,
                        )
                if candidate.get('scan_coverage') == 'native_text':
                    candidate.update(
                        reference_only=True,
                        comparison_eligible=False,
                        lookup_warning='Scanned model context needs manual review.',
                    )
    finally:
        if not cache_errors:
            try:
                cache.commit()
            except sqlite3.DatabaseError as error:
                cache_errors.append(str(error))
        cache.close()
    return errors + cache_errors


def has_model_reference(item):
    """A filename/family lead alone does not resolve model lookup."""
    return bool(item.get('confirmed_pdf')) or any(
        not candidate.get('rejected')
        and not candidate.get('project_document')
        and (
            candidate.get('manual')
            or candidate.get('pdf_review', {}).get('status') == 'approved'
            or candidate.get('identity_in_content') is True
            or (
                candidate.get('evidence') == 'OCR model field'
                and candidate.get('model_fields')
            )
        )
        for candidate in item.get('candidates', [])
    )


def search_scanned_text(
    items,
    paths,
    cache_path,
    *,
    progress=None,
    cancel=None,
    report=None,
    include_excluded=False,
    source_digests=None,
    reference_only=False,
    on_result=None,
    deep_scan=False,
    has_reference=has_model_reference,
    known_scanned_paths=(),
):
    """OCR missing references, retaining resolved rows as supplier context."""
    pending = (
        list(items)
        if deep_scan
        else [item for item in items if not has_reference(item)]
    )
    report = report if report is not None else {}
    report.update(
        ocr_parts_requested=len(pending),
        ocr_resolved_parts_skipped=len(items) - len(pending),
        deep_scan=deep_scan,
    )
    if not pending:
        return []
    scan_paths = list(paths)
    if not deep_scan:
        from comparison.pdf_choices import part_number_match

        needed_paths = set()
        for item in pending:
            candidates = [
                c
                for c in item.get('candidates', [])
                if not c.get('rejected')
                and (
                    c.get('manual')
                    or c.get('pdf_review')
                    or c.get('score', 0) >= 80
                    or c.get('evidence') == 'OCR model field'
                )
            ]
            candidates.sort(
                key=lambda c: (
                    not part_number_match({'path': c['path']}, item['bom']),
                    pdf_priority(c),
                )
            )
            needed_paths.update(c['path'] for c in candidates[:2])
        needed_paths.update(map(str, known_scanned_paths))
        scan_paths = [
            path
            for path in scan_paths
            if str(path) in needed_paths
        ]
        ranks = {}
        for priority, item in enumerate(pending):
            for candidate in item.get('candidates', []):
                if candidate['path'] in needed_paths:
                    ranks.setdefault(
                        candidate['path'], (priority, pdf_priority(candidate))
                    )
        scan_paths.sort(key=lambda path: ranks.get(str(path), (len(pending), ())))
    report['ocr_pdfs_skipped'] = len(paths) - len(scan_paths)
    report['ocr_pdfs_requested'] = len(scan_paths)
    if progress:
        progress(
            f"{'Deep scan' if deep_scan else 'OCR fallback'}: {len(pending)} part(s), {len(scan_paths)} PDFs; native matches remain available."
        )
    scan_report = {}
    errors = _search_pdf_text(
        pending,
        scan_paths,
        cache_path,
        progress=progress,
        cancel=cancel,
        report=scan_report,
        include_excluded=include_excluded,
        source_digests=source_digests,
        reference_only=reference_only,
        search_scanned=True,
        on_result=on_result,
        full_document_ocr=deep_scan,
        has_reference=None if deep_scan else has_reference,
    )
    report['ocr_pdfs_read'] = scan_report.get('pdfs_read', 0)
    report['ocr_pdfs_skipped'] = len(paths) - report['ocr_pdfs_read']
    report['ocr_parts_remaining'] = sum(
        not has_reference(item) for item in pending
    )
    for key, value in scan_report.items():
        if key.startswith('ocr_'):
            report[key] = report.get(key, 0) + value
    return errors


def search_pdf_text(
    items,
    paths,
    cache_path,
    *,
    progress=None,
    cancel=None,
    report=None,
    include_excluded=False,
    source_digests=None,
    allow_model_ocr=True,
    include_family_references=False,
    reference_only=False,
    search_scanned=False,
    on_result=None,
    deep_scan=False,
):
    """Finish native lookup before OCR can block readable matches elsewhere."""
    report = report if report is not None else {}
    known_scanned_paths = set()
    if search_scanned and source_digests is None:
        source_digests = {}
    options = dict(
        progress=progress,
        cancel=cancel,
        report=report,
        include_excluded=include_excluded,
        source_digests=source_digests,
        include_family_references=include_family_references,
        reference_only=reference_only,
        on_result=on_result,
    )
    errors = _search_pdf_text(
        items,
        paths,
        cache_path,
        allow_model_ocr=allow_model_ocr and not search_scanned,
        search_scanned=search_scanned,
        known_scanned_paths=known_scanned_paths,
        **options,
    )
    if search_scanned and allow_model_ocr:
        _cancelled(cancel)
        errors.extend(
            search_scanned_text(
                items,
                paths,
                cache_path,
                progress=progress,
                cancel=cancel,
                report=report,
                include_excluded=include_excluded,
                source_digests=source_digests,
                reference_only=reference_only,
                on_result=on_result,
                deep_scan=deep_scan,
                known_scanned_paths=known_scanned_paths,
            )
        )
    return errors


def _search_pdf_text(
    items,
    paths,
    cache_path,
    *,
    progress=None,
    cancel=None,
    report=None,
    include_excluded=False,
    source_digests=None,
    allow_model_ocr=True,
    include_family_references=False,
    reference_only=False,
    search_scanned=False,
    on_result=None,
    full_document_ocr=False,
    has_reference=None,
    known_scanned_paths=None,
):
    """Find exact identifiers in PDF contents; keep type/family identity in review."""
    queries = _queries(items, include_excluded)
    identifier_seeds = {
        identifier: _compact(identifier)
        for _, _, keys in queries
        for identifier, _, _ in keys
    }
    from input.pdf_model_ocr import model_field_text

    promising = {
        candidate['path']
        for item, _, _ in queries
        for candidate in sorted(item['candidates'], key=pdf_priority)[:2]
        if not candidate.get('rejected') and candidate.get('score', 0) >= 30
    }
    ocr_engine, ocr_failed = [], False
    candidate_maps = {
        id(item): {c['path']: c for c in reversed(item['candidates'])}
        for item, _, _ in queries
    }
    errors = []
    if report is None:
        report = {}
    report.update(
        pdfs_requested=len(paths),
        pdfs_read=0,
        cache_hits=0,
        searchable_pdfs=0,
        without_native_text=0,
        unreadable_pdfs=0,
        matches_added=0,
    )
    if not queries or not paths:
        return errors
    cache, cache_errors = _open_text_cache(cache_path)

    def look(path):
        """Runs on a worker thread; an error is raised for this file later."""
        path = Path(path)
        if source_digests is None or source_digests.get(str(path)) is not None:
            return None
        return file_digest(path)

    try:
        for index, (path, hashed) in enumerate(_read_ahead(paths, look)):
            _cancelled(cancel)
            if has_reference is not None:
                queries = [query for query in queries if not has_reference(query[0])]
                if not queries:
                    break
            path = Path(path)
            changed = False
            matches_before = report['matches_added']
            if progress:
                progress(
                    f'Searching PDF contents {index+1}/{len(paths)}: {path.name}'
                )
            try:
                digest = None
                if source_digests is not None:
                    if (
                        str(path) not in source_digests
                        or source_digests[str(path)] is None
                    ):
                        source_digests[str(path)] = hashed.result() or file_digest(path)
                    digest = source_digests[str(path)]
                elif search_scanned:
                    digest = file_digest(path)
                warnings = []
                raster_pages = []
                pages, hit = _read_pages(
                    path,
                    cache,
                    cancel,
                    cache_errors,
                    source_digest=digest,
                    reference_only=reference_only,
                    warnings=warnings,
                    **(
                        {'raster_pages': raster_pages} if search_scanned else {}
                    ),
                )
                report['pdfs_read'] += 1
                if known_scanned_paths is not None and (raster_pages or any(not t.strip() for t in pages)):
                    known_scanned_paths.add(str(path))
                report['cache_hits'] += hit
                report[
                    'searchable_pdfs'
                    if any(t.strip() for t in pages)
                    else 'without_native_text'
                ] += 1
                upper_pages = [text.upper() for text in pages]
                all_text = '\n'.join(upper_pages)
                compact_text = _compact(all_text)
                native_identifiers = {
                    identifier
                    for identifier, seed in identifier_seeds.items()
                    if seed in compact_text
                }
                path_text = str(path)
                upper_path = path_text.upper()
                for item, _, _ in queries:
                    existing = candidate_maps[id(item)].get(path_text)
                    if (
                        existing
                        and digest
                        and existing.get('content_sha256')
                        and existing['content_sha256'] != digest
                        and not existing.get('manual')
                        and not existing.get('pdf_review')
                    ):
                        existing.update(
                            identity_in_content=False,
                            part_document=False,
                            dimensional_pdf=False,
                            comparison_eligible=False,
                        )
                        existing.pop('model_fields', None)
                        changed = True
                ocr_fields = []
                model_read_failed = False
                if (
                    allow_model_ocr
                    and not ocr_failed
                    and (
                        not search_scanned
                        or raster_pages
                        or any(not text.strip() for text in pages)
                    )
                    and not _project_document(path, pages)
                    and (
                        search_scanned
                        or (
                            path_text in promising
                            and any(
                                identifier not in native_identifiers
                                or not any(
                                    pattern.search(text) for text in upper_pages
                                )
                                for item, _, keys in queries
                                if any(
                                    candidate['path'] == path_text
                                    for candidate in item['candidates']
                                )
                                for identifier, pattern, kind in keys
                                if kind == 'supplier'
                            )
                        )
                    )
                ):
                    try:
                        digest = digest or file_digest(path)
                        ocr_fields = model_field_text(
                            path,
                            pages,
                            digest,
                            Path(cache_path).parent / 'model-ocr',
                            ocr_engine,
                            cancel=cancel,
                            progress=progress,
                            report=report,
                            full_document=search_scanned and full_document_ocr,
                        )
                    except PdfExtractionCancelled:
                        raise
                    except (
                        OSError,
                        ValueError,
                        RuntimeError,
                        ImportError,
                    ) as error:
                        model_read_failed = True
                        errors.append(
                            f'{path}: Selective model OCR unavailable: {error}'
                        )
                        ocr_failed = not ocr_engine
                brand_matches = {}
                identifier_pages = {}
                screening_pages = list(upper_pages)
                for field in ocr_fields:
                    screening_pages[field['page'] - 1] += (
                        '\n' + field['text'].upper()
                    )
                possible_identifiers = native_identifiers
                if ocr_fields:
                    compact_ocr = _compact(
                        '\n'.join(field['text'] for field in ocr_fields)
                    )
                    possible_identifiers = native_identifiers | {
                        identifier
                        for identifier, seed in identifier_seeds.items()
                        if seed in compact_ocr
                    }
                for item, brands, keys in queries:
                    if model_read_failed:
                        existing = candidate_maps[id(item)].get(path_text)
                        if (
                            existing is not None
                            and not existing.get('manual')
                            and not existing.get('pdf_review')
                        ):
                            existing.update(
                                reference_only=True, comparison_eligible=False
                            )
                            existing['reason'] = (
                                existing.get('reason', '')
                                + '; model field unreadable; needs review'
                            )
                            changed = True
                    has_identifier = any(
                        identifier in possible_identifiers
                        for identifier, _, _ in keys
                    )
                    family_lookup = (
                        include_family_references
                        and bool(brands)
                        and path_text not in candidate_maps[id(item)]
                    )
                    if (
                        not has_identifier
                        and not family_lookup
                        and not ocr_fields
                    ):
                        continue
                    brand_key = tuple((b.pattern, b.flags) for b in brands)
                    if brand_key not in brand_matches:
                        brand_matches[brand_key] = any(
                            b.search(all_text) or b.search(upper_path)
                            for b in brands
                        )
                    has_brand = brand_matches[brand_key]
                    if family_lookup and has_brand:
                        terms = [
                            term
                            for term in _lookup_keywords(item['bom'])
                            if _text_pattern(term).search(all_text)
                        ]
                        if terms and not _project_document(path, pages):
                            match = dict(
                                path=path_text,
                                score=25,
                                reason='Supplier/type catalogue; exact ordered variant needs review',
                                lookup_kind='model_family',
                                evidence='supplier/type reference',
                                matched_terms=terms,
                                comparison_eligible=False,
                            )
                            item['candidates'].append(match)
                            candidate_maps[id(item)][path_text] = match
                            report['matches_added'] += 1
                    if not has_identifier and not ocr_fields:
                        continue
                    hits = []
                    for identifier, pattern, kind in keys:
                        if identifier not in possible_identifiers:
                            continue
                        if kind != 'internal' and brands and not has_brand:
                            continue
                        pattern_key = (pattern.pattern, pattern.flags)
                        if pattern_key not in identifier_pages:
                            identifier_pages[pattern_key] = [
                                n
                                for n, text in enumerate(upper_pages, 1)
                                if pattern.search(text)
                            ]
                        found = identifier_pages[pattern_key]
                        if found:
                            hits.append((kind, identifier, found))
                    if not any(hit[0] != 'type' for hit in hits):
                        scanned, numbers, rejection = (
                            _part_content_identity(
                                path,
                                screening_pages,
                                keys,
                                separate_fields=True,
                                manufacturer_info=item['bom'].get(
                                    'manufacturer_info', ''
                                ),
                            )
                            if ocr_fields
                            else ([], [], '')
                        )
                        if (
                            scanned
                            and not rejection
                            and (
                                not brands
                                or has_brand
                                or any(
                                    b.search('\n'.join(screening_pages))
                                    for b in brands
                                )
                                or any(
                                    kind == 'internal' and identifier in scanned
                                    for identifier, _, kind in keys
                                )
                            )
                        ):
                            match = dict(
                                path=path_text,
                                score=65,
                                reason='Scanned model field; confirm model and revision',
                                pages_hint=numbers,
                                evidence='OCR model field',
                                matched_terms=scanned,
                                model_fields=[
                                    field
                                    for field in ocr_fields
                                    if field['page'] in numbers
                                ],
                                reference_only=True,
                                comparison_eligible=False,
                                content_sha256=digest,
                                content_path=path_text,
                                part_document=True,
                                project_document=False,
                                identity_in_content=False,
                                dimensional_pdf=False,
                            )
                            existing = candidate_maps[id(item)].get(path_text)
                            if existing is None:
                                item['candidates'].append(match)
                                candidate_maps[id(item)][path_text] = match
                                report['matches_added'] += 1
                            elif not existing.get(
                                'manual'
                            ) and not existing.get('pdf_review'):
                                existing.update(match)
                                changed = True
                            continue
                        if not hits:
                            continue
                    strong = [hit for hit in hits if hit[0] != 'type']
                    used = strong or hits
                    identifiers = list(dict.fromkeys(hit[1] for hit in used))
                    found = sorted(
                        {
                            page
                            for _, _, pages_found in used
                            for page in pages_found
                        }
                    )
                    match = {
                        'path': str(path),
                        'score': 80 if strong else 70,
                        'reason': ', '.join(identifiers)
                        + ' found inside PDF; check drawing/model',
                        'pages_hint': found,
                        'evidence': 'native PDF text'
                        if strong
                        else 'native type/model text',
                        'matched_terms': identifiers,
                    }
                    if search_scanned and strong:
                        identity, identity_pages, rejection = (
                            _part_content_identity(
                                path,
                                screening_pages,
                                keys,
                                manufacturer_info=item['bom'].get(
                                    'manufacturer_info', ''
                                ),
                            )
                        )
                        match.update(
                            identity_in_content=bool(identity)
                            and not rejection,
                            content_identifiers=identity,
                            identity_pages=identity_pages,
                            identity_rejection=rejection,
                            project_document=_project_document(
                                path, screening_pages
                            ),
                            content_sha256=digest,
                            content_path=path_text,
                            part_document=not bool(rejection),
                            scan_coverage='ocr'
                            if allow_model_ocr
                            else 'native_text'
                            if raster_pages
                            else 'complete_native',
                        )
                        if rejection:
                            match.update(
                                reference_only=True, comparison_eligible=False
                            )
                        if not allow_model_ocr and raster_pages:
                            match.update(
                                reference_only=True,
                                comparison_eligible=False,
                                lookup_warning='Scanned model context needs manual review.',
                            )
                    if warnings:
                        match.update(
                            reference_only=True, comparison_eligible=False
                        )
                    if not strong:
                        family = _model_fallbacks(
                            _manufacturer_parts(
                                item['bom'].get('manufacturer_info', '')
                            )[1]
                        )[1]
                        match.update(
                            # Only the catalogue family ("MRL125DL") is printed:
                            # a family reference for review, not the exact part.
                            lookup_kind='model_family'
                            if identifiers == [family]
                            else 'type_model',
                            comparison_eligible=has_brand
                            and any(
                                _type_pattern(i).search(path.stem.upper())
                                for i in identifiers
                            ),
                        )
                    if model_read_failed:
                        match.update(
                            reference_only=True, comparison_eligible=False
                        )
                    candidates_by_path = candidate_maps[id(item)]
                    existing = candidates_by_path.get(path_text)
                    if existing is None:
                        item['candidates'].append(match)
                        candidates_by_path[path_text] = match
                        report['matches_added'] += 1
                    elif (
                        not existing.get('manual')
                        and not existing.get('pdf_review')
                        and (search_scanned or existing.get('score', 0) < 85)
                        and (
                            strong or match['score'] > existing.get('score', 0)
                        )
                    ):
                        existing.update(
                            match,
                            score=max(existing.get('score', 0), match['score']),
                        )
                        changed = True
            except PdfExtractionCancelled:
                raise
            except (
                OSError,
                ValueError,
                RuntimeError,
                sqlite3.DatabaseError,
            ) as error:
                report['unreadable_pdfs'] += 1
                errors.append(f'{path}: {error}')
            if on_result and (
                changed or report['matches_added'] != matches_before
            ):
                on_result()
            if (index + 1) % 50 == 0 and not cache_errors:
                try:
                    cache.commit()
                except sqlite3.DatabaseError as error:
                    cache_errors.append(str(error))
    finally:
        if not cache_errors:
            try:
                cache.commit()
            except sqlite3.DatabaseError as error:
                cache_errors.append(str(error))
        cache.close()
        if cache_errors:
            errors.append(
                f'PDF text cache unavailable for some operations; continued with cached or live data: {cache_errors[0]}'
            )
    for item in items:
        item['candidates'].sort(key=pdf_priority)
    return errors
