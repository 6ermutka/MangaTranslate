import pytest

from app import prefs, usage


@pytest.fixture(autouse=True)
def isolated_prefs(tmp_path, monkeypatch):
    """Never read or write the real data/settings.json or usage log from tests."""
    monkeypatch.setattr(prefs, "_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(usage, "_path", lambda: tmp_path / "usage.jsonl")
    prefs.reset_cache()
    yield
    prefs.reset_cache()
