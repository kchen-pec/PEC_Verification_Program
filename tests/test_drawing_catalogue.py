"""Known drawing links improve retrieval without inheriting a CSV's approvals."""

from copy import deepcopy
import csv
import json
from pathlib import Path
import sqlite3
import threading
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from comparison.bom_pdf_inventory import build_bom_inventory, confirm_bom_pdf, validate_inventory
from comparison.drawing_catalogue import (
    FIELDS,
    apply_drawing_links,
    discovery_reason,
    evaluate_drawing_search,
    export_drawing_list,
    import_drawing_list,
    read_links,
)
from comparison.pdf_choices import pdf_choice_label, visible_pdf_choices
from comparison.pdf_match_memory import read_reviews, reject_bom_pdf
from input.pdf_dimensions import PdfExtractionCancelled, file_digest
from test_bom_pdf_inventory import make_bom, make_pdf
from test_bom_workflow import connected_project, workflow, wait_ui


def drawing_csv(path, rows):
    with path.open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


@pytest.fixture
def catalogue(tmp_path):
    bom = tmp_path / 'bom.pdf'
    make_bom(bom, [('W-100', 'ABB - CL-100R')])
    library = tmp_path / 'accessible'
    library.mkdir()
    engineer = tmp_path / 'engineer export'
    engineer.mkdir()
    drawing = engineer / '934021, mounting.pdf'
    make_pdf(drawing, ['PART MOUNTING\nALL DIMENSIONS IN INCHES\n.875 DIA.'])
    index = tmp_path / 'settings' / 'folder-index'
    store = index.parent / 'reviewed-pdfs.sqlite'
    csv_path = drawing_csv(
        tmp_path / 'drawing links.csv',
        [
            dict(
                part_number='W-100',
                manufacturer_info='ABB - CL-100R',
                path=str(drawing.relative_to(tmp_path)),
                drawing_number='934021',
                revision='A',
                pages='1',
                document_type='mounting',
                status='approved',
                sha256=file_digest(drawing),
                review_note='Engineering list',
            )
        ],
    )
    return bom, library, drawing, index, store, csv_path


def find(catalogue, **kwargs):
    bom, library, _, index, _, _ = catalogue
    return build_bom_inventory(
        bom,
        [library],
        folder_index_directory=index,
        automatic_text=False,
        pdf_discovery_only=True,
        **kwargs,
    )


def test_catalogue_finds_an_unrecognizable_pdf_outside_search_roots_without_approving(
    catalogue,
):
    bom, _, drawing, _, store, csv_path = catalogue
    assert not find(catalogue)['items'][0]['candidates']
    assert import_drawing_list(csv_path, store, file_digest(bom)) == 1
    project = find(catalogue)
    item = project['items'][0]
    assert len(item['candidates']) == 1
    candidate = item['candidates'][0]
    assert candidate['path'] == str(drawing)
    assert candidate['dimension_pages'] == [1]
    assert candidate['pages_hint'] == [1]
    assert candidate['catalogue_link']['revision'] == 'A'
    assert not item.get('confirmed_pdf') and not candidate.get('pdf_review')
    assert not candidate.get('manual') and candidate['score'] == 0
    assert read_reviews(store) == {}
    assert project['drawing_catalogue']['linked_parts'] == 1
    assert 'Engineering drawing link' in pdf_choice_label(candidate)
    assert 'review' in discovery_reason(item)
    validate_inventory(json.loads(json.dumps(project)))


def test_drawing_number_links_use_whole_identifiers_and_keep_all_bom_rows(
    catalogue,
):
    bom, library, _, _, store, csv_path = catalogue
    drawing = library / 'dwg-73-123-555 Mounting.pdf'
    wrong = library / 'dwg-73-123-5551 Mounting.pdf'
    make_pdf(drawing, ['ALL DIMENSIONS IN INCHES\n.875 DIA.'])
    make_pdf(wrong, ['ALL DIMENSIONS IN INCHES\n1.875 DIA.'])
    drawing_csv(
        csv_path,
        [
            dict(
                part_number='W-100',
                manufacturer_info='ABB - CL-100R',
                drawing_number='DWG-73-123-555',
            )
        ],
    )
    import_drawing_list(csv_path, store, file_digest(bom))
    project = find(catalogue)
    assert len(project['items']) == 1
    linked = [
        c['path']
        for c in project['items'][0]['candidates']
        if c.get('catalogue_link')
    ]
    assert linked == [str(drawing)]
    assert (
        project['items'][0]['catalogue_links'][0]['availability'] == 'available'
    )


