"""Shared fixtures: every test gets its own empty database, a frozen clock and no network, Claude or notifications."""

import os
import tempfile
from datetime import datetime
from pathlib import Path

# Must happen before gapa is imported anywhere: never point at the real data/ folder, and stay offline.
os.environ["GAPA_DATA_DIR"] = tempfile.mkdtemp(prefix="gapa-tests-")
os.environ["GAPA_OFFLINE"] = "1"

import pytest  # noqa: E402

from gapa import clock, db, notify, paths, settings  # noqa: E402

# Wednesday 16 December 2026, 19:00 Athens: mid-week and mid-month, so periods have days before and after.
FROZEN = datetime(2026, 12, 16, 19, 0, tzinfo=clock.TZ)


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Point GAPA at a fresh temporary data folder, freeze time and cut every outside connection.

    :param tmp_path: pytest's per-test temporary directory
    :param monkeypatch: pytest's monkeypatch fixture
    :return: Generator
    """
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(paths, "DIARY_DIR", tmp_path / "diary")
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "gapa.db")
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    set_now(monkeypatch, FROZEN)

    def no_network(*_args, **_kwargs):
        raise AssertionError("tests must not use the network")

    monkeypatch.setattr("urllib.request.urlopen", no_network)
    monkeypatch.setattr(notify, "notify", lambda *a, **k: None)
    monkeypatch.setattr("gapa.tasks.notify", lambda *a, **k: None)
    yield


def set_now(monkeypatch: pytest.MonkeyPatch, when: datetime) -> None:
    """
    Make GAPA believe it is `when` (Athens time).

    :param monkeypatch: pytest's monkeypatch fixture
    :param when: Timezone-aware datetime
    :return: None
    """
    monkeypatch.setattr(clock, "now", lambda: when)


@pytest.fixture
def client():
    """
    HTTP client for the FastAPI app (runs the startup code, so the schema exists).

    :return: TestClient
    """
    from fastapi.testclient import TestClient

    from gapa.app import app

    with TestClient(app) as c:
        yield c
