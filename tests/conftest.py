"""Dispose test Tcl interpreters on the UI thread before starting more workers."""

import gc
import sys
import tkinter as tk

import pytest


@pytest.fixture(autouse=True)
def isolate_application_cache(tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'appdata'))


def pytest_configure(config):
    config.addinivalue_line(
        'markers', 'real_ocr: test may load the real PaddleOCR model'
    )


@pytest.fixture(autouse=True)
def block_real_ocr(request, monkeypatch):
    """A worker loading the real model outlives its test and makes later
    tests flaky; tests that need OCR patch create_ocr or opt in."""
    if request.node.get_closest_marker('real_ocr'):
        return

    def unavailable():
        raise RuntimeError('real OCR is disabled in tests')

    import ocr.engine

    monkeypatch.setattr(ocr.engine, 'create_ocr', unavailable)
    if 'pipeline.processor' in sys.modules:
        monkeypatch.setattr(
            sys.modules['pipeline.processor'], 'create_ocr', unavailable
        )


@pytest.fixture(scope="session")
def tk_test_interpreter():
    """Keep one Tcl interpreter, as the desktop app does in normal operation."""
    root = tk.Tk()
    root.withdraw()
    yield root
    gc.collect()
    root.destroy()
    gc.collect()


@pytest.fixture(autouse=True)
def collect_tk_test_windows(request, monkeypatch):
    """Tk variables must not be finalized by a later drawing worker's collection.

    Tests create and destroy independent Tk roots. Their callback cycles can
    otherwise survive a test, then be collected inside another test's worker.
    Collect after test locals are released, while running on the main thread.
    This does not change production scheduling, suppress errors, or skip tests.
    """
    uses_tk = "tk" in vars(request.module)
    app_class, app_bases = None, None
    if uses_tk:
        gc.collect()
        root = request.getfixturevalue("tk_test_interpreter")
        # Isolate each test in its own window while retaining the interpreter.
        # Reinitializing Tcl repeatedly alongside workers is unlike the app's
        # single-root lifecycle and can fail while sourcing Tcl's init library.
        monkeypatch.setattr(tk, "Tk", lambda *args, **kwargs: tk.Toplevel(root))
        monkeypatch.setattr(tk, '_default_root', root)
        from desktop_app import PanelPartApp
        # Root-app tests also share Tcl; separate native roots race worker cleanup.
        app_class, app_bases = PanelPartApp, PanelPartApp.__bases__
        app_class.__bases__ = (tk.Toplevel,)
    try:
        yield
    finally:
        if uses_tk:
            gc.collect()
        if app_class is not None:
            app_class.__bases__ = app_bases