def test_pending_links_do_not_transfer_to_a_different_model_or_unknown_project(
    catalogue,
):
    bom, library, _, _, store, csv_path = catalogue
    import_drawing_list(csv_path, store, file_digest(bom))
    project = find(catalogue)
    other = deepcopy(project['items'][0])
    other['bom']['manufacturer_info'] = 'ABB - CL-100G'
    other['candidates'] = []
    apply_drawing_links([other], file_digest(bom), read_links(store), [])
    assert other['candidates'] == [] and other['catalogue_links'] == []
    # An internal number without manufacturer/model remains project scoped.
    drawing_csv(
        csv_path, [dict(part_number='73-100-001', drawing_number='934021')]
    )
    import_drawing_list(csv_path, store, file_digest(bom))
    other['bom'].update(part_number='73-100-001', manufacturer_info='')
    apply_drawing_links(
        [other], 'another project', read_links(store), [library / '934021.pdf']
    )
    assert other['catalogue_links'] == []


def test_verified_catalogue_bypasses_filename_and_content_search_but_explicit_full_search_does_not(
    catalogue, monkeypatch
):
    bom, _, drawing, _, store, csv_path = catalogue
    import_drawing_list(csv_path, store, file_digest(bom))
    item = find(catalogue)['items'][0]
    confirm_bom_pdf(
        item,
        drawing,
        '1',
        'Checked model, revision and mounting page',
        revision='A',
        project_key=file_digest(bom),
        store=store,
        include_excluded=True,
    )
    search = Mock(return_value=[])
    monkeypatch.setattr(
        'comparison.bom_pdf_inventory.candidate_matches', search
    )
    with patch(
        'input.pdf_folder_index.index_pdfs',
        side_effect=AssertionError(
            'Verified parts must not walk server folders'
        ),
    ):
        fresh = find(catalogue)
    search.assert_not_called()
    assert fresh['drawing_catalogue']['folder_search_skipped']
    assert fresh['items'][0]['confirmed_pdf']['sha256'] == file_digest(drawing)
    assert (
        fresh['items'][0]['candidates'][0]['pdf_review']['drawing_number']
        == '934021'
    )
    find(catalogue, search_text=True)
    assert search.call_count == 1


@pytest.mark.parametrize('status', ['approved', 'rejected'])
def test_changed_catalogue_pdf_loses_old_review(catalogue, status):
    bom, _, drawing, _, store, csv_path = catalogue
    import_drawing_list(csv_path, store, file_digest(bom))
    old = find(catalogue)
    item = old['items'][0]
    if status == 'approved':
        confirm_bom_pdf(
            item,
            drawing,
            '1',
            'Checked identity',
            project_key=old['bom']['sha256'],
            store=store,
            include_excluded=True,
        )
    else:
        reject_bom_pdf(
            item,
            drawing,
            'Wrong variant',
            project_key=old['bom']['sha256'],
            store=store,
        )
    make_pdf(
        drawing, ['Changed revision\nALL DIMENSIONS IN INCHES\n1.875 DIA.']
    )
    fresh = find(catalogue, previous=old)
    item = fresh['items'][0]
    assert not item.get('confirmed_pdf')
    assert not any(
        c.get('pdf_review') or c.get('rejected') for c in item['candidates']
    )
    assert any('changed' in error for error in fresh['search_errors'])


def test_missing_engineering_pdf_explains_access_gap_without_losing_row(
    catalogue,
):
    bom, _, drawing, _, store, csv_path = catalogue
    import_drawing_list(csv_path, store, file_digest(bom))
    drawing.unlink()
    for copy in (store.parent / 'linked-pdfs').glob('*.pdf'):
        copy.unlink()
    project = find(catalogue)
    assert len(project['items']) == 1
    assert not project['items'][0]['candidates']
    assert project['drawing_catalogue']['unavailable_links'] == 1
    assert 'request the PDF or access' in discovery_reason(project['items'][0])
    report = evaluate_drawing_search(project, csv_path)
    assert report['tested_parts'] == 1 and report['unavailable_parts'] == 1
    assert report['top_two_rate'] is None


