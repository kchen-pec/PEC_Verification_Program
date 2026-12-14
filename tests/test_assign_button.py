"""The status line and README send users to Assign Detail Components; the button must exist."""

import tkinter as tk  # noqa: F401  (conftest keys the shared Tk interpreter on this name)

from desktop_app import PanelPartApp


def test_assign_detail_components_button_exists_and_starts_disabled():
    app = PanelPartApp()
    app.withdraw()
    try:
        assert app.assign_button.cget('text') == 'Assign Detail Components'
        assert app.assign_button.cget('command')
        assert app.assign_button.instate(['disabled'])
        assert app.pages_button.cget('command')
        assert app.mounting_button.cget('command')
    finally:
        app.destroy()
