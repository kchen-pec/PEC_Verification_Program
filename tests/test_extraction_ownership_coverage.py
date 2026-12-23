"""Uncertain callouts, owners and omitted sources must stay reviewable."""

import json
from unittest.mock import Mock

import pymupdf
import pytest

from comparison.component_assignment import compare_assigned_detail, suggest_assignments
from comparison.detail_part import compare_all_details, compare_detail_to_part
from comparison.report_verification import _model_pages
from comparison.bom_measurement_checks import numeric_part
from desktop_app import PanelPartApp
from input.annotations import parse_annotations
from input.panels import panel_coverage
from input.pdf_dimensions import extract_pdf_dimensions, file_digest, _quantity_labels
from output.pdf_review import apply_pdf_review
from parsing.pdf_dimensions import declared_units, parse_annotation
from test_annotations import record
from test_bom_pdf_inventory import make_pdf
from test_component_assignment import dimension, part
from test_report_verification import report, run_report, rewrite_report
from test_verification_speed import terminal


@pytest.mark.parametrize(
    'text',
    [
        '4X Ø.25 inch',
        '4× Ø.25 inch',
        '(4) Ø.25 inch',
        '4 HOLES Ø.25 inch',
        '.25 inch DIA., 4 HOLES',
        '.25 inch DIA. 4 PL',
    ],
)
def test_quantity_forms_keep_the_diameter_and_count(text):
    parsed = parse_annotation(text)
    assert (
        parsed['category'],
        parsed['value'],
        parsed['unit'],
        parsed['quantity'],
    ) == ('diameter', 0.25, 'inch', 4)


@pytest.mark.parametrize('text', ['4X Ø5 mm, 2 HOLES', '0X Ø5 mm'])
def test_conflicting_or_zero_quantities_are_not_guessed(text):
    assert parse_annotation(text) is None


@pytest.mark.parametrize(
    'text,thread',
    [
        ('2X M6 x 1-6H', 'M6 X 1-6H'),
        ('2X M6 TAP', 'M6'),
        ('2X 1/4-20 UNC-2B THRU', '1/4-20 UNC-2B'),
        ('2X 1/4-18 NPT', '1/4-18 NPT'),
    ],
)
def test_thread_forms_are_never_linear_measurements(text, thread):
    parsed = parse_annotation(text)
    assert (parsed['category'], parsed['thread'], parsed['quantity']) == (
        'thread',
        thread,
        2,
    )
    assert parsed['value'] is None


def test_unit_labels_require_agreement():
    assert declared_units('UNITS: MILLIMETERS') == 'mm'
    assert declared_units('DIMENSIONS = INCHES') == 'inch'
    assert declared_units('UNITS: MM\nALL DIMENSIONS IN INCHES') is None
    assert declared_units('Input 24 VDC; enclosure 6 inches') is None


def test_dxf_annotations_share_fraction_unit_and_thread_parsing():
    values, threads, unresolved = parse_annotations(
        [
            record('4X Ø1/4 inch', 'H1', 12),
            record('2X M6 x 1-6H', 'T1', 6),
        ],
        None,
    )
    assert not unresolved
    assert (values[0]['value'], values[0]['unit'], values[0]['quantity']) == (
        0.25,
        'inch',
        4,
    )
    assert threads[0]['quantity'] == 2
    assert not values[0]['verified'] and threads[0]['status'] == 'REVIEW'


def test_conflicting_adjacent_dxf_counts_stay_unresolved():
    values, _, unresolved = parse_annotations(
        [
            record('Ø.25', 'H1', 12),
            record('2 HOLES', 'Q1', 11.2),
            record('4 HOLES', 'Q2', 10.9),
        ],
        'inch',
    )
    assert values == []
    assert {item['source']['handle'] for item in unresolved} == {
        'H1',
        'Q1',
        'Q2',
    }


def test_fractional_dxf_cutouts_keep_their_feature_labels():
    values, _, _ = parse_annotations([
        record('1/2 inch CUTOUT', 'H1', 12),
        record('3/4 inch', 'H2', 8), record('CUTOUT', 'L2', 7.3),
    ], None)
    assert [item['feature'] for item in values] == ['cutout', 'cutout']


def test_dxf_tolerances_are_retained_and_reference_notes_stay_unresolved():
    values, _, unresolved = parse_annotations([record('0.50 +/-0.01', 'H1', 12), record('10 REF', 'R1', 4)], 'inch')
    assert values[0]['tolerance'] == {'plus': .01, 'minus': .01, 'unit': None}
    assert unresolved[0]['source']['handle'] == 'R1'


