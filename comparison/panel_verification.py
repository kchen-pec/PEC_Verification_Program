"""Auditable whole-panel checks, separate from displayed-value compatibility."""

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile

from input.dxf import extract_dxf
from input.panels import panel_coverage
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from input.pdf_mounting import validate_area

FACTORS = {'inch': 25.4, 'mm': 1, 'cm': 10, 'foot': 304.8, 'm': 1000}
GATES = (
    'sources',
    'ownership',
    'geometry',
    'pattern',
    'placement',
    'installation',
    'coverage',
)
METRICS = (
    'diameter',
    'radius',
    'length',
    'width',
    'height',
    'x',
    'y',
    'spacing',
    'count',
    'pattern',
    'thread',
    'thickness',
    'clearance',
    'inspection',
)


def _cancel(event):
    if event is not None and event.is_set():
        raise PdfExtractionCancelled()


def _number(value, label, *, minimum=None):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f'{label} must be a finite number.')
    if minimum is not None and value < minimum:
        raise ValueError(f'{label} must be at least {minimum}.')
    return value


def _within(value, lower, upper):
    return (
        math.isfinite(value)
        and (lower is None or value >= lower - 1e-9)
        and (upper is None or value <= upper + 1e-9)
    )


def source_limits(candidate):
    """Keep tolerance units independent of the nominal annotation's units."""
    try:
        value = _number(candidate.get('value'), 'Source value')
        tolerance = candidate.get('tolerance') or {}
        if tolerance.get('unresolved'):
            return None
        factor = 1
        unit = tolerance.get('unit')
        if unit and unit != candidate.get('unit'):
            if unit not in FACTORS or candidate.get('unit') not in FACTORS:
                return None
            factor = FACTORS[unit] / FACTORS[candidate['unit']]
        minus = _number(
            tolerance.get('minus', 0), 'Source minus tolerance', minimum=0
        )
        plus = _number(
            tolerance.get('plus', 0), 'Source plus tolerance', minimum=0
        )
        return value - minus * factor, value + plus * factor
    except ValueError:
        return None


def _receipt(reviewer, note):
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError('Enter the reviewer name.')
    if not isinstance(note, str) or not note.strip():
        raise ValueError('Record the source evidence and review reason.')
    return {
        'reviewer': reviewer.strip(),
        'note': note.strip(),
        'time': datetime.now(timezone.utc).isoformat(),
    }


def _reviewed(record):
    receipt = record.get('review', {})
    return all(
        isinstance(receipt.get(k), str) and receipt[k].strip()
        for k in ('reviewer', 'note', 'time')
    )


def _history(state, kind, key, old):
    if old:
        state['history'].append(
            {'kind': kind, 'id': key, 'previous': deepcopy(old)}
        )


def _source(path, kind, expected=None):
    import pymupdf

    item = {
        'id': expected or '',
        'path': str(Path(path).resolve()),
        'kind': kind,
        'current': False,
        'error': '',
        'review': {},
    }
    try:
        digest = file_digest(path)
        item['id'] = expected or digest
        if expected and digest != expected:
            raise ValueError(
                'Source contents differ from the recorded SHA-256.'
            )
        item['sha256'] = digest
        if kind != 'panel':
            with pymupdf.open(path) as document:
                if document.needs_pass:
                    raise ValueError('Source PDF requires a password.')
                item['page_count'] = len(document)
                item['metadata'] = document.metadata
        item['current'] = True
    except (OSError, ValueError, RuntimeError) as error:
        item['error'] = str(error)
    return item


def _inventory(drawing, digest):
    items = []
    for layout in drawing.get('layouts', []):
        for group in (
            'dimensions',
            'geometry',
            'block_references',
            'other_entities',
        ):
            for entity in layout.get(group, []):
                handle = entity['source']['handle']
                items.append(
                    {
                        'id': f'{digest}:{layout["name"]}:{handle}',
                        'source_id': digest,
                        'layout': layout['name'],
                        'handle': handle,
                        'kind': entity.get('entity_type', 'INSERT'),
                        'unit': drawing['units']['name'],
                        'entity': deepcopy(entity),
                        'scope': 'unresolved',
                        'review': {},
                    }
                )
    # Thread and exploded annotations remain separate evidence, not inferred holes.
    existing = {i['id'] for i in items}
    for group in ('thread_callouts', 'hole_callouts'):
        for entity in drawing.get(group, []):
            src = entity['source']
            key = f'{digest}:{src["layout"]}:{src["handle"]}'
            if key not in existing:
                items.append(
                    {
                        'id': key,
                        'source_id': digest,
                        'layout': src['layout'],
                        'handle': src['handle'],
                        'kind': 'THREAD'
                        if group == 'thread_callouts'
                        else 'CALLOUT',
                        'unit': drawing['units']['name'],
                        'entity': deepcopy(entity),
                        'scope': 'unresolved',
                        'review': {},
                    }
                )
                existing.add(key)
    return items