def test_linked_pdf_survives_losing_its_folder_and_says_so(catalogue):
    bom, _, drawing, _, store, csv_path = catalogue
    import_drawing_list(csv_path, store, file_digest(bom))
    copies = store.parent / 'linked-pdfs'
    # A link saved before copies existed gets one at the next search.
    for copy in copies.glob('*.pdf'):
        copy.unlink()
    find(catalogue)
    make_pdf(drawing, ['PART MOUNTING\nALL DIMENSIONS IN INCHES\n1.875 DIA.'])
    find(catalogue)
    digest = file_digest(drawing)
    drawing.unlink()
    project = find(catalogue)
    (candidate,) = project['items'][0]['candidates']
    assert Path(candidate['path']).parent == copies
    assert file_digest(candidate['path']) == digest  # the newest version
    assert str(drawing) in candidate['reason']
    assert project['drawing_catalogue']['unavailable_links'] == 0
    assert read_links(store)[0]['path'] == str(drawing)
    validate_inventory(json.loads(json.dumps(project)))


def test_weak_suggestion_does_not_hide_a_missing_linked_pdf():
    item = dict(
        candidates=[dict(path='weak.pdf', score=30)],
        catalogue_links=[dict(availability='not_accessible')],
    )
    assert 'unavailable' in discovery_reason(item)


def test_export_includes_blank_request_rows_and_reimport_does_not_approve(
    catalogue, tmp_path
):
    bom, _, drawing, _, store, csv_path = catalogue
    import_drawing_list(csv_path, store, file_digest(bom))
    project = find(catalogue)
    item = project['items'][0]
    confirm_bom_pdf(
        item,
        drawing,
        '1',
        'Exact mounting PDF',
        revision='A',
        project_key=project['bom']['sha256'],
        store=store,
        include_excluded=True,
    )
    missing = deepcopy(item)
    missing['id'] = 'missing'
    missing['bom'].update(
        part_number='W-200', manufacturer_info='ABB - CL-100G'
    )
    missing['candidates'] = []
    missing.pop('pdf_reviews')
    missing.pop('confirmed_pdf')
    project['items'].append(missing)
    exported = tmp_path / 'request.csv'
    assert export_drawing_list(exported, project, store) >= 2
    with exported.open(newline='', encoding='utf-8-sig') as stream:
        rows = list(csv.DictReader(stream))
    assert any(
        row['status'] == 'approved' and row['drawing_number'] == '934021'
        for row in rows
    )
    assert any(
        row['part_number'] == 'W-200' and not row['path'] for row in rows
    )
    new_store = tmp_path / 'another.sqlite'
    import_drawing_list(exported, new_store, project['bom']['sha256'])
    assert read_reviews(new_store) == {}
    assert all(
        link['status'] == 'needs_review' for link in read_links(new_store)
    )
    assert file_digest(drawing) == item['confirmed_pdf']['sha256']


@pytest.mark.parametrize(
    'bad',
    [
        dict(pages='0'),
        dict(pages='1-3'),
        dict(path='https://example.test/drawing.pdf'),
        dict(path='drawing.doc'),
        dict(part_number='', manufacturer_info='ABB'),
    ],
)
def test_bad_csv_is_rejected_atomically(catalogue, bad):
    bom, _, drawing, _, store, csv_path = catalogue
    import_drawing_list(csv_path, store, file_digest(bom))
    before = read_links(store)
    valid = dict(
        part_number='W-100',
        manufacturer_info='ABB - CL-100R',
        path=str(drawing),
    )
    drawing_csv(csv_path, [valid, dict(valid, **bad)])
    with pytest.raises(ValueError):
        import_drawing_list(csv_path, store, file_digest(bom))
    assert read_links(store) == before


def test_cancelled_import_does_not_write_store(catalogue):
    bom, _, _, _, store, csv_path = catalogue
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PdfExtractionCancelled):
        import_drawing_list(csv_path, store, file_digest(bom), cancel=cancel)
    assert not store.exists()