def test_ambiguous_pdf_count_does_not_choose_between_two_holes():
    items = [
        dict(text='Ø.25', bbox=[0, 0, 40, 10]),
        dict(text='Ø.5', bbox=[60, 0, 100, 10]),
        dict(text='4 HOLES', bbox=[40, 12, 60, 22]),
    ]
    parsed = [parse_annotation(item['text'], 'inch') for item in items]
    _, consumed = _quantity_labels(items, parsed)
    assert not consumed
    assert all(item['parse_incomplete'] for item in parsed[:2])


def _stacked(*lines):
    """One column of text lines; y is each line's top edge."""
    items = [dict(text=text, bbox=[100, y, 130, y + 10]) for text, y in lines]
    return items, [parse_annotation(item['text'], 'inch') for item in items]


@pytest.mark.parametrize(
    'lines',
    [
        # Count under the spacing, closer to it than to the hole.
        [('.25 DIA.', 100), ('1.50', 112), ('4 HOLES', 124)],
        [('Ø.188', 100), ('4 PL', 112), ('1.500', 124)],
        [('Ø.188', 100), ('4 PL', 113), ('1.500', 124)],
    ],
)
def test_hole_callout_keeps_its_count_over_a_nearer_spacing(lines):
    items, parsed = _stacked(*lines)
    _quantity_labels(items, parsed)
    hole = next(p for p in parsed if p and p['category'] == 'diameter')
    spacing = next(p for p in parsed if p and p['category'] == 'linear')
    assert hole['quantity'] == 4 and not hole.get('parse_incomplete')
    assert spacing['quantity'] == 1 and not spacing.get('parse_incomplete')


def test_count_between_two_lengths_attaches_to_neither():
    items, parsed = _stacked(('0.221', 100), ('(3 PL)', 112), ('0.750', 124))
    _, consumed = _quantity_labels(items, parsed)
    assert not consumed
    assert [(p['quantity'], p.get('parse_incomplete')) for p in parsed[::2]] == [
        (1, None),
        (1, None),
    ]


def test_rotated_pdf_count_stays_with_its_feature():
    items = [
        dict(text='Ø.25', bbox=[0, 0, 10, 40], direction=[0, 1]),
        dict(text='4 HOLES', bbox=[12, 0, 22, 40], direction=[0, 1]),
    ]
    parsed = [parse_annotation(item['text'], 'inch') for item in items]
    associations, consumed = _quantity_labels(items, parsed)
    assert associations == {0: [1]} and consumed == {1}
    assert parsed[0]['quantity'] == 4 and not parsed[0].get('parse_incomplete')


def test_unreadable_ocr_thread_is_retained_and_cannot_be_accepted_unchanged(
    tmp_path,
):
    source = tmp_path / 'scan.pdf'
    make_pdf(source, ['Scanned drawing'])
    recognize = lambda image: [
        dict(
            text='M6 x ?',
            confidence=0.99,
            bbox=dict(x0=20, y0=80, x1=160, y1=100),
        )
    ]
    result = extract_pdf_dimensions(
        source, 'PART', pages=[1], recognize=recognize
    )
    candidate = next(
        c
        for c in result['unresolved_dimensions']
        if c['display_value'] == 'M6 x ?'
    )
    assert candidate['category'] == 'thread' and candidate['parse_incomplete']
    assert candidate['source']['page'] == 1 and candidate['source']['bbox']
    assert not candidate['verified']
    decisions = dict(
        sha256=result['source']['sha256'],
        extraction_id=result['extraction_id'],
        selected_pages=[1],
        coverage_confirmed=False,
        decisions={
            candidate['id']: dict(action='accept', feature='mounting thread')
        },
    )
    with pytest.raises(ValueError, match='Valid thread specification'):
        apply_pdf_review(result, decisions)
    decisions['source_confirmation_version'] = 1
    decision = decisions['decisions'][candidate['id']]
    decision.update(thread='M6 x 1')
    unconfirmed = apply_pdf_review(result, decisions)
    assert unconfirmed['thread_callouts'][0]['requires_source_confirmation']
    assert not unconfirmed['thread_callouts'][0]['verified']
    assert unconfirmed['measurements'] == []
    decision.update(source_verified=True, correction_reason='Read pitch and diameter from the source crop')
    reviewed = apply_pdf_review(result, decisions)
    assert reviewed['thread_callouts'][0]['thread'] == 'M6 X 1'
    assert not reviewed['coverage_confirmed']


