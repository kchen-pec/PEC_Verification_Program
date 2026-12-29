"""Local, paginated evidence viewer and explicit review import."""

import copy
import html
import json
import math
from pathlib import Path

from input.pdf_dimensions import file_digest
from parsing.pdf_dimensions import declared_units
from input.pdf_open import reading_pdf


def review_changes(candidate, decision, page=None):
    """Describe edits without treating edited values as original OCR evidence."""
    fields = ('value', 'unit', 'category', 'quantity', 'thread')
    changes = {
        key: {'extracted': candidate.get(key), 'reviewed': decision[key]}
        for key in fields
        if key in decision and decision[key] != candidate.get(key)
    }
    conflicts = []
    if 'value' in changes and candidate.get('value') is not None:
        conflicts.append(
            'Reviewed number differs from the number at the source annotation'
        )
    if 'category' in changes:
        conflicts.append(
            f"Reviewed measurement type differs from the extracted type ({candidate.get('category')})"
        )
    if 'quantity' in changes:
        conflicts.append(
            f"Reviewed quantity differs from the extracted quantity ({candidate.get('quantity', 1)})"
        )
    if 'thread' in changes:
        conflicts.append('Reviewed thread differs from the extracted thread callout')
    unit = candidate.get('unit')
    if unit is None and page:
        unit = page.get('declared_unit') or declared_units(
            '\n'.join(i['text'] for i in page.get('text', []))
        )
    if unit and decision.get('unit', unit) != unit:
        conflicts.append(
            f'Reviewed unit differs from the extracted/source unit ({unit})'
        )
    if (
        candidate.get('unit') is None
        and 'unit' in changes
        and 'category' in changes
    ):
        conflicts.append(
            'Both unit and measurement type were supplied; confirm they describe this source feature'
        )
    return changes, conflicts


