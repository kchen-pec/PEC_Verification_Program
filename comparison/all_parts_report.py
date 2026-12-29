"""Landscape source inventory, matching the All Parts reference report."""

from collections import Counter
from html import escape
from pathlib import Path

import pymupdf

from comparison.all_parts import OUTLINE_LABEL
from input.pdf_catalogue import check_search_cancel
from input.pdf_open import reading_pdf

REPORT_CSS = """
body { font-family: sans-serif; font-size: 9pt; line-height: 1.25; color: #172331; }
h1 { font-size: 20pt; color: #164760; margin: 0 0 9pt; }
h2 { font-size: 13pt; color: #164760; margin: 14pt 0 7pt; }
.subtitle { font-size: 10pt; color: #526574; margin: 0 0 12pt; }
.section { page-break-before: always; }
table { border-collapse: collapse; width: 100%; margin: 8pt 0; }
th, td { border-bottom: 0.5pt solid #d6e1e7; padding: 6pt; text-align: left; vertical-align: top; }
th { color: #153d51; font-weight: bold; border-bottom: 1.2pt solid #8fb0c2; }
td { background-color: #ffffff; }
tr { page-break-inside: avoid; }
.review { color: #8a5b12; }
.status, .review { white-space: nowrap; }
.muted { color: #607180; font-size: 8pt; }
.identifier { color: #153d51; font-size: 10pt; font-weight: bold; }
.status { color: #164760; font-weight: bold; }
.summary td { background-color: #f0f5f8; border: none; padding: 12pt; }
.summary b { color: #164760; font-size: 22pt; }
.compact td, .compact th { padding: 4pt; font-size: 8.5pt; }
a { color: #185c91; text-decoration: underline; }
"""


def _table(headers, rows, widths, *, css_class=''):
    parts = [f'<table class="{css_class}">' if css_class else '<table>']
    if headers:
        parts.append('<thead><tr>')
    parts.extend(
        f'<th width="{width}%">{escape(label)}</th>'
        for label, width in zip(headers, widths)
    )
    if headers:
        parts.append('</tr></thead>')
    parts.append('<tbody>')
    for cells in rows:
        parts.append('<tr>')
        parts.extend(
            f'<td width="{width}%">{value}</td>'
            for value, width in zip(cells, widths)
        )
        parts.append('</tr>')
    parts.append('</tbody></table>')
    return ''.join(parts)


def _open_page(candidate):
    """Page a link opens: the first dimensioned drawing among the hinted pages."""
    pages = (
        candidate.get('pages_hint')
        or candidate.get('identity_pages')
        or candidate.get('dimension_pages')
        or []
    )
    drawing = [p for p in candidate.get('dimension_pages') or [] if p in pages]
    first = drawing[0] if drawing else (pages[0] if pages else None)
    return first if type(first) is int and first > 0 else None


