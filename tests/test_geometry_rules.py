import tkinter as tk
from copy import deepcopy

import pytest

from comparison.geometry_rules import DEFAULT_RULE, check_geometry, validate_rule
from comparison.nameplate_checks import check_nameplate


def candidate(scale=1, unit='inch'):
    holes = [{'x': x * scale, 'y': .5 * scale, 'radius': .11 * scale} for x in (.235, 1.765)]
    return {'check': check_nameplate([0, 0, 2 * scale, scale], holes, unit)}


@pytest.mark.parametrize('unit,scale', [('inch', 1), ('mm', 25.4)])
def test_portable_mounting_rule_reports_values_without_mutating_geometry(unit, scale):
    plate = candidate(scale, unit)
    before = deepcopy(plate)
    rule = dict(DEFAULT_RULE, spacing_inch=1.53)
    result = check_geometry(plate, rule)
    assert result['status'] == 'PASS'
    assert result['checks'][-1]['actual'] == pytest.approx(1.53)
    assert result['rule'] == rule and plate == before
    assert check_geometry(plate, dict(rule, spacing_inch=1.5))['status'] == 'FAIL'
    assert check_geometry(plate, dict(rule, spacing_inch=1.5, tolerance_inch=.031))['status'] == 'PASS'


def test_clearance_count_and_unknown_geometry_never_pass():
    assert check_geometry(candidate(), dict(DEFAULT_RULE, minimum_clearance_inch=.2))['status'] == 'FAIL'
    assert check_geometry(candidate(), dict(DEFAULT_RULE, hole_count=3))['status'] == 'FAIL'
    assert check_geometry(candidate(unit='unitless'), DEFAULT_RULE)['status'] == 'REVIEW'
    plate = candidate()
    plate['check']['status'] = 'REVIEW'
    assert check_geometry(plate, DEFAULT_RULE)['checks'] == []


@pytest.mark.parametrize('changes', [
    {'diameter_inch': 0}, {'tolerance_inch': -1}, {'spacing_inch': float('nan')},
    {'minimum_clearance_inch': float('inf')}, {'hole_count': True},
    {'hole_count': 1, 'spacing_inch': 1}, {'name': ''}, {'diameter_inch': '0.22'},
])
def test_bad_saved_rules_rejected(changes):
    with pytest.raises(ValueError):
        validate_rule(dict(DEFAULT_RULE, **changes))


def test_rule_window_save_load_apply_and_report(tmp_path, monkeypatch):
    import json
    import ezdxf
    from geometry_rules_ui import GeometryRulesWindow
    from nameplate_checks_ui import NameplateChecksFrame

    path = tmp_path / 'panel.dxf'
    doc = ezdxf.new()
    doc.units = 1
    model = doc.modelspace()
    model.add_lwpolyline([(0, 0), (2, 0), (2, 1), (0, 1)], close=True)
    for x in (.235, 1.765):
        model.add_circle((x, .5), .11)
    doc.saveas(path)
    root = tk.Tk()
    root.withdraw()
    try:
        frame = NameplateChecksFrame(root, panel_path=lambda: path)
        frame.load_path(path)
        frame.table.selection_set('0')
        window = GeometryRulesWindow(frame)
        window.apply()
        result = frame.report()['candidates'][0]['geometry_rule']
        assert result['status'] == 'PASS'
        destination = tmp_path / 'rule.json'
        monkeypatch.setattr('geometry_rules_ui.filedialog.asksaveasfilename', lambda **_: str(destination))
        window.save()
        assert json.loads(destination.read_text()) == DEFAULT_RULE
        window.fields['diameter_inch'].set('1')
        monkeypatch.setattr('geometry_rules_ui.filedialog.askopenfilename', lambda **_: str(destination))
        window.load()
        assert window.rule() == DEFAULT_RULE
        window.apply()
        assert frame.report()['candidates'][0]['geometry_rule']['rule'] == DEFAULT_RULE
        frame.table.event_generate('<<TreeviewSelect>>')
        root.update()
        frame.show_geometry()
        assert frame.preview.find_all()
    finally:
        root.destroy()
