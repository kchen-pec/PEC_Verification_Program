"""Bounded public-model lookup; downloaded PDFs remain unapproved references."""

from copy import deepcopy
import hashlib
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
import xml.etree.ElementTree as ET

from comparison.online_pdf import HtmlPage, page_identity, fetch_url, valid_web_url
from input.bom_lookup import _compact, is_stock_number, supplier_identities
from input.part_pdf_sources import MANUFACTURER_PDFS
from input.pdf_dimensions import file_digest
from input.pdf_search import search_pdf_text
from input.pdf_catalogue import check_search_cancel
from output.serialization import atomic_write
from input.pdf_folder_index import write_snapshot
from comparison.pdf_choices import manufacturer_model_match, part_number_match
from comparison.all_parts import apply_rejections, inspect_references, reference_candidates, settled_references, validate_sources
from input.pdf_open import reading_pdf


class _SearchPage(HtmlPage):

    def __init__(self, body):
        self.result_links, self.anchor = [], None
        super().__init__(body)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == 'a':
            self.anchor = [dict(attrs).get('href', ''), []]

    def handle_data(self, data):
        super().handle_data(data)
        if self.anchor is not None:
            self.anchor[1].append(data)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == 'a' and self.anchor is not None:
            self.result_links.append((self.anchor[0], ' '.join(self.anchor[1])))
            self.anchor = None


def public_model_query(row):
    brand, model = supplier_identities(row.get('manufacturer_info', ''))[-1]
    # Only public supplier identity goes to a search engine. Stock numbers,
    # project descriptions, device tags and locations stay on this computer.
    if (
        not brand
        or len(_compact(model)) < 4
        or not any(c.isdigit() for c in model)
    ):
        return None
    if is_stock_number(model):
        return None
    return ' '.join(
        (
            brand.replace('"', ''),
            '"' + model.replace('"', '') + '"',
            'datasheet PDF',
        )
    )


def search_public_pdfs(query, *, fetch=fetch_url):
    links, errors, result_count = [], [], 0
    quoted = re.search(r'"([^"]+)"', query)
    model = _compact(quoted.group(1) if quoted else query.split()[0])
    for search_url in (
        'https://html.duckduckgo.com/html/?' + urlencode(dict(q=query)),
        'https://www.google.com/search?' + urlencode(dict(q=query, gbv='1')),
        'https://www.bing.com/search?' + urlencode(dict(q=query, format='rss')),
    ):
        try:
            final, body = fetch(search_url)
            if not valid_web_url(final):
                raise ValueError('Unsupported search redirect')
            try:
                xml = ET.fromstring(body)
                if xml.tag.lower() not in {'rss', 'feed'}:
                    raise ET.ParseError('HTML response')
                urls = [
                    (
                        item.findtext('link', ''),
                        item.findtext('title', '')
                        + ' '
                        + item.findtext('description', ''),
                    )
                    for item in xml.findall('.//item')
                ]
            except ET.ParseError:
                urls = _SearchPage(body).result_links
            result_count += len(urls)
            for link, title in urls:
                parsed = urlsplit(urljoin(final, link))
                if (
                    parsed.hostname in {'www.google.com', 'google.com'}
                    and parsed.path == '/url'
                ):
                    parameters = parse_qs(parsed.query)
                    link = (
                        parameters.get('q') or parameters.get('url') or ['']
                    )[0]
                elif (parsed.hostname or '').endswith('duckduckgo.com'):
                    link = (parse_qs(parsed.query).get('uddg') or [''])[0]
                host = urlsplit(link).hostname or ''
                if (
                    model in _compact(title + ' ' + link)
                    and valid_web_url(link)
                    and not any(
                        host == h or host.endswith('.' + h)
                        for h in (
                            'google.com',
                            'bing.com',
                            'microsoft.com',
                            'duckduckgo.com',
                        )
                    )
                ):
                    links.append(link)
            if any(
                urlsplit(link).path.lower().endswith('.pdf') for link in links
            ):
                break
        except (OSError, ValueError) as error:
            errors.append(str(error))
    if not links:
        # A blocked search (CAPTCHA, 429) looks like "no results" unless we count them.
        reason = (
            'Search results were found, but none mention this model.'
            if result_count
            else 'The search engines returned no results at all, so they may be blocking automatic search.'
        )
        raise ValueError(
            reason
            + ' Find the PDF yourself and add it with Add PDF. '
            + '; '.join(errors)
        )
    return sorted(
        dict.fromkeys(links),
        key=lambda link: not urlsplit(link).path.lower().endswith('.pdf'),
    )[:5]


