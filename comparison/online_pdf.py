"""Review-only web references for BOM parts without a usable local PDF."""

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import ipaddress
import re
from pathlib import Path
import socket
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from comparison.pdf_choices import visible_pdf_choices
from comparison.parts_view import description_tokens, matches_device_tag
from input.bom_lookup import _manufacturer_parts, _brand_names, _text_pattern, _type_pattern, _compact, supplier_identities
from input.pdf_dimensions import PdfExtractionCancelled


def valid_web_url(url):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ''
        if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None, 443):
            return False
        if '.' not in host or host.endswith(('.local', '.localhost')):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return True
    except (ValueError, TypeError):
        return False


def _public_url(url):
    if not valid_web_url(url):
        raise ValueError('Only public HTTPS document URLs are supported')
    addresses = socket.getaddrinfo(urlsplit(url).hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(address[4][0]).is_global for address in addresses):
        raise ValueError('Document URL resolves to a non-public address')


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, url):
        _public_url(url)
        return super().redirect_request(request, fp, code, message, headers, url)


def fetch_url(url, *, limit=12 * 1024 * 1024):
    _public_url(url)
    request = Request(url, headers={'User-Agent': 'PEC-PartReference/1.0', 'Accept-Encoding': 'identity'})
    with build_opener(_Redirect()).open(request, timeout=10) as response:
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError('Online document exceeds download limit')
        return response.geturl(), body


class _Page(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.text, self.links, self.hidden = [], [], 0
        self.feed(body.decode('utf-8', errors='replace'))

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style'}:
            self.hidden += 1
        if tag == 'a':
            self.links.extend(value for name, value in attrs if name == 'href' and value)

    def handle_endtag(self, tag):
        if tag in {'script', 'style'} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)


def missing_local_pdf(item):
    choices = visible_pdf_choices(item['candidates'], show_more=True,
                                  part_drawings_only=True, bom=item['bom'])
    return not any(Path(candidate['path']).is_file() for _, candidate in choices)


def _identity(row, text):
    for brand, model in supplier_identities(row.get('manufacturer_info', '')):
        if len(_compact(model)) >= 4 and _type_pattern(model).search(text.upper()):
            if not brand or any(_text_pattern(name).search(text.upper()) for name in _brand_names(brand)):
                return model
    part = row.get('part_number', '').strip()
    if len(_compact(part)) >= 4 and sum(c.isdigit() for c in part) >= 2 and _type_pattern(part).search(text.upper()):
        return part
    return None


def find_online_reference(row, url, *, fetch=fetch_url, cancel=None):
    import pymupdf

    part = row.get('part_number', '').strip()
    seen = set()

    def cancelled():
        if cancel is not None and cancel.is_set():
            raise PdfExtractionCancelled('Online PDF search canceled')

    def inspect(url):
        cancelled()
        if url in seen or not valid_web_url(url):
            return None, []
        seen.add(url)
        final_url, body = fetch(url)
        if not valid_web_url(final_url):
            raise ValueError('Unsupported document redirect')
        cancelled()
        if body.lstrip().startswith(b'%PDF-'):
            with pymupdf.open(stream=body, filetype='pdf') as document:
                if document.needs_pass:
                    return None, []
                # shortcut: inspect the first 40 pages; expand for longer catalogs when needed.
                text = '\n'.join(document[n].get_text() for n in range(min(len(document), 40)))
            kind, links = 'pdf', []
        else:
            page = _Page(body)
            text, kind = ' '.join(page.text), 'product_page'
            links = [urljoin(final_url, link) for link in page.links
                     if urlsplit(urljoin(final_url, link)).path.lower().endswith('.pdf')][:2]
        matched = _identity(row, text)
        if not matched:
            return None, []
        return {'url': final_url, 'kind': kind, 'matched_identifier': matched,
                'sha256': hashlib.sha256(body).hexdigest(), 'verified': False,
                'checked_at': datetime.now(timezone.utc).isoformat(),
                'part_number': part, 'manufacturer_info': row.get('manufacturer_info', '')}, links

    reference, links = inspect(url)
    if not reference or reference['kind'] == 'pdf':
        return reference
    for link in links:
        try:
            pdf, _ = inspect(link)
            if pdf and pdf['kind'] == 'pdf':
                return pdf
        except PdfExtractionCancelled:
            raise
        except (OSError, ValueError, RuntimeError):
            continue
    return reference


def browser_search_reference(row):
    brand, model = _manufacturer_parts(row.get('manufacturer_info', ''))
    part = row['part_number']
    model = re.sub(r'(?<=[-/])\s+(?=[A-Za-z0-9])', '', model).strip()
    identifier = model if len(_compact(model)) >= 4 and not re.match(r'^(?:W[ -]*\d|73[ -]+\d)', model, re.I) else ''
    identity_query = f'"{identifier.replace(chr(34), "")}"' if identifier else ''
    description = ' '.join(row.get('description', '').split())
    remarks = ' '.join((row.get('remarks') or row.get('location') or row.get('device') or '').split())
    for value in (part, model):
        if re.match(r'^(?:W[ -]*\d|73[ -]+\d)', value, re.I):
            pattern = _text_pattern(value)
            description = pattern.sub(' ', description)
            remarks = pattern.sub(' ', remarks)
    description, remarks = ' '.join(description.split()), ' '.join(remarks.split())
    if not (identity_query or description):
        raise ValueError('No public manufacturer model or description available. Select a specific part with public identity information.')
    query = ' '.join(value for value in (identity_query, brand, description, remarks, 'datasheet PDF') if value)
    return {'url': 'https://www.google.com/search?' + urlencode({'q': query}),
            'kind': 'search', 'matched_identifier': identifier, 'sha256': '',
            'verified': False, 'checked_at': datetime.now(timezone.utc).isoformat(),
            'part_number': part, 'manufacturer_info': row.get('manufacturer_info', '')}


def equipment_search_rows(project, description):
    """Find search context in BOM remarks/material rows without assigning ownership."""
    selected = description_tokens(description)
    if not selected:
        return []
    rows = [item['bom'] for item in project['items']]
    rows += [result['material'] for result in (project.get('material_report') or {}).get('results', []) if result.get('material')]
    matches = {}
    exact = {}
    tagged = {}
    for row in rows:
        remarks = row.get('remarks') or row.get('location') or row.get('device') or ''
        if not row.get('manufacturer_info', '').strip():
            continue
        brand, model = _manufacturer_parts(row['manufacturer_info'])
        key = (_compact(brand), _compact(model)) if model else (_compact(brand), _compact(row.get('description', '')), _compact(remarks))
        if selected <= description_tokens(row.get('description', '') + ' ' + remarks):
            matches.setdefault(key, row)
            if selected == description_tokens(row.get('description', '')):
                exact.setdefault(key, row)
        if matches_device_tag(description, row):
            tagged.setdefault(key, row)
    return list((exact or matches or tagged).values())


def attach_online_reference(project, item_id, url, *, progress=None, cancel=None, fetch=fetch_url):
    result = deepcopy(project)
    item = next((item for item in result['items'] if item['id'] == item_id), None)
    if item is None:
        raise ValueError('Choose a current BOM part')
    if not missing_local_pdf(item):
        raise ValueError('This part already has a local PDF reference')
    if progress:
        progress(f"Checking online reference for {item['bom']['part_number']}...")
    reference = find_online_reference(item['bom'], url, fetch=fetch, cancel=cancel)
    if reference is None:
        raise ValueError('No exact part number or manufacturer/model found at this link. Choose the exact product page or PDF; no placeholder was approved.')
    item['online_reference'] = reference
    return result