def load_assessment(
    panel_paths,
    outline_path,
    report_path,
    *,
    reference_paths=(),
    previous=None,
    cache=None,
    cancel_event=None,
    progress=None,
):
    """Build complete inventory; importing sources never imports approvals."""
    from comparison.all_parts import import_parts_pdf

    if not panel_paths or not outline_path or not report_path:
        raise ValueError(
            'Choose panel DXFs, an outline PDF and an All Parts PDF.'
        )
    cache = {} if cache is None else cache
    state = {
        'kind': 'whole_panel_verification',
        'schema_version': 1,
        'sources': {},
        'features': {},
        'devices': {},
        'requirements': {},
        'history': [],
        'complete': False,
        'coverage_review': {},
    }
    panel_paths = list(
        dict.fromkeys(str(Path(p).resolve()) for p in panel_paths)
    )
    for path in panel_paths:
        _cancel(cancel_event)
        if progress:
            progress('Reading complete panel: ' + Path(path).name)
        source = _source(path, 'panel')
        if not source['current']:
            raise ValueError(source['error'])
        digest = source['id']
        key = (str(path), digest)
        if key not in cache:
            cache[key] = extract_dxf(path)
        drawing = cache[key]
        source.update(
            units=drawing['units'],
            issues=drawing.get('issues', []),
            audit=drawing.get('audit', {}),
            views=drawing.get('drawing_views', []),
        )
        state['sources'][digest] = source
        for item in _inventory(drawing, digest):
            state['features'][item['id']] = item
    _cancel(cancel_event)
    outline = _source(outline_path, 'outline')
    report = _source(report_path, 'report')
    if not outline['current'] or not report['current']:
        raise ValueError(outline['error'] or report['error'])
    state['sources'].update({outline['id']: outline, report['id']: report})
    for source in list(state['sources'].values()):
        if source['kind'] == 'panel':
            key = 'panel:' + source['id']
            state['devices'][key] = {
                'id': key,
                'kind': 'panel_assembly',
                'scope': 'unresolved',
                'review': {},
                'bom': {
                    'description': 'Panel assembly: '
                    + Path(source['path']).name,
                    'quantity': '1',
                },
                'outline_tags': [],
                'references': [outline['id']],
                'source': source['path'],
                'origin': 'Panel assembly',
                'source_conflicts': [],
            }
    directory = Path(tempfile.gettempdir()) / 'pec-panel-reference-import'
    manifest = import_parts_pdf(
        report_path,
        directory,
        cancel=cancel_event,
        progress=progress,
        for_verification=True,
    )
    if outline['sha256'] not in {s.get('sha256') for s in manifest['sources']}:
        raise ValueError(
            'The chosen outline is not a source of this All Parts report.'
        )
    state['report_scope'] = deepcopy(manifest.get('search_scope', {}))
    state['source_issues'] = deepcopy(manifest.get('source_issues', []))
    state['outline_nodes'] = deepcopy(manifest.get('outline_nodes', []))
    copies = {}
    for path in reference_paths:
        _cancel(cancel_event)
        copies[file_digest(path)] = str(path)
    for record in manifest['records']:
        _cancel(cancel_event)
        key = record['id']
        if key in state['devices']:
            raise ValueError('All Parts has duplicate device row identifiers.')
        state['devices'][key] = {
            'id': key,
            'bom': deepcopy(record['bom']),
            'outline_tags': deepcopy(record.get('outline_tags', [])),
            'source': record['source'],
            'origin': record['origin'],
            'references': [],
            'scope': 'unresolved',
            'review': {},
            'source_conflicts': deepcopy(record.get('source_conflicts', [])),
            'rejected_references': [
                c.get('content_sha256') or c.get('sha256')
                for c in record['candidates']
                if c.get('rejected')
            ],
        }
        for candidate in record['candidates']:
            if candidate.get('rejected'):
                continue
            expected = candidate.get('content_sha256') or candidate.get(
                'sha256'
            )
            if not isinstance(expected, str) or not re.fullmatch(
                '[a-f0-9]{64}', expected
            ):
                raise ValueError('Reference is missing a valid source hash.')
            state['devices'][key]['references'].append(expected)
            if expected not in state['sources']:
                path = (
                    copies.get(expected)
                    or candidate.get('content_path')
                    or candidate['path']
                )
                source = _source(path, 'reference', expected)
                source.update(
                    original_path=candidate['path'],
                    page_hints=candidate.get('pages_hint') or [],
                    dimension_pages=candidate.get('dimension_pages') or [],
                )
                state['sources'][expected] = source
    state['sheet_coverage'] = panel_coverage(panel_paths)
    if previous and previous.get('kind') == state['kind']:
        state['history'] = deepcopy(previous.get('history', []))
        outline_changed = {
            k
            for k, s in previous.get('sources', {}).items()
            if s.get('kind') == 'outline'
        } != {outline['id']}
        changed_devices = set()
        for key, device in previous.get('devices', {}).items():
            if (
                device.get('manual') is True
                and device.get('source_id') == outline['id']
            ):
                state['devices'][key] = deepcopy(device)
        for device_id, old in previous.get('devices', {}).items():
            device = state['devices'].get(device_id)
            if not device or device['bom'] != old.get('bom'):
                continue
            for reference_id in old.get('manual_references', []):
                if reference_id in device.get('rejected_references', []):
                    continue
                original = previous.get('sources', {}).get(reference_id, {})
                if original.get('kind') != 'reference':
                    continue
                if reference_id not in state['sources']:
                    state['sources'][reference_id] = _source(
                        copies.get(reference_id) or original['path'],
                        'reference',
                        reference_id,
                    )
                if reference_id not in device['references']:
                    device['references'].append(reference_id)
            device['manual_references'] = deepcopy(
                old.get('manual_references', [])
            )
        for group in ('sources', 'features', 'devices'):
            for key, item in state[group].items():
                old = previous.get(group, {}).get(key, {})
                if group == 'devices' and old.get('bom') != item['bom']:
                    if _reviewed(old):
                        _history(state, group, key, old)
                    changed_devices.add(key)
                    continue
                for field in (
                    'review',
                    'scope',
                    'model',
                    'occurrences',
                    'outline_tag',
                    'reference_id',
                    'identity_page',
                    'identity_bbox',
                    'outline_page',
                    'outline_bbox',
                    'conflicts_resolved',
                ):
                    if field in old:
                        item[field] = deepcopy(old[field])
                if group == 'devices' and (
                    outline_changed
                    or old.get('source_conflicts')
                    != item.get('source_conflicts')
                ):
                    if _reviewed(old):
                        _history(state, group, key, old)
                    item['review'] = {}
                    item['conflicts_resolved'] = False
                    changed_devices.add(key)
            for key in set(previous.get(group, {})) - set(state[group]):
                old = previous[group][key]
                if group == 'sources' or _reviewed(old):
                    _history(state, group, key, old)
        state['requirements'] = deepcopy(previous.get('requirements', {}))
        if (
            not outline_changed
            and set(state['features']) == set(previous.get('features', {}))
            and set(state['devices']) == set(previous.get('devices', {}))
        ):
            state['coverage_review'] = deepcopy(
                previous.get('coverage_review', {})
            )
        history_length = len(state['history'])
        for key, requirement in list(state['requirements'].items()):
            if (
                outline_changed
                or requirement.get('device_id') in changed_devices
            ):
                requirement['restore_error'] = (
                    'Outline or device evidence changed; review ownership and placement again.'
                )
            receipt = requirement.get('review', {})
            try:
                add_requirement(
                    state,
                    requirement,
                    reviewer=receipt.get('reviewer', ''),
                    note=receipt.get('note', ''),
                )
                state['requirements'][key]['review'] = receipt
                if requirement.get('restore_error'):
                    state['requirements'][key]['restore_error'] = requirement[
                        'restore_error'
                    ]
            except (ValueError, KeyError, TypeError) as error:
                requirement['restore_error'] = str(error)
                state['requirements'][key] = requirement
        del state['history'][history_length:]
    _cancel(cancel_event)
    refresh_sources(state, cancel_event=cancel_event)
    current_panels = {
        (s['path'], s['id'])
        for s in state['sources'].values()
        if s['kind'] == 'panel'
    }
    for key in set(cache) - current_panels:
        del cache[key]
    state['complete'] = True
    return evaluate_assessment(state)


