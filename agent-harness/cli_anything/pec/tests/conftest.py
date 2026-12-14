import pytest


@pytest.fixture(autouse=True)
def isolate_application_cache(tmp_path, monkeypatch):
    """Subprocesses inherit this, so tests never touch the real caches."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