def test_pdf_unknown_units_and_omitted_pages_remain_explicit(tmp_path):
    source = tmp_path / 'parts.pdf'
    make_pdf(
        source, ['UNITS: MM\nALL DIMENSIONS IN INCHES\n4X .25 DIA.', 'M6 x ?']
    )
    result = extract_pdf_dimensions(source, 'PART', pages=[1], ocr_mode='never')
    candidate = next(
        c for c in result['unresolved_dimensions'] if c.get('value') == 0.25
    )
    assert candidate['quantity'] == 4 and candidate['unit'] is None
    assert 'Unit is not established' in candidate['review_reasons']
    assert result['omitted_pages'] == [2] and not result['coverage_confirmed']


def test_separate_native_hole_count_keeps_its_source_evidence(tmp_path):
    source = tmp_path / 'holes.pdf'
    make_pdf(source, ['UNITS: INCHES\n.25 DIA.\n4 HOLES'])
    result = extract_pdf_dimensions(source, 'PART', ocr_mode='never')
    candidate = next(
        c for c in result['unresolved_dimensions'] if c.get('value') == 0.25
    )
    assert candidate['quantity'] == 4
    assert candidate['quantity_evidence'][0]['text'] == '4 HOLES'
    assert (
        candidate['source']['bbox'][3]
        >= candidate['quantity_evidence'][0]['bbox'][3]
    )
    numeric, _ = numeric_part(result)
    assert numeric['measurements'][0]['quantity'] == 4
    assert not candidate['verified']


def test_bracketed_count_under_size_without_diameter_glyph(tmp_path):
    # Electroswitch 73-254-099-001 panel drilling: OCR loses the Ø.
    source = tmp_path / 'holes.pdf'
    make_pdf(source, ['UNITS: INCHES\n0.221\n(3 PL)'])
    result = extract_pdf_dimensions(source, 'PART', ocr_mode='never')
    candidate = next(
        c for c in result['unresolved_dimensions'] if c.get('value') == 0.221
    )
    assert candidate['quantity'] == 3
    assert candidate['quantity_evidence'][0]['text'] == '(3 PL)'
    assert not candidate['verified']


def test_ocr_count_on_native_dimension_stays_pending(tmp_path, monkeypatch):
    source = tmp_path / 'holes.pdf'
    make_pdf(source, ['UNITS: INCHES\n.25 DIA.'])
    native = extract_pdf_dimensions(source, 'PART', ocr_mode='never')
    box = next(
        c['source']['bbox']
        for c in native['unresolved_dimensions']
        if c.get('value') == 0.25
    )
    count = dict(
        text='4 HOLES',
        bbox=[box[0], box[3] + 1, box[2], box[3] + 12],
        method='ocr_0',
        confidence=0.99,
    )
    monkeypatch.setattr(
        'input.pdf_dimensions._ocr_tiles', lambda *a, **k: iter([count])
    )
    result = extract_pdf_dimensions(source, 'PART', ocr_mode='always')
    candidate = next(
        c for c in result['unresolved_dimensions'] if c.get('value') == 0.25
    )
    assert candidate['quantity'] == 4
    assert candidate['source']['extraction'] == 'ocr_0'
    assert (
        'OCR transcription needs visual confirmation'
        in candidate['review_reasons']
    )
    assert numeric_part(result)[0]['measurements'] == []


def test_old_page_cache_cannot_hide_new_callout_parsing(tmp_path):
    source, cache = tmp_path / 'holes.pdf', tmp_path / 'cache'
    make_pdf(source, ['UNITS: INCHES\n4X .25 DIA.'])
    stale = cache / f'{file_digest(source)}-v7-never-300'
    stale.mkdir(parents=True)
    (stale / 'page-1.json').write_text(
        json.dumps(dict(page={'candidate_ids': [], 'text': []}, candidates=[]))
    )
    result = extract_pdf_dimensions(
        source, 'PART', ocr_mode='never', cache_dir=cache
    )
    assert any(c.get('quantity') == 4 for c in result['unresolved_dimensions'])
    assert not result['pages'][0].get('cache_hit')