def refresh_sources(state, *, cancel_event=None):
    for source in state['sources'].values():
        _cancel(cancel_event)
        try:
            current = file_digest(source['path'])
            if current != source['id']:
                raise ValueError(
                    'Source changed; reload and review the new contents.'
                )
            source.update(current=True, error='')
        except (OSError, ValueError, RuntimeError) as error:
            source.update(current=False, error=str(error))


def review_source(
    state, source_id, *, project, revision, sheets, reviewer, note, unit=None
):
    source = state['sources'][source_id]
    if not source['current']:
        raise ValueError('Locate the unchanged source before reviewing it.')
    if not project.strip() or not revision.strip() or not sheets.strip():
        raise ValueError('Record project, revision and reviewed sheets/pages.')
    if unit is not None and unit not in FACTORS:
        raise ValueError('Choose supported physical units.')
    native_unit = source.get('units', {}).get('name')
    if unit and native_unit in FACTORS and unit != native_unit:
        raise ValueError(
            'Reviewed units conflict with the DXF declaration; correct the source units first.'
        )
    receipt = dict(
        _receipt(reviewer, note),
        project=project.strip(),
        revision=revision.strip(),
        sheets=sheets.strip(),
        unit=unit,
    )
    _history(state, 'source', source_id, source['review'])
    if source['review'] and any(
        source['review'].get(k) != receipt.get(k)
        for k in ('project', 'revision', 'sheets', 'unit')
    ):
        for r in state['requirements'].values():
            if r['source_id'] == source_id:
                r['restore_error'] = (
                    'Source applicability/coverage changed; review the requirement.'
                )
    source['review'] = receipt


def review_scope(state, feature_ids, scope, *, reviewer, note):
    if scope not in {'physical', 'reference', 'excluded'} or not feature_ids:
        raise ValueError('Select features and an explicit scope.')
    receipt = _receipt(reviewer, note)
    for key in feature_ids:
        item = state['features'][key]
        _history(
            state,
            'feature',
            key,
            {'scope': item['scope'], 'review': item['review']},
        )
        item.update(scope=scope, review=deepcopy(receipt))


def review_device(
    state,
    device_id,
    *,
    scope,
    model,
    outline_tag,
    occurrences,
    reference_id,
    identity_page,
    identity_bbox,
    reviewer,
    note,
    outline_page=1,
    outline_bbox=None,
    conflicts_resolved=False,
):
    device = state['devices'][device_id]
    if scope not in {'required', 'excluded'}:
        raise ValueError(
            'Choose installed on this panel or an explicit exclusion.'
        )
    if device.get('kind') == 'panel_assembly' and scope == 'excluded':
        raise ValueError(
            'Whole-panel acceptance requires the panel assembly checks.'
        )
    receipt = _receipt(reviewer, note)
    if scope == 'required':
        if device.get('source_conflicts') and conflicts_resolved is not True:
            raise ValueError(
                'Resolve the recorded material/BOM model conflicts and document the decision.'
            )
        if not model.strip() or not outline_tag.strip():
            raise ValueError(
                'Confirm the exact model/variant and outline/device tag.'
            )
        if (
            not occurrences
            or len(set(occurrences)) != len(occurrences)
            or any(not isinstance(v, str) or not v.strip() for v in occurrences)
        ):
            raise ValueError(
                'Enter distinct installed occurrence names, one per device.'
            )
        quantity = str(device['bom'].get('quantity', '')).strip()
        if quantity.isdigit() and int(quantity) != len(occurrences):
            raise ValueError(
                f'This source row requires {quantity} distinct occurrences. Exclude cabinet-only rows explicitly.'
            )
        if reference_id not in device['references']:
            raise ValueError('Choose a reference recorded for this device row.')
        _evidence(state, reference_id, identity_page, identity_bbox)
        outline = next(
            s for s in state['sources'].values() if s['kind'] == 'outline'
        )
        _evidence(state, outline['id'], outline_page, outline_bbox)
    if device.get('model') and any(
        device.get(k) != v
        for k, v in (
            ('model', model.strip()),
            ('reference_id', reference_id),
            ('occurrences', list(occurrences)),
            ('outline_tag', outline_tag.strip()),
        )
    ):
        for r in state['requirements'].values():
            if r['device_id'] == device_id:
                r['restore_error'] = (
                    'Device variant/occurrences changed; review the requirement.'
                )
    _history(state, 'device', device_id, device)
    device.update(
        scope=scope,
        model=model.strip(),
        outline_tag=outline_tag.strip(),
        occurrences=list(occurrences),
        reference_id=reference_id,
        identity_page=identity_page,
        identity_bbox=identity_bbox,
        outline_page=outline_page,
        outline_bbox=outline_bbox,
        conflicts_resolved=conflicts_resolved is True,
        review=receipt,
    )


def attach_reference(state, device_id, path):
    source = _source(path, 'reference')
    if not source['current']:
        raise ValueError(source['error'])
    key = source['id']
    device = state['devices'][device_id]
    if key in device.get('rejected_references', []):
        raise ValueError(
            'This reference is rejected in All Parts; resolve its PDF review before attaching it.'
        )
    if key in state['sources']:
        state['sources'][key].update(
            path=source['path'],
            current=True,
            error='',
            page_count=source['page_count'],
        )
    else:
        state['sources'][key] = source
    if key not in device['references']:
        device['references'].append(key)
    if key not in device.setdefault('manual_references', []):
        device['manual_references'].append(key)
    # A new drawing is a lead; model/source applicability must be reviewed again.
    _history(state, 'device', device_id, device.get('review'))
    device['review'] = {}
    return key