def test_export_failure_keeps_existing_csv_and_never_replaces_pdf(
    catalogue, tmp_path
):
    _, _, drawing, _, store, _ = catalogue
    project = find(catalogue)
    digest = file_digest(drawing)
    with pytest.raises(ValueError):
        export_drawing_list(drawing, project, store)
    assert file_digest(drawing) == digest
    csv_path = tmp_path / 'existing.csv'
    csv_path.write_text('original')
    with patch(
        'comparison.drawing_catalogue.os.replace',
        side_effect=OSError('disk unavailable'),
    ):
        with pytest.raises(OSError):
            export_drawing_list(csv_path, project, store)
    assert csv_path.read_text() == 'original'
    assert {p.name for p in tmp_path.iterdir()} == {
        'bom.pdf',
        'accessible',
        'engineer export',
        'settings',
        'drawing links.csv',
        'existing.csv',
        'appdata',  # isolated LOCALAPPDATA caches from conftest
    }


def test_corrupt_catalogue_falls_back_to_live_search(catalogue):
    bom, library, _, _, store, csv_path = catalogue
    import_drawing_list(csv_path, store, file_digest(bom))
    with sqlite3.connect(store) as connection:
        connection.execute("UPDATE drawing_links SET link='[]'")
    drawing = library / 'ABB CL-100R Mounting.pdf'
    make_pdf(drawing, ['ALL DIMENSIONS IN INCHES\n.875 DIA.'])
    project = find(catalogue)
    assert any(
        c['path'] == str(drawing) for c in project['items'][0]['candidates']
    )
    assert any(
        'catalogue unavailable' in error for error in project['search_errors']
    )


def test_search_evaluation_separates_missing_sources_from_retrieval_misses(
    catalogue, tmp_path
):
    bom, _, drawing, _, store, csv_path = catalogue
    project = find(catalogue)
    wrong = tmp_path / 'wrong.pdf'
    make_pdf(wrong, ['Different model mounting\n.875 DIA.'])
    item = project['items'][0]
    item['candidates'] = [dict(path=str(wrong), score=90, dimensional_pdf=True)]
    result = evaluate_drawing_search(project, csv_path)
    assert result['accessible_parts'] == 1 and result['top_two_hits'] == 0
    assert result['top_two_rate'] == 0
    import_drawing_list(csv_path, store, file_digest(bom))
    project = find(catalogue)
    before = deepcopy(project)
    result = evaluate_drawing_search(project, csv_path)
    assert result['top_two_hits'] == 1 and result['top_two_rate'] == 1
    assert (
        project == before
    )  # Ground truth never teaches/approves during testing.


def test_all_qualified_suggestions_keep_approved_choice_first():
    candidates = [
        dict(path=f'{i} mounting.pdf', score=100 - i, dimensional_pdf=True)
        for i in range(8)
    ]
    candidates[-1]['pdf_review'] = dict(status='approved')
    before = deepcopy(candidates)
    choices = visible_pdf_choices(
        candidates, part_drawings_only=True, bom={'part_number': '123'}, all_matches=True
    )
    assert len(choices) == 8 and choices[0][0] == 7
    assert (
        len(
            visible_pdf_choices(
                candidates, part_drawings_only=True, show_more=True
            )
        )
        == 8
    )
    assert candidates == before
    assert (
        visible_pdf_choices(
            candidates, part_drawings_only=True, pinned=[candidates[3]['path']]
        )[0][0]
        == 3
    )


def test_catalogue_document_type_orders_mounting_before_reference(catalogue):
    bom, _, drawing, _, store, csv_path = catalogue
    reference = drawing.with_name('11111.pdf')
    mounting = drawing.with_name('99999.pdf')
    make_pdf(reference, ['Model reference'])
    make_pdf(mounting, ['Mounting drawing'])
    rows = [
        dict(
            part_number='W-100',
            manufacturer_info='ABB - CL-100R',
            path=str(path),
            document_type=kind,
        )
        for path, kind in [(reference, 'reference'), (mounting, 'mounting')]
    ]
    drawing_csv(csv_path, rows)
    import_drawing_list(csv_path, store, file_digest(bom))
    item = find(catalogue)['items'][0]
    assert visible_pdf_choices(
        item['candidates'], part_drawings_only=True, bom=item['bom']
    )[0][1]['path'] == str(mounting)