@pytest.mark.parametrize(
    'mode,expected', [('displayed_values', 'REVIEW'), ('verified', 'REVIEW')]
)
def test_suggested_ownership_does_not_confirm_a_component(mode, expected):
    panel = {'details': {'A': {'measurements': [dimension(1, 'H1')]}}}
    parts = {'part': part('P', 1)}
    report = compare_assigned_detail(
        panel,
        'A',
        parts,
        {'measurements:H1': 'part'},
        comparison_mode=mode,
        assignments_reviewed=False,
    )
    assert report['status'] == expected and report['quality_status'] == 'REVIEW'
    assert report['parts']['part']['association_status'] == 'UNCONFIRMED'
    assert not report['parts']['part']['geometry_verified']


def test_unchanged_suggestions_require_explicit_review_and_preserve_other_details():
    app = object.__new__(PanelPartApp)
    app.panel_data = {
        'details': {
            'A': {'measurements': [dimension(1, 'H1')]},
            'B': {'measurements': [dimension(2, 'H2')]},
        }
    }
    app.comparison_mode = 'displayed_values'
    app.comparison_scope = 'all'
    app.component_assignments, app.component_reports = {}, {}
    candidate = part('P', 1)
    candidate['measurements'].append(dimension(2, 'P2'))
    app.results = [
        dict(
            path='part',
            part=candidate,
            error=None,
            comparison=compare_all_details(
                app.panel_data, candidate, comparison_mode='displayed_values'
            ),
        )
    ]
    mappings = {
        'A': {'measurements:H1': 'part'},
        'B': {'measurements:H2': 'part'},
    }
    app._apply_component_assignments(mappings, reviewed=False)
    assert app._unreviewed_assignments == {'A', 'B'}
    # Re-comparison and local corrections reapply the map without approving it.
    app.component_assignments, app.component_reports = {}, {}
    app._apply_component_assignments(mappings)
    assert (
        app.results[0]['comparison']['results']['A']['association_status']
        == 'UNCONFIRMED'
    )
    other = app.component_reports['B']
    app._apply_component_assignments({'A': mappings['A']}, reviewed=True)
    assert app.component_reports['B'] is other
    assert app._unreviewed_assignments == {'B'}
    assert (
        app.results[0]['comparison']['results']['A']['association_status']
        == 'CONFIRMED'
    )


def test_a_suggested_layout_size_shows_review_until_applied():
    panel = {'details': {'A': {'measurements': [
        dict(dimension(0.88, 'H1'), category='diameter'),
        dimension(7.7, 'L1'),
    ]}}}
    candidate = part('P', 0.88)
    candidate['measurements'][0]['category'] = 'diameter'
    app = object.__new__(PanelPartApp)
    app.panel_data = panel
    app.comparison_mode, app.comparison_scope = 'displayed_values', 'cutout_diameter'
    app.component_assignments, app.component_reports = {}, {}
    app.results = [dict(path='part', part=candidate, error=None,
                        comparison=compare_all_details(
                            panel, candidate,
                            comparison_mode='displayed_values',
                            comparison_scope='cutout_diameter'))]
    mappings = suggest_assignments(
        panel, app.results, comparison_scope='cutout_diameter')
    assert mappings['A']['measurements:L1'] == 'assembly'

    def rows():
        check = app.results[0]['comparison']['results']['A']
        return app._detail_statuses()['A'], check['status']

    app._apply_component_assignments(mappings, reviewed=False)
    assert rows() == ('REVIEW', 'REVIEW')
    app._apply_component_assignments(mappings)  # comparing again
    assert rows() == ('REVIEW', 'REVIEW')
    app._apply_component_assignments(mappings, reviewed=True)
    assert rows() == ('PASS', 'PASS')


def test_unitless_numeric_pass_still_has_a_unit_review_note():
    item = dict(dimension(1, 'H1'), unit=None)
    candidate = part('P', 1)
    candidate['measurements'][0]['unit'] = None
    report = compare_detail_to_part(
        {'details': {'A': {'measurements': [item]}}},
        candidate,
        'A',
        comparison_mode='displayed_values',
    )
    assert report['status'] == 'PASS' and report['quality_status'] == 'REVIEW'
    assert (
        'drawing measurement units are unspecified' in report['review_reasons']
    )


def test_unloaded_sibling_sheets_are_flagged_without_adding_them(tmp_path):
    paths = [
        tmp_path / name
        for name in [
            'Enclosure_Sheet_1.dxf',
            'Enclosure_Sheet_2.dxf',
            'Other_Sheet_3.dxf',
        ]
    ]
    for path in paths:
        path.touch()
    result = panel_coverage([paths[0]])
    assert result['loaded_sources'] == [str(paths[0].resolve())]
    assert result['unchecked_sources'] == [str(paths[1].resolve())]
    assert not result['coverage_confirmed']
    assert panel_coverage(paths[:2])['unchecked_sources'] == []


