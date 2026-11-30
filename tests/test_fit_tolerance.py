"""Panel features fit a part within its printed tolerance or +/-0.01 in."""

from comparison.detail_part import compare_detail_to_part, part_fits_panel


def panel_item(category, value, calculated=None, *, quantity=1, feature=None, handle='P1'):
    text = ('∅' if category == 'diameter' else '') + f'{value:.2f}' + ('\nCUTOUT' if feature == 'cutout' else '')
    return dict(category=category, value=value, calculated_value=calculated if calculated is not None else value,
                unit='inch', quantity=quantity, feature=feature, display_value=text, verified=True,
                source=dict(handle=handle))


def part_item(category, value, unit='mm', *, feature=None, tolerance=None, text=None, quantity=1, ident='m1'):
    return dict(id=ident, category=category, value=value, unit=unit, quantity=quantity, feature=feature,
                tolerance=tolerance, display_value=text or str(value), verified=True,
                source=dict(sha256='part'))


def compare(panel_items, part_items, **options):
    panel = dict(details={'DETAIL X': dict(measurements=panel_items)})
    part = dict(purpose='part_measurements', part_number='P-1', measurements=part_items)
    return compare_detail_to_part(panel, part, 'DETAIL X', comparison_mode='displayed_values', **options)


def test_cad_geometry_matches_metric_cutout_within_default_band():
    # Printed 5.15 x 3.42 in; the CAD geometry is exactly 130.8 x 86.8 mm.
    result = compare(
        [panel_item('linear', 5.15, 5.149606, feature='cutout', handle='A'),
         panel_item('linear', 3.42, 3.417323, feature='cutout', handle='B')],
        [part_item('linear', 130.8, feature='cutout', ident='w'), part_item('linear', 86.8, feature='cutout', ident='h')],
    )
    assert result['status'] == 'PASS'


def test_printed_callout_is_the_hole_size_not_the_drafted_circle():
    # Pilot light: ABB needs 22.3 +0.4/-0 mm; the panel prints ∅0.88 (22.35 mm)
    # but the CAD circle is drawn at 0.875 (22.225 mm). The label wins.
    light = part_item('diameter', 22.3, tolerance=dict(plus=0.4, minus=0, unit='mm'))
    assert part_fits_panel(light, panel_item('diameter', 0.88, 0.875))
    assert compare([panel_item('diameter', 0.88, 0.875)], [light])['status'] == 'PASS'
    undersized = panel_item('diameter', 0.87, 0.87)  # printed 22.098 mm
    assert not part_fits_panel(light, undersized)
    assert compare([undersized], [light])['status'] in {'MISSING', 'FAIL'}


def test_min_callout_requires_at_least_the_nominal():
    hole = panel_item('diameter', 0.88, 0.875)  # printed 22.352 mm
    assert not part_fits_panel(part_item('diameter', 22.4, text='∅22.4 MIN'), hole)
    assert part_fits_panel(part_item('diameter', 22.3, text='∅22.3 MIN'), hole)


def test_values_outside_default_band_do_not_match_after_rounding():
    hole = panel_item('diameter', 0.50, 0.50)
    assert part_fits_panel(part_item('diameter', 0.51, 'inch'), hole)
    assert not part_fits_panel(part_item('diameter', 0.52, 'inch'), hole)


def test_linear_or_body_dimensions_never_satisfy_a_hole():
    hole = panel_item('diameter', 0.88, 0.875)
    assert not part_fits_panel(part_item('linear', 0.88, 'inch'), hole)
    result = compare([hole], [part_item('diameter', 0.88, 'inch', feature='BEZEL')])
    assert result['status'] == 'MISSING'


def test_side_holes_by_a_cutout_block_a_clean_pass():
    panel = [panel_item('linear', 1.46, feature='cutout', handle='A'),
             panel_item('linear', 1.01, feature='cutout', handle='B'),
             panel_item('diameter', 0.14, 0.138, quantity=2, handle='C')]
    cutout = [part_item('linear', 1.46, 'inch', feature='cutout', ident='w'),
              part_item('linear', 1.01, 'inch', feature='cutout', ident='h')]
    blocked = compare(panel, cutout)
    assert not blocked['requirements_satisfied']
    assert 'panel holes beside the cutout are not checked against this part' in blocked['review_reasons']
    wrong_holes = compare(panel, cutout + [part_item('diameter', 0.25, 'inch', quantity=2, ident='d')])
    assert not wrong_holes['requirements_satisfied']
    right_holes = compare(panel, cutout + [part_item('diameter', 0.14, 'inch', quantity=2, ident='d')])
    assert right_holes['requirements_satisfied'] and right_holes['status'] == 'PASS'


def test_split_stacked_minus_zero_tolerance_is_a_minimum():
    from comparison.detail_part import mark_stacked_minus_zero
    hole = panel_item('diameter', 0.87, 0.87)  # printed 22.098 mm: under 22.3 -0
    readings = [
        dict(part_item('diameter', 22.3, text='∅ 22.3'), source=dict(page=54, bbox=[361, 392.7, 380, 399.7])),
        dict(part_item('linear', 0, text='0', ident='z'), display_value='0', source=dict(page=54, bbox=[387.4, 396.0, 389.9, 400.8])),
    ]
    marked = mark_stacked_minus_zero(readings[:1], readings)
    assert mark_stacked_minus_zero(readings[:1], [dict(readings[1], source=dict(page=54, bbox=[500, 396, 503, 400]))]) == readings[:1]
    assert not part_fits_panel(marked[0], hole)
    assert part_fits_panel(marked[0], panel_item('diameter', 0.88, 0.8800))  # 22.352 mm
    assert part_fits_panel(readings[0], hole)  # unmarked: default band


def test_max_callout_allows_up_to_the_nominal():
    hole = panel_item('diameter', 0.88, 0.875)  # printed 22.352 mm
    assert part_fits_panel(part_item('diameter', 22.4, text='∅22.4 MAX'), hole)
    assert not part_fits_panel(part_item('diameter', 22.3, text='∅22.3 MAX'), hole)


def test_iso_hole_fit_and_square_cutout_match_the_panel():
    from parsing.pdf_dimensions import parse_annotation

    fit = parse_annotation('∅22.3 H11')  # +0.13/-0 mm
    assert part_fits_panel(dict(fit, verified=True), panel_item('diameter', 0.88, 0.875))
    square = dict(parse_annotation('3.62" SQ'), id='sq', verified=True, source=dict(sha256='part'))
    panel = [panel_item('linear', 3.62, feature='cutout', handle='A'),
             panel_item('linear', 3.62, feature='cutout', handle='B')]
    assert compare(panel, [square])['status'] == 'PASS'


def test_one_uncounted_pdf_hole_is_review_not_fail():
    panel = [panel_item('diameter', 0.17, quantity=4)]
    hole = part_item('diameter', 0.17, 'inch')
    pdf = dict(purpose='part_measurements', part_number='P-1', measurements=[hole],
               source=dict(format='PDF'), coverage_confirmed=True)
    from comparison.detail_part import compare_detail_to_part
    result = compare_detail_to_part(
        dict(details={'DETAIL X': dict(measurements=panel)}), pdf, 'DETAIL X'
    )
    assert result['status'] == 'REVIEW'
    assert any('without a count' in r for r in result['review_reasons'])
    counted = dict(hole, quantity=2, explicit_quantity=True)
    result = compare_detail_to_part(
        dict(details={'DETAIL X': dict(measurements=panel)}), dict(pdf, measurements=[counted]), 'DETAIL X'
    )
    assert not any('without a count' in r for r in result['review_reasons'])