def test_navigation_preserves_shortlist_until_an_explicit_other_pdf_is_requested(
    workflow,
):
    root, frame = workflow
    tab = frame.pdfs
    frame._selection = {'item': 0}
    frame.tabs.select(tab)
    frame.focus_selection()
    root.update()
    assert not tab.show_more_pdfs.get()
    item = tab.project['items'][0]
    extra = deepcopy(item['candidates'][0])
    extra.update(
        path='C:/another manual.pdf',
        score=0,
        content_path='C:/another manual.pdf',
        content_sha256='b' * 64,
    )
    item['candidates'].append(extra)
    frame._selection = {'item': 0, 'pdf': extra['path']}
    frame.focus_selection()
    root.update()
    assert tab.show_more_pdfs.get()
    assert any(
        pi is not None
        and tab.project['items'][i]['candidates'][pi]['path'] == extra['path']
        for i, pi in tab.locations.values()
    )


def test_catalogue_menu_import_and_export_use_worker_and_keep_verification_independent(
    workflow, tmp_path
):
    root, frame = workflow
    tab = frame.pdfs
    tab.review_store = tmp_path / 'reviews.sqlite'
    source = tab.project['items'][0]['candidates'][0]['path']
    row = dict(
        part_number=tab.project['items'][0]['bom']['part_number'],
        manufacturer_info=tab.project['items'][0]['bom']['manufacturer_info'],
        path=source,
    )
    csv_path = drawing_csv(tmp_path / 'links.csv', [row])
    with patch(
        'bom_pdf_ui.filedialog.askopenfilename', return_value=str(csv_path)
    ), patch.object(tab, '_find') as find_again:
        tab._catalogue_action('import')
        assert tab.running
        wait_ui(root, lambda: not tab.running)
        root.update()
        find_again.assert_called_once()
    assert len(read_links(tab.review_store)) == 1
    exported = tmp_path / 'exported.csv'
    with patch(
        'bom_pdf_ui.filedialog.asksaveasfilename', return_value=str(exported)
    ):
        tab._catalogue_action('export')
        wait_ui(root, lambda: not tab.running)
    assert (
        exported.is_file() and 'fill in missing PDF paths' in tab.status.get()
    )
    with patch(
        'bom_pdf_ui.filedialog.askopenfilename', return_value=str(csv_path)
    ):
        tab._catalogue_action('test')
        wait_ui(root, lambda: not tab.running)
    assert 'Correct drawing in first two' in tab.status.get()
    assert 'Ranking points are not accuracy percentages' in tab.status.get()
    assert not tab.show_more_pdfs.get()
    assert 'reason' in tab.tree['displaycolumns']


def test_import_menu_refresh_reads_the_same_catalogue_store(workflow, tmp_path):
    root, frame = workflow
    tab = frame.pdfs
    tab.review_store = tmp_path / 'isolated-catalogue.sqlite'
    source = tmp_path / 'engineering export.pdf'
    make_pdf(source, ['ALL DIMENSIONS IN INCHES\n.875 DIA.'])
    row = tab.project['items'][0]['bom']
    csv_path = drawing_csv(
        tmp_path / 'engineering.csv',
        [
            dict(
                part_number=row['part_number'],
                manufacturer_info=row['manufacturer_info'],
                path=str(source),
            )
        ],
    )
    with patch(
        'bom_pdf_ui.filedialog.askopenfilename', return_value=str(csv_path)
    ), patch(
        'bom_pdf_ui.default_index_directory',
        return_value=tmp_path / 'folder-index',
    ):
        tab._catalogue_action('import')
        wait_ui(
            root,
            lambda: not tab.running
            and bool(
                tab.project.get('drawing_catalogue', {}).get('linked_parts')
            ),
        )
    assert any(
        c['path'] == str(source) and c.get('catalogue_link')
        for c in tab.project['items'][0]['candidates']
    )
    assert not any(
        c.get('pdf_review') for c in tab.project['items'][0]['candidates']
    )


