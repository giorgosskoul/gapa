"""Import token usage from Claude Code session logs (~/.claude/projects/**/*.jsonl)."""

import json
import os
from datetime import datetime
from pathlib import Path

from gapa import clock, db
from gapa.pricing import cost_usd

PROJECTS_DIR = Path.home() / ".claude" / "projects"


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


def import_logs(force: bool = False) -> int:
    """
    Import new/changed session logs into the database.

    :param force: Re-read every file even if unchanged
    :return: Number of messages upserted
    """
    if os.environ.get("GAPA_OFFLINE") or not PROJECTS_DIR.exists():  # tests / demo: don't read real logs
        return 0
    count = 0
    for path in PROJECTS_DIR.rglob("*.jsonl"):
        st = path.stat()
        sig = f"{st.st_size}:{int(st.st_mtime)}"
        key = f"ccimport:{path}"
        if not force and db.kv_get(key) == sig:
            continue
        msgs, sessions = _parse_file(path)
        with db.connect() as conn:
            for sid, info in sessions.items():
                conn.execute(
                    "INSERT INTO cc_sessions (session_id, project, title) VALUES (?, ?, ?) ON CONFLICT(session_id)"
                    " DO UPDATE SET title = COALESCE(excluded.title, cc_sessions.title)",
                    (sid, info["project"], info["title"]),
                )
            for msg_id, (sid, ts, model, u) in msgs.items():
                cw = u.get("cache_creation") or {}
                w1h = cw.get("ephemeral_1h_input_tokens", 0) or 0
                w5 = cw.get("ephemeral_5m_input_tokens", 0) if cw else (u.get("cache_creation_input_tokens") or 0)
                searches = (u.get("server_tool_use") or {}).get("web_search_requests", 0) or 0
                inp, out, cr = (
                    u.get("input_tokens", 0) or 0,
                    u.get("output_tokens", 0) or 0,
                    u.get("cache_read_input_tokens", 0) or 0,
                )
                local = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(clock.TZ)
                conn.execute(
                    "INSERT OR REPLACE INTO cc_messages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        msg_id,
                        sid,
                        local.isoformat(timespec="seconds"),
                        model,
                        inp,
                        out,
                        cr,
                        w5 + w1h,
                        searches,
                        cost_usd(model, inp, out, cr, w5, w1h, searches),
                    ),
                )
                count += 1
        db.kv_set(key, sig)
    return count