def download_missing_pdfs(
    result,
    directory,
    cache_path,
    *,
    search=search_public_pdfs,
    fetch=fetch_url,
    cancel=None,
    progress=None,
    bom_path=None,
    review_store=None,
):

    validate_sources(result, cancel=cancel)
    updated = deepcopy(result)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    unresolved = [r for r in updated['records'] if not settled_references(r)]
    cached = list(directory.glob('*.pdf')) if unresolved else []
    cached_digests = {}
    updated['errors'].extend(
        search_pdf_text(
            unresolved,
            cached,
            cache_path,
            include_excluded=True,
            allow_model_ocr=False,
            reference_only=True,
            cancel=cancel,
            progress=progress,
            source_digests=cached_digests,
        )
    )
    cached_paths = {str(p) for p in cached}
    updated['errors'].extend(
        inspect_references(
            [
                dict(
                    bom=r['bom'],
                    candidates=[
                        c for c in r['candidates'] if c['path'] in cached_paths
                    ],
                )
                for r in unresolved
            ],
            cache_path,
            cancel=cancel,
            progress=progress,
            source_digests=cached_digests,
        )
    )
    stats = updated['online_search'] = dict(
        cached_pdfs=len(cached),
        queries=0,
        downloaded=0,
    )
    grouped = {}
    for record in updated['records']:
        row = record['bom']
        if any(
            part_number_match(c, row) or manufacturer_model_match(c, row)
            for c in reference_candidates(record)
        ):
            continue
        query = public_model_query(row)
        if query:
            grouped.setdefault(query, []).append(record)
    for number, (query, records) in enumerate(grouped.items(), 1):
        check_search_cancel(cancel)
        if progress:
            progress(
                f'Finding public part PDFs {number}/{len(grouped)}: {query}'
            )
        seen, found = set(), False
        try:
            urls = list(
                dict.fromkeys(
                    url
                    for brand, model in supplier_identities(
                        records[0]['bom'].get('manufacturer_info', '')
                    )
                    if (
                        url := MANUFACTURER_PDFS.get(
                            (_compact(brand), _compact(model))
                        )
                    )
                )
            )
            searched = False
            # shortcut: five public leads and two PDF links per product page;
            # use Attach web link for sites that require login or browser JS.
            while not found:
                check_search_cancel(cancel)
                if not urls:
                    if searched:
                        break
                    searched = True
                    stats['queries'] += 1
                    urls = list(search(query))[:5]
                    if not urls:
                        break
                url = urls.pop(0)
                if found or url in seen or not valid_web_url(url):
                    continue
                seen.add(url)
                try:
                    final, body = fetch(url)
                    if not valid_web_url(final):
                        raise ValueError('Unsupported document redirect')
                    check_search_cancel(cancel)
                    if not body.lstrip().startswith(b'%PDF-'):
                        page = HtmlPage(body)
                        if len(seen) > 5 or not page_identity(
                            records[0]['bom'], ' '.join(page.text)
                        ):
                            continue
                        for link in [
                            urljoin(final, link)
                            for link in page.links
                            if any(
                                term in link.lower()
                                for term in (
                                    '.pdf',
                                    '/datasheets/',
                                    '/download',
                                )
                            )
                        ][:2]:
                            if valid_web_url(link) and link not in seen:
                                urls.append(link)
                        continue
                    with reading_pdf(stream=body, filetype='pdf') as document:
                        if document.needs_pass or not len(document):
                            continue
                        pages = []
                        for page in document:
                            check_search_cancel(cancel)
                            pages.append(page.get_text())
                    identifier = page_identity(records[0]['bom'], '\n'.join(pages))
                    if not identifier:
                        continue
                    digest = hashlib.sha256(body).hexdigest()
                    path = directory / (digest + '.pdf')
                    if (
                        path.exists()
                        and hashlib.sha256(path.read_bytes()).hexdigest()
                        != digest
                    ):
                        raise ValueError(
                            'Downloaded PDF cache was modified; remove the damaged cached file and retry'
                        )
                    if not path.exists():
                        atomic_write(path, lambda stream: stream.write(body))
                    candidate = dict(
                        path=str(path),
                        score=100,
                        reason='Exact supplier identifier found in downloaded PDF; review revision and fit',
                        evidence='native PDF text',
                        matched_terms=[identifier],
                        pages_hint=[
                            n
                            for n, text in enumerate(pages, 1)
                            if page_identity(records[0]['bom'], text)
                        ],
                        source_url=final,
                        verified=False,
                    )
                    inspected = dict(
                        bom=records[0]['bom'], candidates=[candidate]
                    )
                    updated['errors'].extend(
                        inspect_references(
                            [inspected], cache_path, cancel=cancel
                        )
                    )
                    if not reference_candidates(inspected):
                        continue
                    for record in records:
                        if page_identity(record['bom'], '\n'.join(pages)):
                            record['candidates'].insert(0, deepcopy(candidate))
                    write_snapshot(
                        path.with_suffix('.json'),
                        dict(url=final, sha256=digest, identifier=identifier),
                        cancel,
                    )
                    found = True
                    stats['downloaded'] += 1
                except (OSError, ValueError, RuntimeError) as error:
                    updated['errors'].append(f'{url}: {error}')
        except (OSError, ValueError, RuntimeError) as error:
            updated['errors'].append(
                f'Public PDF search unavailable for {query}: {error}'
            )
    validate_sources(updated, cancel=cancel)
    # Same store and project key as the BOM search, so saved rejections and
    # reviews survive and also apply to the newly downloaded PDFs.
    try:
        apply_rejections(
            updated,
            store=review_store or directory.parent / 'reviewed-pdfs.sqlite',
            project_key=file_digest(bom_path) if bom_path else '',
            cancel=cancel,
        )
    except (OSError, ValueError, sqlite3.DatabaseError) as error:
        updated['errors'].append(f'Saved PDF rejections unavailable: {error}')
    remaining = sum(not reference_candidates(r) for r in unresolved)
    updated.setdefault('search_stages', []).append(
        dict(
            name='Manufacturer sources',
            parts_searched=len(unresolved),
            parts_found=len(unresolved) - remaining,
            unresolved=remaining,
        )
    )
    return updated