def apply_pdf_review(result, review):
    if review.get('sha256') != result.get('source', {}).get('sha256'):
        raise ValueError('Review does not match the source PDF fingerprint')
    if review.get('selected_pages') != result.get('selected_pages'):
        raise ValueError('Review page selection does not match extraction')
    if (
        not result.get('extraction_id')
        or review.get('extraction_id') != result['extraction_id']
    ):
        raise ValueError('Review belongs to a different extraction run')
    decisions = review.get('decisions', {})
    candidates = {c['id']: c for c in result['unresolved_dimensions']}
    if len(candidates) != len(result['unresolved_dimensions']):
        raise ValueError('Extraction contains duplicate candidate IDs')
    if not isinstance(decisions, dict) or set(decisions) - set(candidates):
        raise ValueError('Review contains unknown candidate IDs')
    manual_measurements = review.get('manual_measurements', [])
    if not isinstance(manual_measurements, list):
        raise ValueError('Manual measurements must be a list')
    output = copy.deepcopy(result)
    output['unresolved_dimensions'] = []
    output['review_decisions'] = decisions
    for identifier, candidate in candidates.items():
        decision = decisions.get(identifier, {})
        if not isinstance(decision, dict):
            raise ValueError(f'Invalid review decision for {identifier}')
        action = decision.get('action', 'pending')
        if action not in {'accept', 'reject', 'pending'}:
            raise ValueError(f'Invalid review action for {identifier}')
        if action == 'pending':
            output['unresolved_dimensions'].append(copy.deepcopy(candidate))
            continue
        if action == 'reject':
            continue
        item = copy.deepcopy(candidate)
        quantity = decision.get('quantity', item.get('quantity', 1))
        if type(quantity) is not int or quantity < 1:
            raise ValueError(
                f'Positive integer quantity required for {identifier}'
            )
        item['quantity'] = quantity
        if item['category'] == 'thread':
            from parsing.pdf_dimensions import parse_annotation

            thread = decision.get('thread', item.get('thread', ''))
            parsed = parse_annotation(thread) if isinstance(thread, str) else None
            if not parsed or parsed['category'] != 'thread':
                raise ValueError(
                    f'Valid thread specification required for {identifier}'
                )
            item['thread'] = parsed['thread']
        if item['category'] != 'thread':
            value = decision.get('value', item['value'])
            if (
                isinstance(value, bool)
                or not isinstance(value, (float, int))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f'Invalid reviewed value for {identifier}')
            unit = decision.get('unit', item['unit'])
            if unit not in {'mm', 'cm', 'inch', 'degree'}:
                raise ValueError(
                    f'Explicit reviewed unit required for {identifier}'
                )
            category = decision.get('category', item['category'])
            if category not in {'linear', 'diameter', 'radius', 'angle'} or (
                category == 'angle'
            ) != (unit == 'degree'):
                raise ValueError(f'Invalid category/unit for {identifier}')
            item.update(value=value, unit=unit, category=category)
        feature = decision.get('feature', '')
        if not isinstance(feature, str):
            raise ValueError(
                f'Feature description must be text for {identifier}'
            )
        feature = feature.strip()
        if not feature:
            raise ValueError(
                f'Feature/applicability description required for {identifier}'
            )
        item.update(
            feature=feature,
            verified=True,
            status='RESOLVED',
            review_reasons=[],
            reason=None,
        )
        item['source']['review'] = 'explicit_user_review'
        page = next(
            (
                p
                for p in result.get('pages', [])
                if p['page'] == candidate['source']['page']
            ),
            None,
        )
        changes, conflicts = review_changes(candidate, decision, page)
        if changes:
            item['original_annotation'] = {
                key: copy.deepcopy(candidate.get(key))
                for key in (
                    'display_value',
                    'value',
                    'unit',
                    'category',
                    'quantity',
                    'thread',
                )
            }
            item['review_changes'] = changes
        correction_reason = decision.get('correction_reason', '')
        confirmed = (
            decision.get('source_verified') is True
            and isinstance(correction_reason, str)
            and bool(correction_reason.strip())
        )
        if conflicts:
            item['evidence_conflicts'] = conflicts
            item['source_correction_confirmed'] = confirmed
        # Existing accepted reviews predate the optional source-check workflow.
        # Keep those approvals; do not retroactively turn them into pending work.
        source_check_requested = (
            review.get('source_confirmation_version') == 1
            or 'source_verified' in decision
        )
        if conflicts and not confirmed and source_check_requested:
            # An explicit Accept decision is enough to include the corrected
            # value in numeric matching. Keep it unverified and attach the
            # conflict so it appears in Matches with a review flag, rather than
            # trapping a user-approved value in Pending Review indefinitely.
            item.update(
                verified=False,
                status='REVIEW',
                review_reasons=conflicts,
                reason='; '.join(conflicts),
                requires_source_confirmation=True,
            )
            output['thread_callouts' if item['category'] == 'thread' else 'measurements'].append(item)
            continue
        if conflicts and not source_check_requested:
            item['review_approval'] = 'existing_user_approval_preserved'
        output[
            'thread_callouts'
            if item['category'] == 'thread'
            else 'measurements'
        ].append(item)
    page_numbers = set(review.get('selected_pages', []))
    manual_ids = set()
    for index, manual in enumerate(manual_measurements, 1):
        if not isinstance(manual, dict):
            raise ValueError(f'Invalid manual measurement {index}')
        identifier = manual.get('id')
        if (
            not isinstance(identifier, str)
            or not identifier.startswith('manual-')
            or identifier in manual_ids
        ):
            raise ValueError(
                f'Invalid or duplicate ID for manual measurement {index}'
            )
        manual_ids.add(identifier)
        page_number = manual.get('page')
        if type(page_number) is not int or page_number not in page_numbers:
            raise ValueError(
                f'Manual measurement {identifier} must cite a selected PDF page'
            )
        value, unit, category = (
            manual.get('value'),
            manual.get('unit'),
            manual.get('category'),
        )
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(
                f'Invalid value for manual measurement {identifier}'
            )
        if unit not in {'mm', 'cm', 'inch', 'degree'}:
            raise ValueError(
                f'Explicit unit required for manual measurement {identifier}'
            )
        if category not in {'linear', 'diameter', 'radius', 'angle'} or (
            category == 'angle'
        ) != (unit == 'degree'):
            raise ValueError(
                f'Invalid category/unit for manual measurement {identifier}'
            )
        quantity = manual.get('quantity', 1)
        if type(quantity) is not int or quantity < 1:
            raise ValueError(
                f'Positive integer quantity required for manual measurement {identifier}'
            )
        feature = manual.get('feature')
        if not isinstance(feature, str) or not feature.strip():
            raise ValueError(
                f'Feature/applicability description required for manual measurement {identifier}'
            )
        reason = manual.get('correction_reason')
        if (
            manual.get('source_verified') is not True
            or not isinstance(reason, str)
            or not reason.strip()
        ):
            raise ValueError(
                f'Manual measurement {identifier} requires source verification and a reason'
            )
        item = {
            'id': identifier,
            'category': category,
            'value': value,
            'unit': unit,
            'quantity': quantity,
            'feature': feature.strip(),
            'display_value': manual.get('display_value') or str(value),
            'verified': True,
            'status': 'RESOLVED',
            'review_reasons': [],
            'reason': None,
            'source': {
                'type': 'PDF',
                'pdf_file': result.get('source', {}).get('pdf_file'),
                'sha256': result.get('source', {}).get('sha256'),
                'page': page_number,
                'extraction': 'manual_review',
                'manual_entry': True,
            },
            'source_correction_confirmed': True,
            'correction_reason': reason.strip(),
        }
        output['measurements'].append(item)
    output['coverage_confirmed'] = review.get('coverage_confirmed') is True
    if output['coverage_confirmed'] and output['unresolved_dimensions']:
        raise ValueError(
            'Resolve or reject every candidate before confirming selected-page coverage'
        )
    output['status'] = (
        'EXTRACTED'
        if output['coverage_confirmed']
        and (output['measurements'] or output['thread_callouts'])
        else 'REVIEW'
    )
    return output


