"""Import explicit project tag/detail mappings without inferring missing details."""

from copy import deepcopy
import json
from pathlib import Path
import re

from comparison.bom_outline import bind_bom_item
from comparison.bom_pdf_inventory import validate_inventory
from comparison.outline_locations import part_tags
from comparison.part_discovery import build_part_tree, component_pdf_required
from input.pdf_catalogue import check_search_cancel
from input.pdf_dimensions import file_digest
from input.pdf_open import reading_pdf


def validate_tag_detail_map(data):
    try:
        if data['kind'] != 'tag_detail_map' or data['schema_version'] != 1 or not isinstance(data['project'], str):
            raise ValueError('Choose a project tag/detail map.')
        source = data['source_pdf']
        if not isinstance(source['path'], str) or not re.fullmatch(r'[a-f0-9]{64}', source['sha256']):
            raise ValueError('Invalid enclosure PDF source.')
        if not isinstance(data['entries'], list) or not data['entries']:
            raise ValueError('The tag/detail map has no entries.')
        seen = set()
        for entry in data['entries']:
            tag, detail = entry['tag'], entry['detail']
            if (not isinstance(tag, str) or not re.fullmatch(r'[A-Z0-9][A-Z0-9/_-]*', tag)
                or tag in seen or not isinstance(entry['description'], str)
                or (detail is not None and (not isinstance(detail, str) or not re.fullmatch(r'DETAIL [A-Z]{1,2}', detail)))):
                raise ValueError('Invalid or repeated tag/detail entry.')
            seen.add(tag)
    except (KeyError, TypeError) as error:
        raise ValueError('Malformed project tag/detail map.') from error
    return data


def apply_tag_detail_map(project, map_path, *, progress=None, cancel=None):
    import pymupdf

    validate_inventory(project)
    if not project.get('outline_organization'):
        raise ValueError('Organize the project outline before loading a tag/detail map.')
    map_digest = file_digest(map_path)
    data = validate_tag_detail_map(json.loads(Path(map_path).read_text(encoding='utf-8')))
    source = data['source_pdf']
    if progress:
        progress('Checking the enclosure PDF and project tag/detail map...')
    check_search_cancel(cancel)
    digest = file_digest(source['path'])
    if digest != source['sha256']:
        raise ValueError('Enclosure PDF changed; review the tag/detail map against the current revision.')
    details, labels = {}, {}
    with reading_pdf(source['path']) as document:
        if document.needs_pass:
            raise ValueError('The enclosure PDF requires a password.')
        for number, page in enumerate(document, 1):
            check_search_cancel(cancel)
            words = page.get_text('words')
            for letter in set(re.findall(r'\bDETAIL\s+([A-Z]{1,2})(?![A-Z])', page.get_text())):
                detail = 'DETAIL ' + letter
                details.setdefault(detail, []).append(number)
                for word, following in zip(words, words[1:]):
                    if word[4] != 'DETAIL' or following[4] != letter:
                        continue
                    rect = pymupdf.Rect(word[:4]) | pymupdf.Rect(following[:4])
                    labels.setdefault(detail, []).append(dict(source, page=number, bbox=list(rect),
                        coordinate_space='unrotated', label=detail + ': enclosure detail label; physical placement needs review'))
    missing = {entry['detail'] for entry in data['entries'] if entry['detail'] and entry['detail'] not in details}
    if missing:
        raise ValueError('Detail labels not found in the enclosure PDF: ' + ', '.join(sorted(missing)))
    result = deepcopy(project)
    tree = result['outline_organization']['tree']
    if any(file_digest(metadata['path']) != metadata['sha256'] for metadata in (project['bom'], tree['outline'])):
        raise ValueError('Project source changed; refresh the BOM/outline before importing the map.')
    nodes = {node['tag']: node for node in tree['nodes']}
    new_labels = [dict(tag=entry['tag'], text=entry['description'], source={})
              for entry in data['entries'] if entry['tag'] not in nodes]
    generated = build_part_tree(dict(tree['outline'], plates=new_labels), {
        'results': [], 'actual_bom': result['bom'], 'material_list': tree['material_list']})
    tree['nodes'].extend(generated['nodes'])
    nodes.update({node['tag']: node for node in generated['nodes']})
    issues = []
    for entry in data['entries']:
        check_search_cancel(cancel)
        node = nodes[entry['tag']]
        if entry['detail']:
            if node.get('detail') != entry['detail']:
                node.update(layout_verified=False, part_link_confirmed=False,
                            selected_result_index=None, confirmed_pdf=None, status='PLACEMENT REVIEW')
            node['detail'] = entry['detail']
        node['project_description'] = entry['description'] or 'Description not supplied'
        node['tag_detail_source'] = {'path': str(map_path), 'sha256': map_digest,
                                    'enclosure_pdf': deepcopy(source), 'supplied_detail': entry['detail'],
                                    'detail_pages': details.get(entry['detail'], []),
                                    'detail_entries': labels.get(entry['detail'], []), 'measurement_verified': False}
        if entry['detail'] is None and component_pdf_required(node):
            issues.append(f"{entry['tag']}: no detail supplied; existing assignments left unchanged.")
        if not entry['description']:
            issues.append(f"{entry['tag']}: description not supplied.")
        matches = [i for i, item in enumerate(result['items']) if entry['tag'] in part_tags(item['bom'].get('location', ''))] if component_pdf_required(node) else []
        for index in matches:
            bind_bom_item(result, entry['tag'], index, f"User-supplied {data['project']} map: exact BOM location {entry['tag']}; physical cutout and measurements still need verification.")
        if not matches and not entry['tag'].startswith('NP') and component_pdf_required(node):
            issues.append(f"{entry['tag']}: no exact BOM location; check spelling and choose the correct BOM match.")
    if file_digest(source['path']) != digest or file_digest(map_path) != map_digest:
        raise ValueError('Enclosure PDF or map changed while importing; retry with the current revision.')
    result['tag_detail_map'] = dict(deepcopy(data), map_path=str(map_path), issues=issues)
    validate_inventory(result)
    return result
