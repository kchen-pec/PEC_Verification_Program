"""Check the supplied BOM rows before spending time searching part libraries."""

from collections import Counter, defaultdict
from pathlib import Path
import re

from input.bom_lookup import _compact, _manufacturer_parts


def check_bom_sources(rows, bom, material_report=None):
    issues = []
    sources = defaultdict(list)
    fields = (
        'item',
        'quantity',
        'description',
        'part_number',
        'location',
        'manufacturer_info',
    )
    normalize = lambda value: ' '.join(value.upper().split())
    for index, row in enumerate(rows):
        source = row.get('bom_source') or bom
        sources[source['path']].append((index, row))
    signatures = {}
    for path, entries in sources.items():
        signature = tuple(
            sorted(
                Counter(
                    tuple(normalize(row.get(field, '')) for field in fields)
                    for _, row in entries
                ).items()
            )
        )
        if signature in signatures:
            other = signatures[signature]
            issues.append(
                {
                    'kind': 'duplicate_bom',
                    'sources': [other, path],
                    'items': [],
                    'message': f'Duplicate BOMs: {Path(other).name} and {Path(path).name} contain the same {len(entries)} rows.',
                    'action': 'Check the original files and replace or remove the duplicate BOM. Source rows have been retained.',
                }
            )
        else:
            signatures[signature] = path
    by_part = defaultdict(list)
    for index, row in enumerate(rows):
        if (
            row.get('part_number', '').strip()
            and row.get('manufacturer_info', '').strip()
        ):
            by_part[normalize(row['part_number'])].append((index, row))
    for part, entries in by_part.items():
        models = {
            re.sub('[^A-Z0-9]', '', normalize(row['manufacturer_info'])): row[
                'manufacturer_info'
            ]
            for _, row in entries
        }
        if len(models) > 1:
            issues.append(
                {
                    'kind': 'model_conflict',
                    'items': [index for index, _ in entries],
                    'sources': sorted(
                        {
                            (row.get('bom_source') or bom)['path']
                            for _, row in entries
                        }
                    ),
                    'message': f'Conflicting models for {part}: '
                    + ' / '.join(sorted(models.values())),
                    'action': 'Check the manufacturer model in each source before approving a PDF.',
                }
            )
    for result in (material_report or {}).get('results', []):
        row = result.get('bom')
        material = result['material']
        candidates = (
            [row] if result.get('status') == 'DIFFERENCE' and row else []
        )
        unresolved = not row and result.get('status') == 'REVIEW'
        if unresolved:
            brand, model = _manufacturer_parts(material['manufacturer_info'])
            words = set(
                re.findall('[A-Z]{3,}', material['description'].upper())
            )
            scored = [
                (
                    len(
                        words
                        & set(
                            re.findall(
                                '[A-Z]{3,}', candidate['description'].upper()
                            )
                        )
                    ),
                    candidate,
                )
                for candidate in rows
                if candidate['item'] in result.get('bom_candidates', [])
                and brand
                and _compact(
                    _manufacturer_parts(candidate['manufacturer_info'])[0]
                )
                == _compact(brand)
            ]
            best = max((score for score, _ in scored), default=0)
            if best >= 2 and model:
                candidates = [
                    candidate
                    for score, candidate in scored
                    if score == best
                    and _compact(
                        _manufacturer_parts(candidate['manufacturer_info'])[1]
                    )
                    != _compact(model)
                ]
        for row in candidates:
            from comparison.material_bom import _candidate_score
            if _candidate_score(material, row)[1]:
                continue
            issues.append(
                {
                    'kind': 'model_conflict',
                    'items': [
                        index
                        for index, source_row in enumerate(rows)
                        if source_row == row
                    ],
                    'sources': [
                        bom['path'],
                        material_report['material_list']['path'],
                    ],
                    'message': (
                        'Possible model conflict; confirm BOM item. '
                        if unresolved
                        else ''
                    )
                    + f"{material['device']}: BOM {row['manufacturer_info']} (page {row['page']}) differs from drawing {material['manufacturer_info']} (page {material['source']['page']}).",
                    'action': 'Inspect both source fields; a model change, abbreviated order code or OCR error needs review.',
                }
            )
    return issues