def add_device(state, *, description, outline_tag, quantity, reviewer, note):
    if (
        not description.strip()
        or not outline_tag.strip()
        or type(quantity) is not int
        or quantity < 1
    ):
        raise ValueError(
            'Record the printed device description, outline tag and positive source quantity.'
        )
    outline = next(
        s for s in state['sources'].values() if s['kind'] == 'outline'
    )
    if not outline['current']:
        raise ValueError('Locate the current outline source first.')
    key = (
        'manual:'
        + hashlib.sha256(
            (outline['id'] + outline_tag.strip()).encode()
        ).hexdigest()[:24]
    )
    if key in state['devices']:
        raise ValueError(
            'This manually entered outline tag already has a device row.'
        )
    state['devices'][key] = {
        'id': key,
        'manual': True,
        'source_id': outline['id'],
        'source': outline['path'],
        'bom': {'description': description.strip(), 'quantity': str(quantity)},
        'outline_tags': [outline_tag.strip()],
        'references': [],
        'manual_references': [],
        'scope': 'unresolved',
        'review': {},
        'origin': 'Reviewed outline addition',
        'source_conflicts': [],
        'added_by': _receipt(reviewer, note),
    }
    state['coverage_review'] = {}
    return key


def _evidence(state, source_id, page, bbox):
    source = state['sources'].get(source_id)
    if (
        not source
        or source['kind'] not in {'reference', 'outline'}
        or not source['current']
    ):
        raise ValueError('Select an unchanged reference or outline PDF.')
    if type(page) is not int or not 1 <= page <= source['page_count']:
        raise ValueError('Choose an existing PDF page.')
    if bbox is not None:
        import pymupdf

        with pymupdf.open(source['path']) as doc:
            p = doc[page - 1]
            validate_area(
                dict(page=page, bbox=bbox), (p.cropbox.width, p.cropbox.height)
            )
    return source


