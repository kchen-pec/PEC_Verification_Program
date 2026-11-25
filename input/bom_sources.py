"""Read multiple BOMs through one cached PDF, retaining original row provenance."""

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from input.pdf_dimensions import file_digest


BUNDLE_DIR = Path(tempfile.gettempdir()) / 'PanelPartVerification' / 'bom-bundles'


def is_bundle(path):
    return bool(path) and Path(os.path.abspath(path)).parent == BUNDLE_DIR


def _key(sources):
    return hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()


def _validate_sources(sources):
    if not isinstance(sources, list) or len(sources) < 2:
        raise ValueError('Choose both original BOM PDFs again.')
    next_page, seen = 1, set()
    for source in sources:
        if (not isinstance(source, dict) or not isinstance(source.get('path'), str)
            or not os.path.isabs(source['path']) or is_bundle(source['path'])
            or not re.fullmatch(r'[a-f0-9]{64}', str(source.get('sha256', '')))
            or type(source.get('page_count')) is not int or source['page_count'] < 1
            or type(source.get('start_page')) is not int or source['start_page'] != next_page):
            raise ValueError('Invalid original BOM source information.')
        key = os.path.normcase(source['path'])
        if key in seen:
            raise ValueError('A BOM PDF was included more than once.')
        seen.add(key)
        next_page += source['page_count']
    return sources


def _manifest(path):
    if not is_bundle(path):
        return None
    data = json.loads(Path(path).with_suffix('.json').read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('Invalid combined BOM source information.')
    sources = _validate_sources(data.get('sources'))
    if data.get('version') != 1 or Path(path).stem != _key(sources) or not re.fullmatch(r'[a-f0-9]{64}', str(data.get('pdf_sha256', ''))):
        raise ValueError('Invalid combined BOM cache. Add the original BOM PDFs again.')
    return data


def bundle_sources(path):
    data = _manifest(path)
    return data['sources'] if data else []


def bom_paths(path):
    return [source['path'] for source in bundle_sources(path)] if is_bundle(path) else [str(path)] if path else []


def verify_bundle(path):
    data = _manifest(path)
    for source in data['sources'] if data else []:
        if file_digest(source['path']) != source['sha256']:
            raise ValueError(f"BOM changed: {source['path']}. Run the workflow again to refresh both BOMs.")
    return data['pdf_sha256'] if data else None


def _write(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def prepare_bom(paths):
    import pymupdf

    originals, seen = [], set()
    for path in paths:
        for original in bom_paths(path):
            absolute = os.path.abspath(original)
            key = os.path.normcase(absolute)
            if key not in seen:
                originals.append(absolute)
                seen.add(key)
    if not originals:
        return ''
    sources, next_page = [], 1
    for original in originals:
        digest = file_digest(original)
        with pymupdf.open(original) as document:
            if document.needs_pass or not document.is_pdf or not len(document):
                raise ValueError(f'Choose a readable, unencrypted BOM PDF: {original}')
            sources.append({'path': original, 'sha256': digest, 'start_page': next_page, 'page_count': len(document)})
            next_page += len(document)
    if len(originals) == 1:
        return originals[0]
    target = BUNDLE_DIR / (_key(sources) + '.pdf')
    if target.is_file():
        try:
            if bundle_sources(target) == sources:
                file_digest(target)
                with pymupdf.open(target) as document:
                    if len(document) == next_page - 1:
                        return str(target)
        except (OSError, ValueError, RuntimeError):
            pass
    with pymupdf.open() as combined:
        for source in sources:
            with pymupdf.open(source['path']) as document:
                combined.insert_pdf(document)
        combined.set_metadata({'title': 'Combined mechanical and electrical BOMs', 'creator': 'PEC'})
        data = combined.tobytes(garbage=4, deflate=True, no_new_id=True)
    for source in sources:
        if file_digest(source['path']) != source['sha256']:
            raise ValueError('A BOM changed while combining files. Add the PDFs again.')
    target.parent.mkdir(parents=True, exist_ok=True)
    _write(target.with_suffix('.json'), json.dumps({'version': 1, 'sources': sources, 'pdf_sha256': hashlib.sha256(data).hexdigest()}).encode())
    _write(target, data)
    return str(target)


def refresh_bom(variable):
    if is_bundle(variable.get()):
        path = prepare_bom(bom_paths(variable.get()))
        if path != variable.get():
            variable.set(path)


def bom_metadata(path, digest=None):
    result = {'path': str(path), 'sha256': digest or file_digest(path)}
    sources = bundle_sources(path)
    if sources:
        result['sources'] = sources
    return result


def restore_bom(metadata):
    sources = metadata.get('sources')
    if sources is None:
        if is_bundle(metadata['path']):
            raise ValueError('Combined BOM is missing its original source information.')
        return
    _validate_sources(sources)
    target = BUNDLE_DIR / (_key(sources) + '.pdf')
    if Path(metadata['path']) != target:
        # shortcut: cached BOM paths are local; add the original PDFs again on another computer.
        raise ValueError('Combined BOM belongs to a different local cache. Add the original BOM PDFs again.')
    if target.is_file():
        try:
            if bundle_sources(target) == sources and file_digest(target) == metadata['sha256']:
                return
        except (OSError, ValueError, RuntimeError):
            pass
    if prepare_bom([source['path'] for source in sources]) != str(target) or file_digest(target) != metadata['sha256']:
        raise ValueError('Combined BOM changed; rerun the workflow.')


def row_source(row):
    source = row.get('bom_source')
    return f"{Path(source['path']).name} page {source['page']}" if source else f"page {row['page']}"
