"""Simpler printed tables preserve links, audit data and unapproved states."""

from copy import deepcopy
import json
import unicodedata

import pymupdf

from comparison.all_parts import collect_parts, export_parts_bundle
from input.pdf_dimensions import file_digest
from project_samples import write_bom
from test_bom_pdf_inventory import make_pdf


def test_compact_report_keeps_review_data_and_uses_printed_outline_fields(
    tmp_path,
):
    bom, reference = tmp_path / 'bom.pdf', tmp_path / 'switch & mounting.pdf'
    write_bom(
        bom,
        [
            dict(
                item='99',
                quantity='4',
                part_number='73-151-146-001',
                description='CONTROL SWITCH',
                location='01D2',
                manufacturer_info='ELECTROSWITCH - 74202AGP',
            )
        ],
    )
    make_pdf(reference, ['73-151-146-001 ELECTROSWITCH 74202AGP'])
    result = collect_parts(bom)
    result['search_scope'] = dict(kind='outline')
    result['report_roots'] = [str(tmp_path)]
    result['records'][0]['outline_tags'] = ['NP8', '01D2']
    result['records'][0]['candidates'] = [
        dict(
            path=str(reference),
            content_path=str(reference),
            content_sha256=file_digest(reference),
            manual=True,
            part_document=True,
            pages_hint=[1],
            comparison_eligible=False,
        )
    ]
    result['outline_nodes'] = [
        dict(
            tag='NP8',
            kind='nameplate',
            nameplate=dict(text='DISCONNECT SWITCH', source=dict(page=12)),
        ),
        dict(
            tag='MATERIAL:01D2:3',
            display_tag='01D2',
            parent_tag='NP8',
            kind='device_part',
            nameplate=dict(text='LOCAL CONTROL SWITCH', source=dict(page=12)),
        ),
        dict(
            tag='NP99',
            kind='nameplate',
            nameplate=dict(text='OUT OF SCOPE COMPONENT', source=dict(page=12)),
        ),
    ]
    before = deepcopy(result)
    target = tmp_path / 'new-report.pdf'
    export_parts_bundle(result, target)
    assert result == before
    with pymupdf.open(target) as document:
        manifest = json.loads(document.embfile_get('PEC All Parts.json'))
        text = unicodedata.normalize(
            'NFKC', '\n'.join(p.get_text() for p in document)
        )
        assert len(manifest['records']) == 1
        assert manifest['outline_nodes'] == before['outline_nodes']
        candidate = manifest['records'][0]['candidates'][0]
        assert candidate['path'] == str(reference)
        assert not candidate['comparison_eligible'] and not candidate.get(
            'verified'
        )
        for value in (
            'NP8',
            '01D2',
            '73-151-146-001',
            '74202AGP',
            'Qty 4',
            'Item 99',
            'Source p. 1',
            'PDF available',
            'Needs review',
            'DISCONNECT SWITCH',
            'LOCAL CONTROL SWITCH',
            'p. 12',
        ):
            assert value in text
        assert 'MATERIAL:01D2:3' not in text
        assert 'OUT OF SCOPE COMPONENT' not in text
        assert 'Item / quantity / source' not in text
        assert text.count('Part reference; dimensions require manual review.') == 1
        uris = {
            document.xref_get_key(xref, 'A/URI')[1]
            for page in document
            for xref, kind, *_ in page.annot_xrefs()
            if kind == pymupdf.PDF_ANNOT_LINK
        }
        assert reference.as_uri() + '#page=1' in uris
        for page in document:
            assert all(
                25 <= word[0] < word[2] <= 816 and word[3] <= 590
                for word in page.get_text('words')
            )