@pytest.mark.parametrize('status', ['approved', 'rejected'])
def test_loading_inventory_revalidates_approval_and_rejection_before_refreshed_display(
    workflow, tmp_path, status
):
    root, frame = workflow
    tab = frame.pdfs
    project = deepcopy(tab.project)
    item = project['items'][0]
    source = item['candidates'][0]['path']
    if status == 'approved':
        confirm_bom_pdf(
            item,
            source,
            '1',
            'Exact model',
            project_key=project['bom']['sha256'],
            include_excluded=True,
        )
    else:
        reject_bom_pdf(
            item, source, 'Wrong variant', project_key=project['bom']['sha256']
        )
    item['measurement_comparison'] = {'status': 'PASS'}
    item['candidate_comparisons'] = [{'status': 'PASS'}]
    saved = tmp_path / 'saved.json'
    saved.write_text(json.dumps(project), encoding='utf-8')
    make_pdf(
        source, ['Different revision\nALL DIMENSIONS IN INCHES\n1.875 DIA.']
    )
    with patch(
        'bom_pdf_ui.filedialog.askopenfilename', return_value=str(saved)
    ):
        tab._load()
    wait_ui(root, lambda: not tab.running)
    item = tab.project['items'][0]
    assert not item.get('confirmed_pdf')
    assert not any(
        c.get('pdf_review') or c.get('rejected') for c in item['candidates']
    )
    assert all(
        'Approved:' not in pdf_choice_label(c) for c in item['candidates']
    )


def test_linked_catalogue_is_suggested_for_siblings_printed_inside(tmp_path):
    from comparison.all_parts import database_pdf, reference_candidates
    from comparison.pdf_match_memory import review_identity

    shared = tmp_path / 'qa' / 'catalogue.pdf'
    shared.parent.mkdir()
    make_pdf(shared, ['ABB pilot lights\nCL-100G green', 'CL-100L blue',
                      'Lamps\nBA9S130 LED bulb'])
    item = lambda part, model: dict(
        bom=dict(part_number=part, manufacturer_info=model,
                 description='PILOT LIGHT'), candidates=[])
    green, blue, bulb, other = (item('W-654-942', 'ABB - CL-100G'),
                                item('W-654-947', 'ABB - CL-100L'),
                                item('W-654-944', 'ABB - BA9S130'),
                                item('W-1', 'ABB - CL-200X'))
    link = dict(identity=review_identity(green['bom'], 'project'),
                drawing_number='', path=str(shared), pages=[1])
    rows = [green, blue, bulb, other]
    apply_drawing_links(deepcopy(rows), 'project', [link], [])
    assert not blue['candidates']  # off by default: BOM search runs later
    apply_drawing_links(rows, 'project', [link], [], siblings=True)
    assert [c['pages_hint'] for c in blue['candidates']] == [[2]]
    assert [c['pages_hint'] for c in bulb['candidates']] == [[3]]
    assert other['candidates'] == []
    found = blue['candidates'][0]
    assert not found.get('manual') and 'catalogue_link' not in found
    assert reference_candidates(blue) == [found]
    assert database_pdf(found, [tmp_path / 'library'])  # outside search roots


def test_one_damaged_link_row_does_not_hide_the_others(catalogue):
    bom, _, _, _, store, csv_path = catalogue
    import_drawing_list(csv_path, store, file_digest(bom))
    before = read_links(store)
    assert before
    with sqlite3.connect(store) as connection:
        connection.execute(
            "INSERT INTO drawing_links VALUES ('x', 'y', '{not json')"
        )
    assert read_links(store) == before


def test_unusable_weak_match_does_not_block_a_linked_catalogue(tmp_path):
    # Pompano: "ABB PILOT LIGHT CL2 SERIES.pdf" kept the CL-100 catalogue away.
    from comparison.pdf_match_memory import review_identity

    shared = tmp_path / 'catalogue.pdf'
    make_pdf(shared, ['ABB pilot lights\nCL-100G green\nCL-100R red', 'CL-100L blue'])
    row = lambda part, model, *paths, **extra: dict(
        bom=dict(part_number=part, manufacturer_info=model,
                 description='PILOT LIGHT'),
        candidates=[dict(path=str(p), score=20, reason='Keyword', **extra)
                    for p in paths])
    green = row('W-654-942', 'ABB - CL-100G')
    blue = row('W-654-947', 'ABB - CL-100L', tmp_path / 'CL2 SERIES.pdf')
    red = row('W-654-943', 'ABB - CL-100R', shared, rejected=True)
    link = dict(identity=review_identity(green['bom'], 'project'),
                drawing_number='', path=str(shared), pages=[1])
    apply_drawing_links([green, blue, red], 'project', [link], [], siblings=True)
    assert [c['path'] for c in green['candidates']] == [str(shared)]
    assert blue['candidates'][-1]['path'] == str(shared)
    assert blue['candidates'][-1]['pages_hint'] == [2]
    assert len(red['candidates']) == 1  # the user's rejection stands
