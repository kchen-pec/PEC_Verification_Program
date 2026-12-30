"""Batch component identity evidence and independent DXF mounting checks."""

from copy import deepcopy
from pathlib import Path
import re

from comparison.detail_part import compare_all_details
from comparison.bom_outline import outline_groups, _bom_key
from comparison.switch_links import (
    location_tags, outline_switches, validate_switch_sources,
)
from grouping.details import extract_detail_measurements
from input.dxf import extract_dxf
from input.part import extract_part
from input.pdf_dimensions import file_digest
from comparison.part_discovery import component_pdf_required


def tag_evidence(cad, tags):
    """Index whole printed tags once; block definitions are not placements."""
    index = {tag: [] for tag in tags}
    for layout in cad['layouts']:
        # "<handle>/<number>" is text from a block's definition (placed_notes).
        records = [(t['text'], t['source'], t.get('insert'))
                   for t in layout['texts']
                   if '/' not in (t['source'].get('handle') or '')]
        for block in layout['block_references']:
            records.extend((a['value'], dict(block['source'],
                           attribute_handle=a.get('handle')), a.get('insert'))
                           for a in block['attributes'])
        for text, source, point in records:
            for token in set(re.findall(r'[A-Z0-9]+(?:-[A-Z0-9]+)*', text.upper())):
                if token in index:
                    index[token].append({'text': text, 'source': source, 'point': point})
    return index


def outline_references(project):
    """Reuse the complete outline inventory; proposed parents remain suggestions."""
    from comparison.drawing_part_links import drawing_match_indexes

    drawing_evidence = {}
    for node in project['outline_organization']['tree']['nodes']:
        if node['kind'] == 'nameplate':
            for index, match in drawing_match_indexes(project, node):
                drawing_evidence[node['tag'], index] = match['evidence']
    references = {}
    for group in outline_groups(project):
        if not group['tag']:
            continue
        for device in group['devices']:
            association = device.get('association', {})
            for part in device['parts']:
                if part['index'] is None:
                    continue
                reference = {
                    'np_tag': group['tag'], 'label': group['label'],
                    'node_tag': device.get('node_tag'),
                    'device_tags': location_tags(device['label']),
                    'link_status': association.get('status', 'REVIEW'),
                    'reason': association.get('reason', ''),
                }
                if (group['tag'], part['index']) in drawing_evidence:
                    reference['drawing_evidence'] = drawing_evidence[group['tag'], part['index']]
                bucket = references.setdefault(part['index'], [])
                if reference not in bucket:
                    bucket.append(reference)
    return references