def render_parts_report(manifest, rows, *, linked=False, cancel=None):
    """Return searchable PDF bytes and the same report as HTML."""
    title = str(manifest.get('report_title') or 'All Parts')
    outline_only = manifest.get('search_scope', {}).get('kind') == 'outline'
    scope = (
        'Outline components, NP parts first'
        if outline_only
        else 'Complete source inventory'
    )
    coverage = (
        'Only components linked to NP labels or printed outline callouts are searched. '
        'Unlinked NP entries remain visible for review.'
        if outline_only
        else 'All collected BOM items and enclosure parts-list occurrences are retained, '
        'including relays, fuses, hardware and accessories. These lists can overlap; '
        'source entries are not distinct purchased parts.'
    )
    catalogue = {}
    for row in rows:
        for candidate in row['references']:
            check_search_cancel(cancel)
            name = candidate['bundle_path']
            if name not in catalogue:
                with reading_pdf(candidate['path']) as reference:
                    pages = len(reference)
                catalogue[name] = dict(
                    first_page=_open_page(candidate),
                    id=f'D{len(catalogue) + 1:03}',
                    filename=Path(
                        candidate.get('original_path') or candidate['path']
                    ).name,
                    pages=pages,
                )
            candidate['page_count'] = catalogue[name]['pages']
    counts = Counter(row['origin'] for row in rows)
    available = Counter(row['origin'] for row in rows if row['references'])
    linked_rows = sum(bool(row['references']) for row in rows)
    missing = Counter(
        row['origin'] for row in rows if row['pdf_status'] == 'No PDF found'
    )
    labels = sum(row['pdf_status'] == OUTLINE_LABEL for row in rows)
    records = {
        str(record['id']): record for record in manifest.get('records', [])
    }
    html = [
        '<h1>' + escape(title) + '</h1>',
        '<p class="subtitle">' + scope + ' and matched PDF references</p>',
        _table(
            [],
            [
                [
                    f'<b>{len(rows)}</b><br>Source entries',
                    f'<b>{linked_rows}</b><br>PDF available',
                    f'<b>{sum(missing.values())}</b><br>No PDF found',
                    f'<b>{len(catalogue)}</b><br>Reference PDFs',
                ]
            ],
            [25, 25, 25, 25],
            css_class='summary',
        ),
        f'<p class="muted">{len(rows)} source entries; {len(catalogue)} reference PDFs. '
        + coverage
        + (
            f' {labels} outline labels have no part number and are not counted as missing PDFs.'
            if labels
            else ''
        )
        + '</p>',
        '<h2>Source coverage</h2>',
        _table(
            ['Source list', 'Entries', 'PDF available', 'No PDF found'],
            [
                [
                    escape(origin),
                    str(count),
                    str(available[origin]),
                    str(missing[origin]),
                ]
                for origin, count in counts.items()
            ],
            [46, 18, 18, 18],
        ),
        '<h2>How to review</h2>',
        '<p>Click a document ID such as <b>D001</b> to open its PDF. '
        'Network links need access to the original folders. Reference files are '
        'listed once in the catalogue at the end.</p>'
        if linked
        else '<p>Extract the ZIP, then click a document ID such as <b>D001</b> '
        'to open its PDF. Every reference file is listed in the catalogue.</p>',
        '<p><b>PDF available</b> means a reference was found; '
        '<b>Needs review</b> requires checking the model, revision and applicability. '
        '<b>No PDF found</b> means a drawing is still needed. '
        f'<b>{OUTLINE_LABEL}</b> is outline text without a part number; link it to a BOM part to search. '
        'PDF links do not approve '
        'dimensions or physical fit.</p>',
        '<p class="muted">Quantities belong to each source row; overlapping lists '
        'are not added together. Duplicate BOM lists are counted once.</p>',
    ]
    if any(
        c.get('dimension_review_required')
        for row in rows
        for c in row['references']
    ):
        html.append(
            '<p class="review">* Part reference; dimensions require manual review. Check units, model and mounting details.</p>'
        )
    for group_number, origin in enumerate(counts):
        check_search_cancel(cancel)
        html.append(
            ('<h2 class="section">' if group_number == 0 else '<h2>')
            + escape(origin)
            + '</h2>'
        )
        table_rows = []
        for row in rows:
            if row['origin'] != origin:
                continue
            refs = [
                '<span class="status">' + escape(row['pdf_status']) + '</span>'
            ]
            if row.get('report_skip_reason') and not row[
                'report_skip_reason'
            ].startswith('No qualifying part PDF found'):
                refs.append(escape(row['report_skip_reason']))
            links = []
            for candidate in row['references']:
                name = candidate['bundle_path']
                pages = (
                    candidate.get('pages_hint')
                    or candidate.get('identity_pages')
                    or candidate.get('dimension_pages')
                    or []
                )
                page_text = ', '.join(map(str, pages)) or 'review pages'
                href = name
                first = _open_page(candidate)
                if linked and first:
                    href += f'#page={first}'
                links.append(
                    f'<a href="{escape(href, quote=True)}">{catalogue[name]["id"]}'
                    + (
                        '*'
                        if candidate.get('dimension_review_required')
                        else ''
                    )
                    + ' p. '
                    + escape(page_text)
                    + '</a>'
                )
            if links:
                refs.append('; '.join(links))
            for candidate in row['references']:
                for evidence in candidate.get('dimension_evidence', []):
                    refs.append(escape(f"p. {evidence['page']}: {evidence['text']} — {evidence['status']}"))
            record = records.get(str(row['id']), {})
            # Source checks cite both pages; the exclusion note is the fallback.
            conflicts = list(dict.fromkeys(
                c for c in record.get('source_conflicts') or [] if c
            )) or (
                [record['verification_excluded_reason']]
                if record.get('verification_excluded_reason') else []
            )
            if record.get('not_in_bom'):
                refs.append('<b class="review">Not in BOM</b>')
            for conflict in conflicts:
                refs.append('<b class="review">Source conflict:</b> ' + escape(conflict))
            if row['review_status']:
                refs.append(
                    '<b class="review">' + escape(row['review_status']) + '</b>'
                )
            tags = record.get('outline_tags') or []
            description = str(row['description'])
            prefix = ', '.join(tags) + ': '
            if tags and description.startswith(prefix):
                description = description[len(prefix) :]
            location = str(row['location']).strip()
            source = []
            if str(row['quantity']).strip():
                source.append('Qty ' + str(row['quantity']))
            if str(row['item']).strip():
                source.append('Item ' + str(row['item']))
            if str(row['page']).strip():
                source.append('Source p. ' + str(row['page']))
            context = (
                '<b>'
                + escape(', '.join(tags) or location or 'Source entry')
                + '</b>'
            )
            if tags and location and location != ', '.join(tags):
                context += '<br>' + escape(location)
            context += (
                '<br><span class="muted">'
                + escape(' | '.join(source))
                + '</span>'
            )
            part = ''
            if str(row['part_number']).strip():
                part = (
                    '<span class="identifier">'
                    + escape(str(row['part_number']))
                    + '</span><br>'
                )
            table_rows.append(
                [
                    context,
                    part + escape(description),
                    escape(str(row['manufacturer_info'])),
                    '<br>'.join(refs),
                ]
            )
        html.append(
            _table(
                [
                    'Outline / location / source',
                    'Part / description',
                    'Manufacturer / model',
                    'PDF / review',
                ],
                table_rows,
                [22, 34, 24, 20],
            )
        )
    nodes = manifest.get('outline_nodes') or []
    if outline_only:
        report_tags = {
            tag
            for record in manifest.get('records', [])
            for tag in record.get('outline_tags', [])
        }
        if report_tags:
            nodes = [
                node
                for node in nodes
                if node.get('tag') in report_tags
                or node.get('display_tag') in report_tags
            ]
    if nodes:
        html.append('<h2 class="section">Outline tag index</h2>')
        html.append(
            '<p>Outline labels used in this report. Full extracted outline data stays in the embedded inventory. '
            'Unspecified details remain Needs review; these entries add no purchased quantities.</p>'
            if outline_only
            else '<p>All extracted outline entries. Unspecified details remain Needs review; these entries add no purchased quantities.</p>'
        )
        html.append(
            _table(
                [
                    'Outline tag / parent',
                    'Description',
                    'Detail / source page',
                ],
                [
                    [
                        '<b>'
                        + escape(
                            str(node.get('display_tag') or node.get('tag', ''))
                        )
                        + '</b>'
                        + (
                            ' (' + escape(str(node['parent_tag'])) + ')'
                            if node.get('parent_tag')
                            else ''
                        ),
                        escape(
                            str(
                                node.get('description')
                                or node.get('nameplate', {}).get('text', '')
                            )
                        ),
                        escape(str(node.get('detail') or 'Needs review'))
                        + ' | <span class="muted">p. '
                        + escape(
                            str(
                                (
                                    node.get('source')
                                    or node.get('nameplate', {}).get('source')
                                    or {}
                                ).get('page', '')
                            )
                        )
                        + '</span>',
                    ]
                    for n, node in enumerate(nodes, 1)
                ],
                [22, 56, 22],
                css_class='compact',
            )
        )
    html.append('<h2 class="section">Reference PDF catalogue</h2>')
    html.append(
        '<p>Reference files are listed once by SHA-256. Shared catalogues '
        'can support multiple rows; their exact variants still require review.</p>'
    )
    html.append(
        _table(
            ['PDF ID', 'Reference filename', 'Pages'],
            [
                [
                    entry['id'],
                    # Same page as the row link, not the PDF's cover page.
                    '<a href="'
                    + escape(
                        name
                        + (
                            f'#page={entry["first_page"]}'
                            if linked and entry['first_page']
                            else ''
                        ),
                        quote=True,
                    )
                    + f'">{escape(entry["filename"])}</a>',
                    str(entry['pages']),
                ]
                for name, entry in catalogue.items()
            ],
            [10, 80, 10],
        )
    )
    html.append('<h2>Source files and coverage</h2><ul>')
    for source in manifest['sources']:
        html.append(
            '<li>'
            + escape(Path(source.get('original_path') or source['path']).name)
            + '<br>SHA-256: '
            + escape(source['sha256'])
            + '</li>'
        )
    html.append(
        '</ul><p>This inventory covers the supplied source lists. It does '
        'not certify that those documents capture every as-built component.</p>'
    )
    search = manifest.get('text_search', {})
    online = manifest.get('online_search', {})
    if manifest.get('search_stages'):
        html.append(
            _table(
                [
                    'Search stage',
                    'Rows searched',
                    'With dimensions',
                    'Still seeking dimensions',
                ],
                [
                    [
                        escape(stage['name']),
                        str(stage['parts_searched']),
                        str(stage['parts_found']),
                        str(stage['unresolved']),
                    ]
                    for stage in manifest['search_stages']
                ],
                [46, 18, 18, 18],
            )
        )
    html.append(
        f'<p>Search coverage: {manifest.get("indexed_pdfs", 0):,} indexed PDF paths; '
        f'{search.get("cached_documents_checked", 0):,} cached documents checked; '
        f'{online.get("cached_pdfs", 0)} downloaded PDFs checked locally; '
        f'{online.get("downloaded", 0)} new public PDFs retrieved. '
        'Counts describe this run and change as the library grows. '
        'Supplier aliases and downloads remain subject to manual review.</p>'
    )
    notes = [*manifest.get('delivery_notes', []), *manifest.get('errors', [])]
    notes.extend(
        issue['message'] for issue in manifest.get('source_issues', [])
    )
    if notes:
        html.append('<h2>Review notes</h2><ul>')
        html.extend(
            '<li>' + escape(str(note)) + '</li>'
            for note in dict.fromkeys(notes)
        )
        html.append('</ul>')
    text = ''.join(html)
    story = pymupdf.Story(text, user_css=REPORT_CSS)
    page_rect = pymupdf.Rect(0, 0, 842, 595)
    with story.write_with_links(
        lambda n, filled: (page_rect, pymupdf.Rect(29, 24, 813, 560), None)
    ) as document:
        for number, page in enumerate(document, 1):
            check_search_cancel(cancel)
            page.insert_text(
                (29, 578),
                f'{"Outline parts" if outline_only else "All supplied parts lists"} | PDF references require review',
                fontsize=7,
                color=(0.30, 0.40, 0.45),
            )
            page.insert_textbox(
                pymupdf.Rect(665, 569, 813, 587),
                f'Page {number} of {len(document)}',
                fontsize=7,
                align=pymupdf.TEXT_ALIGN_RIGHT,
                color=(0.30, 0.40, 0.45),
            )
        document.set_metadata(
            dict(
                title=title,
                subject=scope + ' and PDF references',
            )
        )
        return document.tobytes(garbage=4, deflate=True), text


def reference_path(candidate):
    path = Path(candidate.get('original_path') or candidate['path'])
    if not path.is_absolute() or path.suffix.lower() != '.pdf':
        raise ValueError(
            'Reference links must point to an absolute PDF file location.'
        )
    return path


def link_reference_files(document, rows, *, cancel=None):
    """Open a separate local/network PDF, preserving each row's page hint."""
    references = {}
    for row in rows:
        for candidate in row['references']:
            references.setdefault(candidate['bundle_path'], candidate)
    for page in document:
        for xref, kind, *_ in page.annot_xrefs():
            check_search_cancel(cancel)
            if kind != pymupdf.PDF_ANNOT_LINK:
                continue
            _, uri = document.xref_get_key(xref, 'A/URI')
            name, _, fragment = uri.partition('#page=')
            candidate = references.get(name)
            if candidate is None:
                continue
            path = reference_path(candidate)
            number = int(fragment) if fragment.isdigit() else 1
            if not 1 <= number <= candidate['page_count']:
                number = 1
            uri = pymupdf.get_pdf_str(path.as_uri() + f'#page={number}')
            document.xref_set_key(
                xref,
                'A',
                f'<< /S /URI /URI {uri} >>',
            )