def add_requirement(state, requirement, *, reviewer, note):
    """Accept an explicit source-backed requirement, never an OCR approval."""
    r = deepcopy(requirement)
    r.pop('restore_error', None)
    if r.get('metric') not in METRICS or r.get('gate') not in GATES[2:6]:
        raise ValueError('Choose a supported measurement and check category.')
    allowed = {
        'geometry': {
            'diameter',
            'radius',
            'length',
            'width',
            'height',
            'thread',
        },
        'pattern': {'pattern', 'spacing', 'count'},
        'placement': {'pattern', 'x', 'y'},
        'installation': {'thickness', 'clearance', 'inspection'},
    }
    if r['metric'] not in allowed[r['gate']]:
        raise ValueError(
            'This measurement does not check the selected category.'
        )
    device = state['devices'].get(r.get('device_id'))
    if not device or device.get('scope') != 'required' or not _reviewed(device):
        raise ValueError('Review the installed device and exact variant first.')
    if r.get('occurrence') not in device.get('occurrences', []):
        raise ValueError('Select a reviewed installed occurrence.')
    if (
        r.get('source_id') not in device['references']
        and r.get('gate') != 'placement'
    ):
        raise ValueError(
            'Requirement PDF is not a reference for this exact device row.'
        )
    _evidence(state, r['source_id'], r.get('page'), r.get('bbox'))
    ids = r.get('feature_ids', [])
    if (
        not ids
        or len(ids) != len(set(ids))
        or set(ids) - set(state['features'])
    ):
        raise ValueError('Select distinct current DXF features.')
    if r['metric'] == 'thread':
        annotations = [
            i for i in ids if state['features'][i]['kind'] == 'THREAD'
        ]
        if annotations:
            r['evidence_feature_ids'] = annotations
            ids = [i for i in ids if state['features'][i]['kind'] != 'THREAD']
            r['feature_ids'] = ids
        if not ids or any(
            state['features'][i]['kind'] != 'CIRCLE' for i in ids
        ):
            raise ValueError(
                'Select physical thread-hole circles together with their native thread callout.'
            )
        evidence_ids = r.get('evidence_feature_ids', [])
        if (
            not isinstance(evidence_ids, list)
            or not evidence_ids
            or len(evidence_ids) != len(set(evidence_ids))
            or any(i not in state['features'] for i in evidence_ids)
        ):
            raise ValueError(
                'Select the current native thread callout as evidence.'
            )
        if any(
            state['features'][i]['scope'] != 'reference'
            or not _reviewed(state['features'][i])
            for i in evidence_ids
        ):
            raise ValueError(
                'Classify thread callout text as reviewed reference evidence, separate from the physical holes.'
            )
    if any(state['features'][i]['scope'] != 'physical' for i in ids):
        raise ValueError(
            'Review the selected features as physical panel features first.'
        )
    if r['metric'] == 'clearance':
        boundaries = [
            i for i in ids if state['features'][i]['kind'] != 'CIRCLE'
        ]
        if boundaries:
            r['context_feature_ids'] = boundaries
            ids = [i for i in ids if state['features'][i]['kind'] == 'CIRCLE']
            r['feature_ids'] = ids
        if not ids:
            raise ValueError(
                'Select native hole circles and the rectangular panel boundary for clearance.'
            )
    context_ids = r.get('context_feature_ids', [])
    if not isinstance(context_ids, list) or set(context_ids) - set(
        state['features']
    ):
        raise ValueError(
            'Panel boundary changed; select its current native features.'
        )
    all_ids = ids + context_ids + r.get('evidence_feature_ids', [])
    panels = {state['features'][i]['source_id'] for i in all_ids}
    layouts = {state['features'][i]['layout'] for i in all_ids}
    if len(panels) != 1 or len(layouts) != 1:
        raise ValueError(
            'One installed pattern must belong to one DXF and layout.'
        )
    if r.get('unit') not in {*FACTORS, 'count', 'degree', 'thread'}:
        raise ValueError('Confirm requirement units.')
    if type(r.get('limits_confirmed', False)) is not bool:
        raise ValueError(
            'Confirm explicitly whether source acceptance limits are established.'
        )
    if r['metric'] == 'count' and r['unit'] != 'count':
        raise ValueError('Use count units for a hole/contour count.')
    if r['metric'] == 'thread' and r['unit'] != 'thread':
        raise ValueError('Use thread units for an exact thread check.')
    if r['metric'] in {'count', 'thread', 'inspection'}:
        if r['metric'] == 'count' and (
            type(r.get('expected')) is not int or r['expected'] < 1
        ):
            raise ValueError('Required count must be a positive integer.')
        if r['metric'] == 'thread' and not str(r.get('expected', '')).strip():
            raise ValueError('Record the exact thread specification.')
        if r['metric'] == 'thread' and (
            type(r.get('required_quantity')) is not int
            or r['required_quantity'] < 1
        ):
            raise ValueError(
                'Record the positive thread-hole quantity required by the source.'
            )
        if r['metric'] == 'inspection' and r['gate'] != 'installation':
            raise ValueError(
                'Manual inspection is reserved for installation evidence.'
            )
    elif r['metric'] == 'pattern':
        points = r.get('points')
        if (
            not isinstance(points, list)
            or not points
            or any(not isinstance(p, list) or len(p) != 2 for p in points)
        ):
            raise ValueError(
                'Record every expected hole center as an x,y pair.'
            )
        for point in points:
            for v in point:
                _number(v, 'Pattern coordinate')
        _number(r.get('position_tolerance'), 'Position tolerance', minimum=0)
        if len(points) > 200:
            raise ValueError('Select at most 200 holes per mounting pattern.')
    else:
        low, high = r.get('lower'), r.get('upper')
        if low is None and high is None:
            raise ValueError('Record at least one source acceptance limit.')
        for label, value in (('Lower limit', low), ('Upper limit', high)):
            if value is not None:
                _number(
                    value,
                    label,
                    minimum=None if r['metric'] in {'x', 'y'} else 0,
                )
        if low is not None and high is not None and low > high:
            raise ValueError('Lower limit exceeds upper limit.')
    for name in ('fabrication_minus', 'fabrication_plus'):
        if r.get(name) is not None:
            _number(r[name], name, minimum=0)
    origin = r.get('origin', [0, 0])
    if not isinstance(origin, list) or len(origin) != 2:
        raise ValueError('Choose one documented x,y datum for this pattern.')
    for v in origin:
        _number(v, 'Datum')
    _number(r.get('rotation', 0), 'Rotation')
    if type(r.get('mirror', False)) is not bool:
        raise ValueError('Mirror must be explicitly reviewed as true or false.')
    if r['metric'] == 'thickness' or (
        r['metric'] == 'clearance' and not context_ids
    ):
        _number(r.get('actual'), 'Inspected installation value', minimum=0)
    r['review'] = _receipt(reviewer, note)
    key = (
        r.get('id')
        or 'check-'
        + hashlib.sha256(
            json.dumps(
                [
                    r['device_id'],
                    r['occurrence'],
                    ids,
                    r['metric'],
                    r['gate'],
                    r['source_id'],
                    r['page'],
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()[:24]
    )
    _history(state, 'requirement', key, state['requirements'].get(key))
    r['id'] = key
    state['requirements'][key] = r
    return key


def geometry_value(item, metric):
    """Read native entity geometry; dimension labels never supply geometry."""
    e = item['entity']
    kind = item['kind']
    if kind == 'CIRCLE':
        if not math.isfinite(e['radius']) or e['radius'] <= 0:
            return None
        return {
            'diameter': 2 * e['radius'],
            'radius': e['radius'],
            'x': e['center']['x'],
            'y': e['center']['y'],
        }.get(metric)
    if kind == 'LINE':
        if metric == 'length':
            return math.dist(
                [e['start'][v] for v in ('x', 'y')],
                [e['end'][v] for v in ('x', 'y')],
            )
    # shortcut: rotated/curved contours remain REVIEW; add native checks when those panels are needed.
    if kind in {'LWPOLYLINE', 'POLYLINE'} and e.get('closed'):
        points = e.get('points', [])
        if len(points) == 5 and points[0] == points[-1]:
            points = points[:-1]
        if len(points) == 4 and not any(p.get('bulge', 0) for p in points):
            normalized = [(round(p['x'], 9), round(p['y'], 9)) for p in points]
            xs = {p[0] for p in normalized}
            ys = {p[1] for p in normalized}
            if len(xs) == len(ys) == 2 and len(set(normalized)) == 4:
                if all(
                    a[0] == b[0] or a[1] == b[1]
                    for a, b in zip(normalized, normalized[1:] + normalized[:1])
                ):
                    return {
                        'width': max(p['x'] for p in points)
                        - min(p['x'] for p in points),
                        'height': max(p['y'] for p in points)
                        - min(p['y'] for p in points),
                        'x': min(p['x'] for p in points),
                        'y': min(p['y'] for p in points),
                    }.get(metric)
    return None


def _rectangle(items, metric):
    if len(items) != 4 or any(i['kind'] != 'LINE' for i in items):
        return None
    edges = [
        tuple(
            tuple(i['entity'][v][a] for a in ('x', 'y'))
            for v in ('start', 'end')
        )
        for i in items
    ]
    raw_points = [p for edge in edges for p in edge]
    # Join binary-noise endpoints; retain unrounded extents for physical checks.
    edges = [
        tuple(tuple(round(v, 9) for v in point) for point in edge)
        for edge in edges
    ]
    vertices = Counter(p for edge in edges for p in edge)
    if len(vertices) != 4 or any(count != 2 for count in vertices.values()):
        return None
    xs = {p[0] for p in vertices}
    ys = {p[1] for p in vertices}
    if (
        len(xs) != 2
        or len(ys) != 2
        or any(a == b or (a[0] != b[0] and a[1] != b[1]) for a, b in edges)
    ):
        return None
    if len({frozenset(edge) for edge in edges}) != 4:
        return None
    axis = 0 if metric == 'width' else 1
    return max(p[axis] for p in raw_points) - min(p[axis] for p in raw_points)


def _centers(items, requirement, factor):
    if all(i['kind'] == 'CIRCLE' for i in items):
        centers = [i['entity']['center'] for i in items]
    elif _rectangle(items, 'width') is not None:
        points = [i['entity'][v] for i in items for v in ('start', 'end')]
        centers = [
            {
                a: (min(p[a] for p in points) + max(p[a] for p in points)) / 2
                for a in ('x', 'y')
            }
        ]
    elif len(items) == 1 and geometry_value(items[0], 'width') is not None:
        e = items[0]['entity']
        points = e['points']
        centers = [
            {
                a: (min(p[a] for p in points) + max(p[a] for p in points)) / 2
                for a in ('x', 'y')
            }
        ]
    else:
        return None
    x0, y0 = requirement.get('origin', [0, 0])
    angle = math.radians(requirement.get('rotation', 0))
    points = []
    for center in centers:
        x, y = center['x'] - x0, center['y'] - y0
        x, y = x * math.cos(angle) + y * math.sin(angle), -x * math.sin(
            angle
        ) + y * math.cos(angle)
        if requirement.get('mirror'):
            x = -x
        points.append([x * factor, y * factor])
    return points


def _clearances(holes, boundaries):
    if not boundaries or any(i['kind'] != 'CIRCLE' for i in holes):
        return None
    if _rectangle(boundaries, 'width') is not None:
        points = [i['entity'][v] for i in boundaries for v in ('start', 'end')]
    elif (
        len(boundaries) == 1
        and geometry_value(boundaries[0], 'width') is not None
    ):
        points = boundaries[0]['entity']['points']
    else:
        return None
    x0, x1 = min(p['x'] for p in points), max(p['x'] for p in points)
    y0, y1 = min(p['y'] for p in points), max(p['y'] for p in points)
    return [
        min(
            i['entity']['center']['x'] - x0,
            x1 - i['entity']['center']['x'],
            i['entity']['center']['y'] - y0,
            y1 - i['entity']['center']['y'],
        )
        - i['entity']['radius']
        for i in holes
    ]


def _pattern_matches(actual, expected, tolerance, fabrication=None):
    if len(actual) != len(expected):
        return False
    # A bipartite match prevents two expected holes consuming one actual hole.
    corners = (
        [(0, 0)]
        if fabrication is None
        else [
            (x, y)
            for x in (-fabrication[0], fabrication[1])
            for y in (-fabrication[0], fabrication[1])
        ]
    )
    edges = [
        [
            i
            for i, point in enumerate(actual)
            if all(
                math.dist([point[0] + x, point[1] + y], target)
                <= tolerance + 1e-9
                for x, y in corners
            )
        ]
        for target in expected
    ]
    owners = {}

    def place(index, seen):
        for candidate in edges[index]:
            if candidate in seen:
                continue
            seen.add(candidate)
            if candidate not in owners or place(owners[candidate], seen):
                owners[candidate] = index
                return True
        return False

    return all(place(i, set()) for i in range(len(expected)))


def check_requirement(state, r):
    result = {
        'status': 'REVIEW',
        'actual': None,
        'reason': '',
        'fit_status': 'REVIEW',
    }
    if r.get('restore_error'):
        return dict(
            result, reason='Review restored requirement: ' + r['restore_error']
        )
    items = [
        state['features'][i]
        for i in r.get('feature_ids', [])
        if i in state['features']
    ]
    if not items or len(items) != len(r.get('feature_ids', [])):
        return dict(result, reason='DXF feature changed or is unavailable.')
    if any(i.get('scope') != 'physical' or not _reviewed(i) for i in items):
        return dict(
            result,
            reason='Feature scope/ownership changed; review this requirement again.',
        )
    source = state['sources'].get(r.get('source_id'), {})
    if not source.get('current') or not _reviewed(r):
        return dict(
            result, reason='Reference unavailable or requirement not reviewed.'
        )
    if any(not state['sources'][i['source_id']]['current'] for i in items):
        return dict(result, reason='Panel source changed or is unavailable.')
    unit = items[0]['unit']
    panel = state['sources'][items[0]['source_id']]
    if unit not in FACTORS:
        unit = panel.get('review', {}).get('unit')
    metric = r['metric']
    if metric == 'inspection':
        return dict(
            result,
            status='PASS',
            fit_status='PASS',
            actual='Reviewed installation',
            reason=r['review']['note'],
        )
    if metric == 'count':
        if _rectangle(items, 'width') is not None or (
            len(items) == 1 and geometry_value(items[0], 'width') is not None
        ):
            actual = 1
        elif all(i['kind'] == 'CIRCLE' for i in items):
            actual = len(items)
        else:
            return dict(
                result,
                reason='Native hole counts require distinct CIRCLE entities.',
            )
        passed = actual == r['expected']
    elif metric == 'thread':
        annotations = [
            state['features'][i]
            for i in r.get('evidence_feature_ids', [])
            if i in state['features']
        ]
        if (
            not annotations
            or len(annotations) != len(r.get('evidence_feature_ids', []))
            or any(
                i['scope'] != 'reference' or not _reviewed(i)
                for i in annotations
            )
        ):
            return dict(
                result, reason='Native thread evidence changed or needs review.'
            )
        actual = [i['entity'].get('thread') for i in annotations]
        if any(not v for v in actual) or any(
            i['entity'].get('quantity_unresolved') for i in annotations
        ):
            return dict(
                result,
                reason='Thread or quantity is unreadable; inspect the source.',
            )
        passed = all(
            re.sub(r'\s+', '', v).upper()
            == re.sub(r'\s+', '', r['expected']).upper()
            for v in actual
        )
        quantity = sum(i['entity'].get('quantity', 1) for i in annotations)
        passed = passed and quantity == r['required_quantity'] == len(items)
        actual = {
            'threads': actual,
            'callout_quantity': quantity,
            'physical_holes': len(items),
        }
    else:
        if unit not in FACTORS or r['unit'] not in FACTORS:
            return dict(
                result, reason='Confirm source and native geometry units.'
            )
        factor = FACTORS[unit] / FACTORS[r['unit']]
        if metric in {'pattern', 'spacing'}:
            actual = _centers(items, r, factor)
            if actual is None:
                return dict(
                    result,
                    reason='Pattern check requires native circular holes.',
                )
            if metric == 'pattern':
                passed = _pattern_matches(
                    actual, r['points'], r['position_tolerance']
                )
            elif len(actual) == 2:
                actual = math.dist(*actual)
                passed = _within(actual, r['lower'], r['upper'])
            else:
                return dict(
                    result, reason='Center spacing requires exactly two holes.'
                )
        elif metric == 'clearance' and r.get('context_feature_ids'):
            boundaries = [
                state['features'][i]
                for i in r['context_feature_ids']
                if i in state['features']
            ]
            if len(boundaries) != len(r['context_feature_ids']):
                return dict(
                    result,
                    reason='Clearance boundary changed; review the current panel.',
                )
            if any(
                i.get('scope') != 'physical' or not _reviewed(i)
                for i in boundaries
            ):
                return dict(
                    result,
                    reason='Review the current physical panel boundary before checking clearance.',
                )
            actual = _clearances(items, boundaries)
            if actual is None:
                return dict(
                    result,
                    reason='Native clearance requires hole circles and a complete rectangular boundary.',
                )
            actual = [v * factor for v in actual]
            passed = all(_within(v, r['lower'], r['upper']) for v in actual)
            result['actual_method'] = 'native_geometry'
        elif metric in {'thickness', 'clearance'}:
            actual = r['actual']
            passed = _within(actual, r['lower'], r['upper'])
            result['actual_method'] = 'recorded_inspection'
        else:
            if metric in {'x', 'y'}:
                points = _centers(items, r, factor)
                if points is None:
                    return dict(
                        result,
                        reason='Position checks require circle centers and a reviewed datum.',
                    )
                actual = [p[0 if metric == 'x' else 1] for p in points]
            else:
                contour = (
                    _rectangle(items, metric)
                    if metric in {'width', 'height'}
                    else None
                )
                actual = (
                    [contour]
                    if contour is not None
                    else [geometry_value(i, metric) for i in items]
                )
                if any(v is None for v in actual):
                    return dict(
                        result,
                        reason='Unsupported geometry; select native circles, lines or a rectangular contour.',
                    )
                actual = [v * factor for v in actual]
            passed = all(_within(v, r['lower'], r['upper']) for v in actual)
    result.update(
        status='PASS' if passed else 'FAIL',
        actual=actual,
        reason='Within reviewed source limits.'
        if passed
        else 'Native geometry differs from the reviewed source requirement.',
    )
    if metric not in {'count', 'pattern', 'thread'}:
        numbers = actual if isinstance(actual, list) else [actual]
        result['difference_to_limits'] = [
            v - r['lower']
            if r['lower'] is not None and v < r['lower']
            else v - r['upper']
            if r['upper'] is not None and v > r['upper']
            else 0
            for v in numbers
        ]
    if metric not in {'count', 'thread'} and not r.get('limits_confirmed'):
        return dict(
            result,
            status='REVIEW',
            nominal_result='MATCH' if passed else 'DIFFERENCE',
            reason=('Nominal agrees. ' if passed else 'Nominal differs. ')
            + 'Establish source acceptance limits before approving physical fit.',
        )
    if metric in {'count', 'thread', 'thickness'} or (
        metric == 'clearance'
        and result.get('actual_method') == 'recorded_inspection'
    ):
        result['fit_status'] = result['status']
    elif (
        r.get('fabrication_minus') is not None
        and r.get('fabrication_plus') is not None
    ):
        if metric == 'pattern':
            fit = _pattern_matches(
                actual,
                r['points'],
                r['position_tolerance'],
                (r['fabrication_minus'], r['fabrication_plus']),
            )
        else:
            values = actual if isinstance(actual, list) else [actual]
            fit = all(
                _within(v - r['fabrication_minus'], r['lower'], r['upper'])
                and _within(v + r['fabrication_plus'], r['lower'], r['upper'])
                for v in values
            )
        result['fit_status'] = 'PASS' if fit else 'FAIL'
        if not fit:
            result['reason'] = (
                'Manufactured range extends outside the source limits.'
            )
    else:
        result['reason'] += ' Fabrication limits remain unconfirmed.'
    return result


def review_coverage(state, *, reviewer, note):
    _history(state, 'coverage', 'coverage', state['coverage_review'])
    state['coverage_review'] = _receipt(reviewer, note)


def evaluate_assessment(state):
    gates = {name: {'status': 'PASS', 'reasons': []} for name in GATES}

    def mark(gate, status, reason):
        item = gates[gate]
        if status == 'FAIL' or item['status'] == 'PASS':
            item['status'] = status
        if reason not in item['reasons']:
            item['reasons'].append(reason)

    for source in state['sources'].values():
        if source['kind'] == 'reference':
            continue  # Unused reference candidates do not establish required scope.
        if not source.get('current') or not _reviewed(source):
            mark(
                'sources',
                'REVIEW',
                'Review project, revision, sheets and source contents: '
                + Path(source['path']).name,
            )
        issues = source.get('issues', [])
        if source.get('review', {}).get('unit') in FACTORS:
            issues = [
                i
                for i in issues
                if not i.startswith('DXF $INSUNITS is unitless;')
            ]
        if issues or source.get('audit', {}).get('error_count'):
            mark(
                'sources',
                'REVIEW',
                'Panel extraction/audit issues require source correction.',
            )
    owners = defaultdict(set)
    checked = set()
    geometry_checks = defaultdict(set)
    position_checks = defaultdict(set)
    results = {}
    occurrence_gates = defaultdict(set)
    placement_metrics = defaultdict(set)
    for key, r in state['requirements'].items():
        result = check_requirement(state, r)
        results[key] = result
        device = state['devices'].get(r.get('device_id'), {})
        source = state['sources'].get(r.get('source_id'), {})
        applicable = (
            _reviewed(device)
            and device.get('scope') == 'required'
            and (
                not device.get('source_conflicts')
                or device.get('conflicts_resolved')
            )
            and r.get('occurrence') in device.get('occurrences', [])
            and (
                r.get('source_id') in device.get('references', [])
                or (
                    r.get('gate') == 'placement'
                    and source.get('kind') == 'outline'
                )
            )
            and _reviewed(source)
        )
        if not applicable:
            mark(
                'sources',
                'REVIEW',
                'Confirm exact variant and applicable source for ' + key,
            )
        gate = r.get('gate', 'geometry')
        if result['status'] != 'PASS':
            mark(
                gate,
                result['status'] if applicable else 'REVIEW',
                key + ': ' + result['reason'],
            )
        if (
            gate in {'geometry', 'placement', 'pattern'}
            and result['fit_status'] != 'PASS'
        ):
            mark(
                'installation',
                result['fit_status'] if applicable else 'REVIEW',
                key + ': fabrication range/fit requires review.',
            )
        if result['status'] == 'PASS' and applicable:
            occurrence = (r['device_id'], r['occurrence'])
            if gate == 'placement':
                placement_metrics[occurrence].add(r['metric'])
                for feature in r['feature_ids']:
                    position_checks[feature].update(
                        ('x', 'y')
                        if r['metric'] == 'pattern'
                        else (r['metric'],)
                    )
                if (
                    r['metric'] == 'pattern'
                    or {'x', 'y'} <= placement_metrics[occurrence]
                ):
                    occurrence_gates[occurrence].add(gate)
            elif (
                gate != 'pattern'
                or r['metric'] != 'count'
                or result['actual'] == 1
            ):
                occurrence_gates[(r['device_id'], r['occurrence'])].add(gate)
            if gate == 'geometry':
                for feature in r['feature_ids']:
                    geometry_checks[feature].add(r['metric'])
        for feature in r['feature_ids']:
            owners[feature].add((r['device_id'], r['occurrence']))
    required = []
    for device in state['devices'].values():
        if not _reviewed(device) or device.get('scope') not in {
            'required',
            'excluded',
        }:
            mark(
                'ownership',
                'REVIEW',
                'Classify device row '
                + device['id']
                + ' and its installed occurrences.',
            )
        if device.get('scope') != 'required':
            if device.get('kind') == 'panel_assembly':
                mark(
                    'coverage',
                    'REVIEW',
                    'Panel assembly checks have not been established.',
                )
            continue
        required.append(device)
        if not device.get('model') or not device.get('occurrences'):
            mark(
                'sources',
                'REVIEW',
                'Exact model and occurrence list are incomplete: '
                + device['id'],
            )
        if device.get('source_conflicts') and not device.get(
            'conflicts_resolved'
        ):
            mark(
                'sources',
                'REVIEW',
                'Material/BOM model conflicts remain unresolved: '
                + device['id'],
            )
        reference = state['sources'].get(device.get('reference_id'), {})
        if (
            device.get('reference_id') not in device.get('references', [])
            or not reference.get('current')
            or not _reviewed(reference)
        ):
            mark(
                'sources',
                'REVIEW',
                'Review the model reference for device ' + device['id'],
            )
        for occurrence in device.get('occurrences', []):
            seen = occurrence_gates[(device['id'], occurrence)]
            needed = (
                ('geometry', 'placement', 'installation')
                if device.get('kind') == 'panel_assembly'
                else GATES[2:6]
            )
            for gate in needed:
                if gate not in seen:
                    mark(
                        gate,
                        'REVIEW',
                        f'{device["id"]} / {occurrence}: {gate} check incomplete.',
                    )
    physical = []
    for key, item in state['features'].items():
        if item.get('scope') == 'unresolved' or not _reviewed(item):
            mark(
                'coverage',
                'REVIEW',
                'Unclassified native features/dimensions remain.',
            )
        if item.get('scope') != 'physical':
            continue
        physical.append(item)
        if not owners[key]:
            mark(
                'ownership',
                'REVIEW',
                'Physical features have no reviewed device/assembly owner.',
            )
        if len(owners[key]) > 1:
            mark(
                'ownership',
                'FAIL',
                'A physical feature is assigned to multiple device occurrences: '
                + item['handle'],
            )
        metrics = geometry_checks[key]
        supported = (
            item['kind'] == 'CIRCLE'
            and bool(metrics & {'diameter', 'radius'})
            or item['kind'] == 'LINE'
            and ('length' in metrics or {'width', 'height'} <= metrics)
            or item['kind'] in {'LWPOLYLINE', 'POLYLINE'}
            and {'width', 'height'} <= metrics
            or item['kind'] == 'THREAD'
            and 'thread' in metrics
        )
        if supported:
            checked.add(key)
        if key not in checked:
            mark(
                'coverage',
                'REVIEW',
                'In-scope physical features have no completed applicable check.',
            )
        if not {'x', 'y'} <= position_checks[key]:
            mark(
                'placement',
                'REVIEW',
                'Physical feature positions are not completely checked from a reviewed datum.',
            )
    if not required or not physical or not state['requirements']:
        mark(
            'coverage',
            'REVIEW',
            'No complete nonempty panel scope has been established.',
        )
    if not required:
        for gate in GATES[2:6]:
            mark(
                gate,
                'REVIEW',
                'No reviewed installed-device/panel scope has been established.',
            )
    if not _reviewed({'review': state.get('coverage_review', {})}):
        mark(
            'coverage',
            'REVIEW',
            'Confirm complete sheet, page, repeated-instance and physical-feature coverage.',
        )
    if not state.get('complete'):
        mark(
            'coverage',
            'REVIEW',
            'Inventory or verification batch is incomplete.',
        )
    state['checks'] = results
    state['gates'] = gates
    state['accepted'] = all(item['status'] == 'PASS' for item in gates.values())
    state['status'] = (
        'PASS'
        if state['accepted']
        else 'FAIL'
        if any(v['status'] == 'FAIL' for v in gates.values())
        else 'REVIEW'
    )
    state['counts'] = dict(
        Counter(i['kind'] for i in state['features'].values())
    )
    return state


def save_assessment(state, path, *, cancel_event=None):
    """Revalidate before atomic export; a pending report stays explicitly REVIEW."""
    if not state.get('complete'):
        raise ValueError(
            'Finish the inventory/check batch before saving its assessment.'
        )
    target = Path(path).resolve()
    if target in {Path(s['path']).resolve() for s in state['sources'].values()}:
        raise ValueError(
            'Choose an output separate from every source drawing/report.'
        )
    refresh_sources(state, cancel_event=cancel_event)
    evaluate_assessment(state)
    temporary = None
    try:
        _cancel(cancel_event)
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', dir=target.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(state, stream, indent=2, allow_nan=False)
        _cancel(cancel_event)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_review_file(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if (
        not isinstance(data, dict)
        or data.get('kind') != 'whole_panel_verification'
        or data.get('schema_version') != 1
    ):
        raise ValueError('Choose a whole-panel verification JSON report.')
    for key in ('sources', 'features', 'devices', 'requirements'):
        if not isinstance(data.get(key), dict):
            raise ValueError('Invalid whole-panel review data.')
        if any(
            not isinstance(k, str) or not isinstance(v, dict)
            for k, v in data[key].items()
        ):
            raise ValueError('Invalid whole-panel review rows.')
    for item in data['sources'].values():
        if (
            not isinstance(item.get('path'), str)
            or not Path(item['path']).is_absolute()
            or item.get('kind')
            not in {'panel', 'outline', 'report', 'reference'}
        ):
            raise ValueError('Invalid whole-panel source path/type.')
    for group in ('sources', 'features', 'devices', 'requirements'):
        for item in data[group].values():
            if not isinstance(item.get('review', {}), dict):
                raise ValueError('Invalid review receipt.')
    for item in data['requirements'].values():
        if (
            item.get('gate') not in GATES[2:6]
            or item.get('metric') not in METRICS
            or not isinstance(item.get('feature_ids'), list)
            or any(not isinstance(i, str) for i in item['feature_ids'])
        ):
            raise ValueError('Invalid physical requirement.')
    return data