def cross_reference_components(project, panel_path, part_drawings=None, *, progress=None):
    """Keep tag identity, reviewed cutout placement, and measurements separate.

    part_drawings maps exact BOM part numbers to individual DXF paths. Existing
    reviewed outline/detail links scope the check; otherwise all details are
    candidates and a dimensional match cannot confirm placement.
    """
    validate_switch_sources(project)
    panel_path = Path(panel_path).resolve()
    panel_hash = file_digest(panel_path)
    cad = extract_dxf(panel_path)
    panel = extract_detail_measurements(cad)
    switches = outline_switches(project)
    items = list(enumerate(project['items']))
    references = outline_references(project)
    tags = {t for _, item in items for t in location_tags(item['bom'].get('location', ''))}
    evidence = tag_evidence(cad, tags)
    drawings = part_drawings or {}
    unknown = set(drawings) - {item['bom']['part_number'] for _, item in items}
    if unknown:
        raise ValueError('DXF part numbers are absent from BOM rows: ' + ', '.join(sorted(unknown)))
    tree = project['outline_organization']['tree']
    reviewed_details = {}
    for node in tree['nodes']:
        if node.get('part_link_confirmed') and node.get('detail'):
            for candidate in node.get('candidates', []):
                if candidate.get('bom') and candidate.get('result_index') == node.get('selected_result_index'):
                    reviewed_details.setdefault(_bom_key(candidate['bom']), []).append((node, candidate['bom']))
    checks, comparisons, rows = {}, {}, []
    for index, item in items:
        bom = item['bom']
        number = bom['part_number']
        if progress:
            progress(f"Cross-referencing BOM {bom['item']}: {number}")
        if number in drawings and number not in checks:
            path = Path(drawings[number]).resolve()
            try:
                if path.suffix.lower() != '.dxf':
                    raise ValueError('Choose an individual component DXF')
                digest = file_digest(path)
                part = extract_part(path, number)
                checks[number] = {'part': part, 'source': {'path': str(path), 'sha256': digest}}
            except (ValueError, RuntimeError, OSError) as error:
                checks[number] = {'error': str(error), 'source': {'path': str(path)}}
            if checks[number]['source'].get('sha256') and file_digest(path) != digest:
                raise ValueError('Part DXF changed during comparison; retry')
        for tag in location_tags(bom.get('location', '')):
            linked = [s for s in switches if s['device_tag'] == tag and tag]
            suggested = [s['np_tag'] for s in switches if tag and tag in s['possible_tags']]
            for reference in references.get(index, []):
                if reference['np_tag'] not in suggested:
                    suggested.append(reference['np_tag'])
                printed = tag and tag in set(re.findall(r'[A-Z0-9]+(?:-[A-Z0-9]+)*', reference['label'].upper()))
                reviewed = reference['link_status'] == 'CONFIRMED' and (
                    tag in reference['device_tags'] or not reference['node_tag'])
                traced = bool(reference.get('drawing_evidence'))
                if (printed or reviewed or traced) and reference['np_tag'] not in {s['np_tag'] for s in linked}:
                    linked.append(dict(reference, device_tag=tag,
                                       link_status='REVIEWED' if reviewed else 'DRAWING REFERENCE' if traced else 'PRINTED TAG'))
            parents = {s['np_tag'] for s in linked}
            details = sorted({n['detail'] for n, candidate_bom in reviewed_details.get(_bom_key(bom), [])
                              if candidate_bom == bom and (n.get('parent_tag') or n['tag']) in parents})
            check = checks.get(number)
            comparison = None
            dimension_status = 'PART DXF NEEDED'
            if check:
                dimension_status = 'REVIEW'
                if 'part' in check and panel['details']:
                    selected = dict(panel)
                    if details:
                        selected['details'] = {d: panel['details'][d] for d in details if d in panel['details']}
                    if selected['details'] and len(details) <= 1:
                        key = (number, tuple(details))
                        if key not in comparisons:
                            comparisons[key] = compare_all_details(selected, check['part'])
                        comparison = comparisons[key]
                        dimension_status = comparison['status']
            rows.append({
                'bom_index': index, 'bom': deepcopy(bom), 'device_tag': tag,
                'classification': deepcopy(item.get('classification')),
                'scope_status': 'INCLUDED' if item.get('required', True) else 'EXCLUDED FROM AUTOMATIC COMPARISON',
                'outline_links': deepcopy(linked), 'outline_suggestions': suggested,
                'identity_status': 'LINKED' if len(linked) == 1 else 'REVIEW',
                'dxf_tag_evidence': evidence.get(tag, []),
                'dxf_tag_status': 'TAG FOUND' if evidence.get(tag) else 'TAG NOT FOUND',
                'cutout_status': 'REVIEWED DETAIL' if len(details) == 1 and details[0] in panel['details'] else 'PLACEMENT REVIEW',
                'reviewed_details': details, 'dimension_status': dimension_status,
                'part_dxf': check.get('source') if check else None,
                'error': check.get('error') if check else None, 'comparison': comparison,
                'supplier_pdf_check': deepcopy(item.get('measurement_comparison')),
            })
    if file_digest(panel_path) != panel_hash:
        raise ValueError('Panel DXF changed during comparison; retry')
    for check in checks.values():
        if check['source'].get('sha256') and file_digest(check['source']['path']) != check['source']['sha256']:
            raise ValueError('Part DXF changed during comparison; retry')
    validate_switch_sources(project)
    represented = {s['np_tag'] for row in rows for s in row['outline_links']}
    represented_nodes = {s.get('node_tag') for row in rows for s in row['outline_links']}
    return {
        'schema_version': 1, 'kind': 'component_cross_reference',
        'panel': {'path': str(panel_path), 'sha256': panel_hash},
        'bom': deepcopy(project['bom']), 'outline': deepcopy(tree['outline']),
        'rows': rows, 'unresolved_outline_components': [deepcopy(n) for n in tree['nodes']
            if (n['kind'] == 'nameplate' and n['tag'] not in represented and component_pdf_required(n))
            or (n['kind'] == 'device_part' and n['tag'] not in represented_nodes)],
        'reference_outline_labels': [deepcopy(n) for n in tree['nodes'] if not component_pdf_required(n)],
        'note': 'Printed DXF tags are evidence, not proof of physical placement. Dimension PASS only confirms extracted requirements; outline-to-cutout placement requires a reviewed detail link. No selections or assignments are changed.',
    }