@pytest.mark.parametrize('title', ['Mechanical dimensions', 'Dimensional drawing', 'Panel cut-out', 'Hole pattern'])
def test_model_pages_include_bookmarked_drawings_after_identity_pages(tmp_path, title):
    source = tmp_path / 'catalogue.pdf'
    make_pdf(
        source,
        [
            'MODEL P',
            'Introduction',
            'Dimensional drawing',
            'Hole pattern',
            'Wiring',
        ],
    )
    with pymupdf.open(source) as doc:
        doc.set_toc(
            [
                [1, 'Product', 1],
                [1, title, 3],
                [1, 'Wiring', 5],
            ]
        )
        doc.saveIncr()
    candidate = dict(
        identity_in_content=True, identity_pages=[1], mounting_pages=[4]
    )
    assert _model_pages(candidate, str(source)) == [1, 3, 4]
    candidate.update(pages_hint=[2], manual=True)
    assert _model_pages(candidate, str(source)) == [2]


def test_reviewed_page_selection_expands_one_report_row_without_approving_it(
    report, tmp_path, monkeypatch
):
    app, first, _, extract = run_report(report, tmp_path, monkeypatch)
    result = first[3][0]
    key = (
        result['report_sha256'],
        result['report_row']['id'],
        result['path'],
        result['part']['source']['sha256'],
    )
    app._pdf_page_selections = {key: [1, 2, 3]}
    app._run_comparison()
    done, _ = terminal(app)
    assert done[0] == 'done', done
    revised = done[3][0]
    assert revised['comparison']['page_coverage'] == dict(
        selected_pages=[1, 2, 3],
        omitted_pages=[],
        selection_reviewed=True,
        coverage_confirmed=False,
    )
    assert revised['comparison']['page_selection'] == 'reviewed page selection'
    assert done[3][1]['comparison']['pdf_pages'] == [2]
    assert done[3][4]['comparison']['pdf_pages'] == [1]
    assert all(
        not item.get('verified')
        for item in revised['part']['unresolved_dimensions']
    )
    assert (
        len(
            [
                note
                for note in revised['comparison']['notes']
                if note.startswith('PDF pages checked:')
            ]
        )
        == 1
    )


def test_shared_pdf_comparison_keeps_each_component_description(
    report, tmp_path, monkeypatch
):
    from comparison.report_verification import compare_report_part

    source, bom, pdf, manifest = report
    changed = rewrite_report(
        source,
        tmp_path / 'roles.pdf',
        lambda data: data['records'][4]['bom'].update(
            description='SECOND COMPONENT'
        ),
    )

    def compare(panel, part, row, **options):
        result = compare_report_part(panel, part, row, **options)
        result.setdefault('notes', []).append(row['bom']['description'])
        return result

    monkeypatch.setattr(
        'comparison.report_verification.compare_report_part', compare
    )
    _, done, _, _ = run_report(
        (changed, bom, pdf, manifest), tmp_path, monkeypatch
    )
    assert 'SECOND COMPONENT' not in done[3][0]['comparison']['notes']
    assert 'SECOND COMPONENT' in done[3][4]['comparison']['notes']


@pytest.mark.parametrize(
    'answer,expected',
    [('all', [1, 2, 3]), ('2-3', [2, 3]), ('9', None), (None, None)],
)
def test_page_review_action_validates_the_range_and_handles_cancel(
    answer, expected, monkeypatch
):
    app = object.__new__(PanelPartApp)
    app.result_tree = Mock()
    app.result_tree.selection.return_value = ['selected']
    result = dict(
        path='part.pdf',
        report_sha256='report',
        report_row={'id': 'row'},
        part=dict(
            part_number='P',
            source={'sha256': 'pdf'},
            selected_pages=[1],
            page_count=3,
        ),
    )
    app.result_lookup = {'selected': (result, 'A')}
    app.start_comparison = Mock()
    monkeypatch.setattr(
        'desktop_app.simpledialog.askstring', Mock(return_value=answer)
    )
    error = Mock()
    monkeypatch.setattr('desktop_app.messagebox.showerror', error)
    app.review_pdf_pages()
    if expected is None:
        app.start_comparison.assert_not_called()
        assert not app.__dict__.get('_pdf_page_selections')
        assert error.called == (answer is not None)
    else:
        assert app._pdf_page_selections == {
            ('report', 'row', 'part.pdf', 'pdf'): expected
        }
        app.start_comparison.assert_called_once()