def write_pdf_review(result, directory):
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    result = copy.deepcopy(result)  # issues added below stay out of the caller's data
    pymupdf.TOOLS.mupdf_warnings()
    directory = Path(directory)
    if directory.exists() and any(directory.iterdir()):
        raise ValueError('Review directory must be new or empty')
    source = result['source']['pdf_file']
    if file_digest(source) != result['source']['sha256']:
        raise ValueError('Source PDF changed since extraction')
    directory.mkdir(parents=True, exist_ok=True)
    evidence = {}
    with reading_pdf(source) as doc:
        opening_warnings = pymupdf.TOOLS.mupdf_warnings()
        if opening_warnings and result['pages']:
            result['pages'][0]['issues'].append(
                f'MuPDF diagnostics while opening preview: {opening_warnings}'
            )
        for record in result['pages']:
            page = doc[record['page'] - 1]
            page.set_rotation(0)
            scale = min(2, 1600 / max(page.rect.width, page.rect.height))
            try:
                page.get_pixmap(
                    matrix=pymupdf.Matrix(scale, scale), alpha=False
                ).save(str(directory / f"page-{record['page']}.png"))
            except (RuntimeError, ValueError) as exc:
                record['issues'].append(
                    f'Page preview could not be rendered: {exc}'
                )
            page_warnings = pymupdf.TOOLS.mupdf_warnings()
            if page_warnings:
                record['issues'].append(
                    f'MuPDF diagnostics while rendering preview: {page_warnings}'
                )
        for index, candidate in enumerate(result['unresolved_dimensions']):
            if candidate.get('bare_integer'):
                continue
            page = doc[candidate['source']['page'] - 1]
            page.set_rotation(0)
            box = pymupdf.Rect(candidate['source']['bbox'])
            clip = (
                pymupdf.Rect(box.x0 - 30, box.y0 - 25, box.x1 + 30, box.y1 + 25)
                & page.rect
            )
            if clip.is_empty:
                continue
            filename = f'evidence-{index}.png'
            try:
                page.get_pixmap(
                    matrix=pymupdf.Matrix(3, 3), clip=clip, alpha=False
                ).save(str(directory / filename))
                evidence[candidate['id']] = filename
            except (RuntimeError, ValueError) as exc:
                record = next(
                    r
                    for r in result['pages']
                    if r['page'] == candidate['source']['page']
                )
                record['issues'].append(
                    f'Candidate preview could not be rendered: {exc}'
                )
            preview_warnings = pymupdf.TOOLS.mupdf_warnings()
            if preview_warnings:
                record = next(
                    r
                    for r in result['pages']
                    if r['page'] == candidate['source']['page']
                )
                record['issues'].append(
                    f'MuPDF diagnostics while rendering evidence: {preview_warnings}'
                )
    (directory / 'extraction.json').write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8'
    )
    data = json.dumps(result, ensure_ascii=False).replace('<', '\\u003c')
    title = html.escape(result['part_number'])
    template = """<!doctype html><meta charset="utf-8"><title>PDF dimension review</title>
<style>
:root{color-scheme:light;--ink:#172b3a;--muted:#607486;--line:#dbe4ec;--paper:#fff;--canvas:#f3f6f9;--blue:#1769aa;--blue-soft:#e8f2fb;--amber:#9a5a08;--shadow:0 8px 24px #20364a12}
*{box-sizing:border-box}body{margin:0;background:var(--canvas);color:var(--ink);font:15px/1.5 "Segoe UI",system-ui,-apple-system,sans-serif}header{padding:24px clamp(18px,4vw,52px) 18px;background:var(--paper);border-bottom:1px solid var(--line);box-shadow:0 2px 8px #20364a08}h1{font-size:24px;line-height:1.25;margin:0 0 7px;letter-spacing:-.02em}header p{color:var(--muted);margin:0 0 17px;max-width:920px}.toolbar{display:flex;align-items:center;gap:9px;flex-wrap:wrap}button,input,select{font:inherit}button,select,input:not([type=checkbox]){min-height:38px;border:1px solid #cbd7e1;border-radius:7px;background:#fff;color:var(--ink);padding:7px 10px}button{cursor:pointer;font-weight:600;transition:background .15s,border-color .15s}button:hover{border-color:var(--blue);background:var(--blue-soft)}button#download{color:white;background:var(--blue);border-color:var(--blue)}button#download:hover{background:#10578e}#search{width:min(340px,100%)}#page{min-width:170px}.toolbar label{display:flex;align-items:center;gap:7px;min-height:38px;padding:4px 9px;border:1px solid var(--line);border-radius:7px;background:#f8fafc;color:#40586a}.toolbar label select{min-height:30px;padding:3px 8px}label input[type=checkbox]{accent-color:var(--blue);width:16px;height:16px;margin:0}main{display:grid;grid-template-columns:minmax(370px,1.05fr) minmax(350px,.95fr);gap:18px;padding:18px clamp(18px,4vw,52px);align-items:start}#list{max-height:calc(100vh - 210px);min-height:260px;overflow:auto;padding:2px 8px 2px 2px;scrollbar-color:#bdcbd7 transparent}.card{background:var(--paper);padding:15px 16px;margin:0 0 11px;border:1px solid var(--line);border-radius:10px;box-shadow:0 2px 6px #20364a08;cursor:pointer;transition:border-color .15s,box-shadow .15s}.card:hover{border-color:#a9c8e1;box-shadow:var(--shadow)}.card.active{border:1px solid var(--blue);box-shadow:0 0 0 3px #1769aa1a}.card>b{display:block;font-size:16px;margin-bottom:3px}.card small{display:block;color:var(--muted);margin:4px 0}.card input:not([type=checkbox]),.card select{margin:5px 6px 2px 0;max-width:100%}.card input[type=number]{width:112px}.card input[placeholder="Feature / applies to which part"]{width:min(360px,100%)}.card label{display:flex;align-items:center;gap:7px;color:#365369}.preview{position:sticky;top:16px;background:var(--paper);border:1px solid var(--line);border-radius:10px;padding:14px;box-shadow:var(--shadow);min-height:260px}.preview p{margin:0 0 10px;color:var(--muted);font-size:13px}#crop{display:block;border-radius:6px;background:#f8fafc;margin-bottom:10px}svg{display:block;width:100%;max-height:calc(100vh - 300px);min-height:220px;background:#f8fafc;border:1px solid #e7edf2;border-radius:6px}#notice{color:var(--amber);margin:12px 0 0;font-size:13px}@media(max-width:900px){main{grid-template-columns:1fr}.preview{position:static}#list{max-height:55vh}svg{max-height:65vh}}@media(max-width:560px){header{padding:18px 14px}main{padding:14px;gap:12px}.toolbar{align-items:stretch}.toolbar>*{width:100%!important}h1{font-size:21px}}
</style><header><h1>__TITLE__ — PDF dimension review</h1>
<p>Read the highlighted source before accepting a dimension. Native text and OCR are evidence, not proof of part applicability. Page numbers are PDF page numbers.</p>
<p id="pageCoverage"></p>
<div class="toolbar"><input id="search" placeholder="Search value, text, or review reason"><select id="page"></select>
<label><input type="checkbox" id="integers">Show isolated integers</label>
<label>Unspecified units <select id="defaultUnit"><option value="">Choose from drawing</option><option value="inch">inch</option><option value="mm">mm</option><option value="cm">cm</option></select></label>
<label><input type="checkbox" id="coverage">All selected pages reviewed</label>
<button id="reject">Reject shown</button><button id="manualToggle">Enter a missed measurement</button><button id="download">Download reviewed JSON</button></div>
<section id="manualForm" hidden style="margin-top:14px;padding:12px;border:1px solid var(--line);border-radius:8px;background:#f8fafc">
<strong>Add a measurement read directly from the PDF</strong><p style="margin:4px 0 10px;color:var(--muted)">Use this when OCR missed a required value. Check the page drawing first; entries stay specific to this PDF and page.</p>
<div class="toolbar"><label>PDF page <select id="manualPage"></select></label><input id="manualValue" type="number" step="any" placeholder="Value">
<select id="manualUnit"><option value="">Unit</option><option value="inch">inch</option><option value="mm">mm</option><option value="cm">cm</option><option value="degree">degree</option></select>
<select id="manualCategory"><option value="linear">linear</option><option value="diameter">diameter</option><option value="radius">radius</option><option value="angle">angle</option></select>
<input id="manualQuantity" type="number" min="1" step="1" value="1" placeholder="Quantity"><input id="manualFeature" placeholder="Feature / applies to which part">
<input id="manualReason" placeholder="What did you verify on the page?" style="min-width:250px"><label><input type="checkbox" id="manualVerified">I checked this value on the PDF page</label><button id="saveManual">Add measurement</button></div></section>
<div id="manualEntries"></div><p id="notice"></p></header>
<main><div id="list"></div><div class="preview"><p id="caption"></p><img id="crop" alt="Dimension evidence crop" style="max-width:100%;max-height:220px;object-fit:contain"><svg id="drawing"></svg></div></main>
<script>
const data=__DATA__, evidence=__EVIDENCE__, items=data.unresolved_dimensions;
let decisions={};try{decisions=JSON.parse(localStorage.getItem(data.extraction_id)||'{}')}catch(e){}
function persist(){try{localStorage.setItem(data.extraction_id,JSON.stringify(decisions))}catch(e){}}
let manualMeasurements=[];try{manualMeasurements=JSON.parse(localStorage.getItem(data.extraction_id+'-manual')||'[]')}catch(e){}
function persistManual(){try{localStorage.setItem(data.extraction_id+'-manual',JSON.stringify(manualMeasurements))}catch(e){}}
let visibleIds=[];
const $=id=>document.getElementById(id), page=$('page');
const omitted=Array.from({length:data.page_count||0},(_,i)=>i+1).filter(p=>!data.selected_pages.includes(p));
$('pageCoverage').textContent=`Selected PDF pages: ${data.selected_pages.join(', ')}. Unchecked pages: ${omitted.join(', ')||'none'}. Coverage confirmation applies only to the selected pages.`;
page.add(new Option('All selected pages','all'));
data.pages.forEach(p=>page.add(new Option(`Page ${p.page} (${p.candidate_ids.length} candidates)`,p.page)));
function node(tag,text){const n=document.createElement(tag);n.textContent=text;return n}
function preview(c){$('crop').hidden=!evidence[c.id];if(evidence[c.id])$('crop').src=evidence[c.id];const p=data.pages.find(p=>p.page===c.source.page);const svg=$('drawing');svg.replaceChildren();svg.setAttribute('viewBox',`0 0 ${p.width} ${p.height}`);const ns='http://www.w3.org/2000/svg';const img=document.createElementNS(ns,'image');img.setAttribute('href',`page-${p.page}.png`);img.setAttribute('width',p.width);img.setAttribute('height',p.height);svg.append(img);const [x,y,x1,y1]=c.source.bbox;const box=document.createElementNS(ns,'rect');Object.entries({x:x-3,y:y-3,width:x1-x+6,height:y1-y+6,fill:'#ffcc0044',stroke:'#d94a00','stroke-width':1.5}).forEach(([k,v])=>box.setAttribute(k,v));svg.append(box);$('caption').textContent=`Page ${p.page} • ${c.id} • ${c.source.extraction} — ${p.issues.join('; ')}`;}
function render(){visibleIds=[];const list=$('list');list.replaceChildren();const query=$('search').value.toLowerCase();let visible=0;
 for(const c of items){if(c.bare_integer&&!$('integers').checked)continue;if(page.value!=='all'&&c.source.page!==Number(page.value))continue;if(!JSON.stringify(c).toLowerCase().includes(query))continue;visible++;visibleIds.push(c.id);const d={action:'pending',value:c.value,unit:c.unit||$('defaultUnit').value||null,category:c.category,quantity:c.quantity||1,thread:c.thread,feature:'',...(decisions[c.id]||{})};const card=node('div','');card.className='card';card.append(node('b',`Page ${c.source.page}: ${c.display_value}`),node('small',c.reason));card.onclick=()=>preview(c);
 const original=node('small',`Original evidence: ${c.display_value}; value ${c.value??'?'}; unit ${c.unit||'unknown'}; type ${c.category}`);card.append(original);
 const editNotice=node('small',''), confirmation=document.createElement('label'), verified=document.createElement('input'), reason=document.createElement('input');
 verified.type='checkbox';verified.checked=d.source_verified===true;reason.placeholder='Why this correction matches the highlighted source';reason.value=d.correction_reason||'';reason.style.width='90%';
 confirmation.append(verified,document.createTextNode(' I checked the corrected value, unit, and feature in this source crop'));
 function refreshEdit(){const p=data.pages.find(p=>p.page===c.source.page);const sourceUnit=c.unit||p?.declared_unit;
  const changed=(c.value!==null&&d.value!==c.value)||(sourceUnit&&d.unit!==sourceUnit)||d.category!==c.category||d.quantity!==(c.quantity||1)||(d.thread??c.thread)!==c.thread;
  editNotice.textContent=changed?'Source check required: this edit changes the extracted number, unit, type, count, or thread. It stays pending until confirmed with a reason.':'';
 confirmation.hidden=!changed;reason.hidden=!changed;}
 verified.onchange=()=>{d.source_verified=verified.checked;decisions[c.id]=d;persist()};reason.onchange=()=>{d.correction_reason=reason.value;decisions[c.id]=d;persist()};
 card.append(editNotice,confirmation,reason);refreshEdit();
 const action=document.createElement('select');['pending','accept','reject'].forEach(a=>action.add(new Option(a,a)));action.value=d.action;action.onchange=()=>{d.action=action.value;decisions[c.id]=d;persist()};card.append(action);
 if(c.category!=='thread'){const value=document.createElement('input');value.type='number';value.step='any';value.value=d.value===null?'':d.value;value.onchange=()=>{d.value=value.value.trim()===''?null:Number(value.value);d.source_verified=false;verified.checked=false;decisions[c.id]=d;persist();refreshEdit()};card.append(value);const unit=document.createElement('select');['','inch','mm','cm','degree'].forEach(u=>unit.add(new Option(u||'Unit?',u)));unit.value=d.unit||'';unit.onchange=()=>{d.unit=unit.value;d.source_verified=false;verified.checked=false;decisions[c.id]=d;persist();refreshEdit()};card.append(unit);const category=document.createElement('select');['linear','diameter','radius','angle'].forEach(k=>category.add(new Option(k,k)));category.value=d.category;category.onchange=()=>{d.category=category.value;d.source_verified=false;verified.checked=false;decisions[c.id]=d;persist();refreshEdit()};card.append(category);}
 if(c.category==='thread'){const thread=document.createElement('input');thread.value=d.thread;thread.onchange=()=>{d.thread=thread.value;d.source_verified=false;verified.checked=false;decisions[c.id]=d;persist();refreshEdit()};card.append(thread);}const qty=document.createElement('input');qty.type='number';qty.min=1;qty.step=1;qty.title='Quantity';qty.value=d.quantity;qty.onchange=()=>{d.quantity=Number(qty.value);d.source_verified=false;verified.checked=false;decisions[c.id]=d;persist();refreshEdit()};card.append(qty);
 const feature=document.createElement('input');feature.placeholder='Feature / applies to which part';feature.value=d.feature;feature.onchange=()=>{d.feature=feature.value;decisions[c.id]=d;persist()};card.append(feature);list.append(card);}
 $('notice').textContent=`${visible} candidates shown; ${data.pages.filter(p=>p.issues.length).length} pages have extraction issues. Download decisions to save a portable review file.`;
 if(!visible&&page.value!=='all'){const p=data.pages.find(p=>p.page===Number(page.value));preview({id:'no candidates',source:{page:p.page,bbox:[0,0,0,0],extraction:'page review'}});}}
$('defaultUnit').onchange=render;page.onchange=render;$('search').oninput=render;$('integers').onchange=render;
data.selected_pages.forEach(p=>$('manualPage').add(new Option(`Page ${p}`,p)));
$('manualToggle').onclick=()=>{$('manualForm').hidden=!$('manualForm').hidden};
$('manualPage').onchange=()=>{const p=data.pages.find(p=>p.page===Number($('manualPage').value));if(p)preview({id:'manual entry',source:{page:p.page,bbox:[0,0,0,0],extraction:'manual review'}})};
function renderManual(){const box=$('manualEntries');box.replaceChildren();manualMeasurements.forEach((m,i)=>{const row=node('div',`Added from page ${m.page}: ${m.value} ${m.unit} ${m.category}, quantity ${m.quantity} — ${m.feature}`);row.style.cssText='margin-top:7px;padding:8px 10px;background:#e8f2fb;border-radius:6px';const remove=node('button','Remove');remove.style.marginLeft='10px';remove.onclick=()=>{manualMeasurements.splice(i,1);persistManual();renderManual()};row.append(remove);box.append(row)})}
$('saveManual').onclick=()=>{const value=$('manualValue').value.trim(),unit=$('manualUnit').value,category=$('manualCategory').value,quantity=Number($('manualQuantity').value),feature=$('manualFeature').value.trim(),reason=$('manualReason').value.trim(),pageNumber=Number($('manualPage').value);if(value===''||!Number.isFinite(Number(value))||Number(value)<0||!unit||!feature||!reason||!$('manualVerified').checked||!Number.isInteger(quantity)||quantity<1||(category==='angle')!==(unit==='degree')){alert('Enter a value, compatible unit and type, positive quantity, feature, and source-check reason. Check the PDF page before adding it.');return}manualMeasurements.push({id:`manual-${Date.now()}-${manualMeasurements.length+1}`,page:pageNumber,value:Number(value),unit,category,quantity,feature,correction_reason:reason,source_verified:true});persistManual();renderManual();$('manualValue').value='';$('manualFeature').value='';$('manualReason').value='';$('manualVerified').checked=false};
$('reject').onclick=()=>{visibleIds.forEach(id=>{decisions[id]={...(decisions[id]||{}),action:'reject'}});persist();render()};
 $('download').onclick=()=>{if($('coverage').checked&&items.some(c=>!decisions[c.id]||decisions[c.id].action==='pending')){alert('Resolve or reject every candidate before confirming coverage.');return}if(Object.values(decisions).some(d=>d.action==='accept'&&(!d.feature.trim()||(d.category!=='thread'&&(!d.unit||d.value===null||!Number.isFinite(d.value)))))){alert('Accepted candidates require a unit and feature description.');return}for(const c of items){const d=decisions[c.id];if(!d||d.action!=='accept')continue;const p=data.pages.find(p=>p.page===c.source.page),sourceUnit=c.unit||p?.declared_unit;const changed=(c.value!==null&&d.value!==c.value)||(sourceUnit&&d.unit!==sourceUnit)||d.category!==c.category||d.quantity!==(c.quantity||1)||(d.thread??c.thread)!==c.thread;if(changed&&(d.source_verified!==true||!String(d.correction_reason||'').trim())){alert(`Page ${c.source.page}, ${c.display_value}: check the correction against the PDF crop and enter why it is correct. This acceptance cannot be imported until confirmed.`);return}}const payload={source_confirmation_version:1,sha256:data.source.sha256,extraction_id:data.extraction_id,selected_pages:data.selected_pages,coverage_confirmed:$('coverage').checked,decisions,manual_measurements:manualMeasurements,extraction:data};const url=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:'application/json'}));const a=node('a','');a.href=url;const partName=(data.part_number||'part').replace(/[<>:"\/\\|?*]/g,'-').trim().replace(/[. ]+$/,'')||'part';a.download=`${partName}-reviewed.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)};
 render();renderManual();if(items.length)preview(items[0]);
</script>"""
    target = directory / 'index.html'
    target.write_text(
        template.replace('__TITLE__', title)
        .replace('__DATA__', data)
        .replace('__EVIDENCE__', json.dumps(evidence)),
        encoding='utf-8',
    )
    return target
