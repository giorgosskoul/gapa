"""Import token usage from Claude Code session logs (~/.claude/projects/**/*.jsonl)."""

import json
import os
import urllib.request
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from gapa import clock, db
from gapa.pricing import cost_usd

PROJECTS_DIR = Path.home() / ".claude" / "projects"


class SessionIn(BaseModel):
    project: str = Field(max_length=300)
    title: str | None = Field(default=None, max_length=1000)


class PushIn(BaseModel):
    """What the Mac sends to the server: see push_logs."""

    sessions: dict[str, SessionIn] = Field(max_length=5000)
    messages: list[tuple[str, str, str, str, int, int, int, int, int, int]] = Field(max_length=10000)


def _project_name(path: Path) -> str:
    """
    Readable project name from a log folder like '-Users-me-Desktop-Repos-M3'.

    :param path: Path of the .jsonl file
    :return: Project name, e.g. 'M3'
    """
    folder = path.relative_to(PROJECTS_DIR).parts[0]
    return folder.rsplit("-", 1)[-1] or folder


def _parse_file(path: Path) -> tuple[dict, dict]:
    """
    Read one session log; keep the final usage of each assistant message.

    :param path: Path of the .jsonl file
    :return: (messages by id, session info by session id)
    """
    msgs, sessions = {}, {}
    project = _project_name(path)
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            sid = d.get("sessionId")
            if sid:
                sessions.setdefault(sid, {"project": project, "title": None})
                if d.get("cwd"):
                    sessions[sid]["project"] = Path(d["cwd"]).name
            if d.get("type") == "ai-title" and sid:
                sessions[sid]["title"] = d.get("aiTitle")
            m = d.get("message")
            if not (isinstance(m, dict) and m.get("usage") and m.get("id") and m.get("model")):
                continue
            if m["model"].startswith("<"):  # synthetic messages, e.g. '<synthetic>'
                continue
            msgs[m["id"]] = (sid, d.get("timestamp"), m["model"], m["usage"])  # last line wins
    return msgs, sessions


def _rows(msgs: dict) -> list[list]:
    """
    Turn parsed messages into plain rows (raw token counts; the cost is worked out when they are stored).

    :param msgs: Messages by id, from _parse_file
    :return: Rows [msg_id, session_id, local ISO time, model, input, output, cache read, cache write 5m, cache write 1h, searches]
    """
    rows = []
    for msg_id, (sid, ts, model, u) in msgs.items():
        cw = u.get("cache_creation") or {}
        w1h = cw.get("ephemeral_1h_input_tokens", 0) or 0
        w5 = cw.get("ephemeral_5m_input_tokens", 0) if cw else (u.get("cache_creation_input_tokens") or 0)
        searches = (u.get("server_tool_use") or {}).get("web_search_requests", 0) or 0
        local = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(clock.TZ)
        rows.append(
            [
                msg_id,
                sid,
                local.isoformat(timespec="seconds"),
                model,
                u.get("input_tokens", 0) or 0,
                u.get("output_tokens", 0) or 0,
                u.get("cache_read_input_tokens", 0) or 0,
                w5 or 0,
                w1h,
                searches,
            ]
        )
    return rows


def store(sessions: dict, rows: list[list]) -> int:
    """
    Save sessions and messages (upsert), computing each message's cost.

    :param sessions: {session_id: {"project": str, "title": str | None}}
    :param rows: Message rows as made by _rows
    :return: Number of messages saved
    """
    with db.connect() as conn:
        for sid, info in sessions.items():
            conn.execute(
                "INSERT INTO cc_sessions (session_id, project, title) VALUES (?, ?, ?) ON CONFLICT(session_id)"
                " DO UPDATE SET title = COALESCE(excluded.title, cc_sessions.title)",
                (sid, info["project"], info["title"]),
            )
        for msg_id, sid, ts, model, inp, out, cr, w5, w1h, searches in rows:
            conn.execute(
                "INSERT OR REPLACE INTO cc_messages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (msg_id, sid, ts, model, inp, out, cr, w5 + w1h, searches, cost_usd(model, inp, out, cr, w5, w1h, searches)),
            )
    return len(rows)


def _changed_files(prefix: str, force: bool):
    """
    Session logs that changed since they were last handled.

    :param prefix: kv key prefix remembering each file's size and mtime ('ccimport:' or 'ccpush:')
    :param force: Return every file
    :return: Iterator of (path, kv key, signature)
    """
    for path in PROJECTS_DIR.rglob("*.jsonl"):
        st = path.stat()
        sig = f"{st.st_size}:{int(st.st_mtime)}"
        key = f"{prefix}{path}"
        if force or db.kv_get(key) != sig:
            yield path, key, sig


def import_logs(force: bool = False) -> int:
    """
    Import new/changed session logs into the database (when GAPA runs on the same Mac as Claude Code).

    :param force: Re-read every file even if unchanged
    :return: Number of messages upserted
    """
    if os.environ.get("GAPA_OFFLINE") or not PROJECTS_DIR.exists():  # tests / demo / server: no logs to read here
        return 0
    count = 0
    for path, key, sig in _changed_files("ccimport:", force):
        msgs, sessions = _parse_file(path)
        count += store(sessions, _rows(msgs))
        db.kv_set(key, sig)
    return count


PUSH_BATCH = 2000  # messages per request


def push_logs(server_url: str, token: str, force: bool = False) -> int:
    """
    Send new/changed session logs from this Mac to the GAPA server, which stores them.

    :param server_url: Server address, e.g. http://gapa:8765
    :param token: Shared push token
    :param force: Send every file even if unchanged
    :return: Number of messages sent
    """
    if not PROJECTS_DIR.exists():
        return 0
    sent = 0
    sessions, rows, done = {}, [], []

    def flush() -> None:
        nonlocal sessions, rows, done, sent
        if not done:
            return
        req = urllib.request.Request(
            f"{server_url.rstrip('/')}/api/cc-usage",
            data=json.dumps({"sessions": sessions, "messages": rows}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
        for key, sig in done:  # only remembered once the server has them
            db.kv_set(key, sig)
        sent += len(rows)
        sessions, rows, done = {}, [], []

    for path, key, sig in _changed_files("ccpush:", force):
        msgs, file_sessions = _parse_file(path)
        sessions.update(file_sessions)
        rows += _rows(msgs)
        done.append((key, sig))
        if len(rows) >= PUSH_BATCH:
            flush()
    flush()
    return sent
