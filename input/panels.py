"""Keep independently extracted panel sheets and their source identities intact."""

from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from input.pdf_dimensions import file_digest


def detail_sort_key(name):
    """Order drawing letters A-Z, AA-AZ, BA, keeping sheet suffixes together."""
    match = re.match(r'^(?:DETAIL\s+([A-Z]+)(?=$|[\s\[])|([A-Z]+)$)', name, re.I)
    if match:
        letters = (match[1] or match[2]).upper()
        return (0, len(letters), letters, name.casefold())
    return (1, 0, '', name.casefold())


def panel_digest(paths):
    """Single-file reports retain their existing digest format."""
    if isinstance(paths, (str, Path)):
        paths = [paths]
    sources = [(str(Path(p).resolve()), file_digest(p)) for p in paths]
    if len(sources) == 1:
        return sources[0][1]
    return hashlib.sha256(json.dumps(sources).encode('utf-8')).hexdigest()


def validate_panel_sources(panel):
    for source in panel.get('sources', []):
        if file_digest(source['cad_file']) != source['sha256']:
            raise ValueError(
                'Panel DXF changed during verification; run comparison again'
            )


def panel_coverage(paths):
    """Flag unloaded sibling sheets without silently adding drawing inputs."""
    loaded = {Path(path).resolve() for path in paths}
    unchecked, issues = set(), []
    for path in loaded:
        pattern = re.sub(
            r'(?<![A-Za-z0-9])SHEET[ _-]*\d+(?![A-Za-z0-9])',
            'SHEET#',
            path.stem,
            flags=re.I,
        )
        if pattern == path.stem:
            continue
        try:
            for sibling in path.parent.glob('*.dxf'):
                if (
                    re.sub(
                        r'(?<![A-Za-z0-9])SHEET[ _-]*\d+(?![A-Za-z0-9])',
                        'SHEET#',
                        sibling.stem,
                        flags=re.I,
                    ).casefold()
                    == pattern.casefold()
                ):
                    if sibling.resolve() not in loaded:
                        unchecked.add(str(sibling.resolve()))
        except OSError as error:
            issues.append(f'Could not check sibling sheets: {error}')
    return {
        'loaded_sources': sorted(str(path) for path in loaded),
        'unchecked_sources': sorted(unchecked),
        'issues': issues,
        'coverage_confirmed': False,
    }


def combine_panel_details(drawings):
    """Combine detail groups without pooling coordinates, units or requirements."""
    combined = deepcopy(drawings[0])
    combined['details'] = {}
    combined['sources'] = [deepcopy(d['source']) for d in drawings]
    combined['coverage'] = panel_coverage(
        source['cad_file'] for source in combined['sources']
    )
    counts = Counter(name for d in drawings for name in d['details'])
    for drawing in drawings:
        source = drawing['source']
        for name, detail in drawing['details'].items():
            key = name
            if counts[name] > 1:
                key = f"{name} [{Path(source['cad_file']).name}]"
            suffix = 2
            base = key
            while key in combined['details']:
                key = f'{base} [{suffix}]'
                suffix += 1
            combined['details'][key] = dict(
                deepcopy(detail), source=deepcopy(source), detail_name=name
            )
    combined['status'] = (
        'REVIEW'
        if any(d.get('status') == 'REVIEW' for d in drawings)
        else 'EXTRACTED'
    )
    return combined
