"""Running on the Linux server: secrets from env/files, ntfy notifications, fixed weekly times, usage pushed from the Mac."""

import json
from datetime import datetime

import pytest
from conftest import set_now

from gapa import ccusage, clock, db, keystore, notify, runtime, tasks

TOKEN = "t" * 64


@pytest.fixture
def server(monkeypatch):
    """
    Behave like the Linux server.

    :param monkeypatch: pytest's monkeypatch fixture
    :return: None
    """
    monkeypatch.setattr(runtime, "ON_MAC", False)
    monkeypatch.setattr(keystore, "ON_MAC", False)
    monkeypatch.setattr(notify, "ON_MAC", False)
    monkeypatch.delenv("GAPA_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GAPA_USAGE_PUSH_TOKEN", raising=False)


# ---------------- secrets ----------------


def test_secret_from_env_then_file(server, tmp_path, monkeypatch):
    monkeypatch.setenv("GAPA_SECRETS_DIR", str(tmp_path / "secrets"))
    assert keystore.get_api_key() is None
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "anthropic_api_key").write_text("sk-ant-from-file\n")
    assert keystore.get_api_key() == "sk-ant-from-file"
    monkeypatch.setenv("GAPA_ANTHROPIC_API_KEY", "sk-ant-from-env")
    assert keystore.get_api_key() == "sk-ant-from-env"


def test_server_defaults_to_etc_gapa_and_never_writes(server, monkeypatch):
    monkeypatch.delenv("GAPA_SECRETS_DIR", raising=False)
    assert str(keystore.secrets_dir()) == "/etc/gapa"
    with pytest.raises(RuntimeError):
        keystore.set_api_key("sk-ant-x")


# ---------------- ntfy ----------------


def test_ntfy_request_is_json_with_emoji_and_link():
    req = notify.ntfy_request(
        "https://ntfy.sh/gapa-secret-topic", "🧠 Digest", "5 stories", "http://gapa:8765/digest", False, "tk"
    )
    assert req.full_url == "https://ntfy.sh/"
    body = json.loads(req.data)
    assert body == {
        "topic": "gapa-secret-topic",
        "title": "🧠 Digest",
        "message": "5 stories",
        "priority": 2,
        "click": "http://gapa:8765/digest",
    }
    assert req.get_header("Authorization") == "Bearer tk"


def test_ntfy_needs_https():
    with pytest.raises(ValueError):
        notify.ntfy_request("http://ntfy.sh/topic", "t", "m", None, True, None)


def test_server_notify_sends_to_ntfy_or_logs(server, monkeypatch, capsys):
    monkeypatch.delenv("GAPA_OFFLINE")
    monkeypatch.setenv("GAPA_SECRETS_DIR", "/nonexistent")
    notify._ntfy("Title", "no ntfy set up", None, True)
    assert "no ntfy set up" in capsys.readouterr().out

    sent = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda req, timeout: sent.append(req) or Resp())
    monkeypatch.setenv("GAPA_NTFY_URL", "https://ntfy.sh/topic")
    notify._ntfy("Title", "hello", None, True)
    assert json.loads(sent[0].data)["message"] == "hello"


# ---------------- fixed weekly times ----------------


def test_weekend_jobs_start_saturday_at_ten(server, monkeypatch):
    set_now(monkeypatch, datetime(2026, 12, 19, 9, 59, tzinfo=clock.TZ))  # Saturday
    assert not tasks.weekend_job_due(opened=True)
    set_now(monkeypatch, datetime(2026, 12, 19, 10, 0, tzinfo=clock.TZ))
    assert tasks.weekend_job_due(opened=False)
    set_now(monkeypatch, datetime(2026, 12, 20, 8, 0, tzinfo=clock.TZ))  # Sunday: catch-up
    assert tasks.weekend_job_due(opened=False)
    set_now(monkeypatch, datetime(2026, 12, 18, 23, 0, tzinfo=clock.TZ))  # Friday
    assert not tasks.weekend_job_due(opened=True)


def test_checkin_prompt_once_a_day_from_ten(server, monkeypatch):
    sent = []
    monkeypatch.setattr(tasks, "notify", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(runtime.subprocess, "run", lambda *a, **k: pytest.fail("no browser on the server"))
    db.connect().close()
    set_now(monkeypatch, datetime(2026, 12, 19, 9, 0, tzinfo=clock.TZ))
    tasks.prompt_weekly_checkin(opened=True)
    assert sent == []
    for minute in (0, 1, 2):
        set_now(monkeypatch, datetime(2026, 12, 19, 10, minute, tzinfo=clock.TZ))
        tasks.prompt_weekly_checkin(opened=False)
    assert len(sent) == 1
    set_now(monkeypatch, datetime(2026, 12, 20, 10, 0, tzinfo=clock.TZ))  # Sunday, still not done: once more
    tasks.prompt_weekly_checkin(opened=False)
    assert len(sent) == 2


# ---------------- Claude Code usage pushed from the Mac ----------------


def _log(folder):
    """
    Write one fake Claude Code session log.

    :param folder: Fake ~/.claude/projects
    :return: None
    """
    proj = folder / "-Users-me-Repos-gapa"
    proj.mkdir(parents=True)
    line = {
        "sessionId": "s1",
        "cwd": "/Users/me/Repos/gapa",
        "timestamp": "2026-12-16T10:00:00Z",
        "message": {
            "id": "m1",
            "model": "claude-opus-5-5",
            "usage": {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 0},
        },
    }
    (proj / "s1.jsonl").write_text(json.dumps(line) + "\n")


def test_push_endpoint_needs_the_token(server, client, monkeypatch):
    body = {"sessions": {}, "messages": []}
    monkeypatch.setenv("GAPA_SECRETS_DIR", "/nonexistent")
    assert client.post("/api/cc-usage", json=body).status_code == 404  # not set up
    monkeypatch.setenv("GAPA_USAGE_PUSH_TOKEN", TOKEN)
    assert client.post("/api/cc-usage", json=body).status_code == 401
    assert client.post("/api/cc-usage", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/cc-usage", json=body, headers={"Authorization": f"Bearer {TOKEN}"}).json() == {"stored": 0}


def test_mac_push_reaches_server_once(server, client, tmp_path, monkeypatch):
    monkeypatch.setenv("GAPA_USAGE_PUSH_TOKEN", TOKEN)
    monkeypatch.setattr(ccusage, "PROJECTS_DIR", tmp_path / "projects")
    _log(tmp_path / "projects")
    calls = []

    class Resp:
        def __init__(self, r):
            self.r = r

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self.r.content

    def urlopen(req, timeout):  # deliver the Mac's request to the server app
        calls.append(req.full_url)
        r = client.post("/api/cc-usage", content=req.data, headers=dict(req.header_items()))
        r.raise_for_status()
        return Resp(r)

    monkeypatch.setattr(ccusage.urllib.request, "urlopen", urlopen)
    assert ccusage.push_logs("http://gapa:8765/", TOKEN) == 1
    assert calls == ["http://gapa:8765/api/cc-usage"]
    with db.connect() as conn:
        ts, cost = conn.execute("SELECT ts, cost_usd FROM cc_messages WHERE msg_id = 'm1'").fetchone()
        project = conn.execute("SELECT project FROM cc_sessions WHERE session_id = 's1'").fetchone()[0]
    assert ts == "2026-12-16T12:00:00+02:00" and cost > 0 and project == "gapa"
    assert ccusage.push_logs("http://gapa:8765", TOKEN) == 0  # unchanged log: nothing re-sent
