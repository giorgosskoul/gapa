"""Usage dashboard data: GAPA API calls + Claude Code sessions, grouped for one period."""

from collections import defaultdict
from datetime import date, datetime, timedelta

from gapa import db, llm
from gapa.fx import Converter
from gapa.pricing import model_label

JOB_LABELS = {"bus": "Bus strike check", "ai_news": "AI news digest", "test": "Test call"}


def period_bounds(kind: str, anchor: date) -> tuple[datetime, datetime, list[tuple[str, str]], str]:
    """
    Start/end of a day/week/month period, its chart buckets, and a title.

    :param kind: 'day', 'week' or 'month'
    :param anchor: Any date inside the period
    :return: (start, end, [(bucket key prefix, bucket label)], period title)
    """
    if kind == "day":
        start = datetime.combine(anchor, datetime.min.time())
        buckets = [(f"{anchor.isoformat()}T{h:02d}", f"{h:02d}") for h in range(24)]
        return start, start + timedelta(days=1), buckets, f"{anchor:%a %-d %b %Y}"
    if kind == "week":
        mon = anchor - timedelta(days=anchor.weekday())
        days = [mon + timedelta(days=i) for i in range(7)]
        start = datetime.combine(mon, datetime.min.time())
        title = f"Week {mon.isocalendar()[1]} · {mon:%-d %b} – {days[-1]:%-d %b %Y}"
        return start, start + timedelta(days=7), [(d.isoformat(), f"{d:%a %-d}") for d in days], title
    first = anchor.replace(day=1)
    nxt = (first + timedelta(days=32)).replace(day=1)
    days = [first + timedelta(days=i) for i in range((nxt - first).days)]
    start = datetime.combine(first, datetime.min.time())
    end = datetime.combine(nxt, datetime.min.time())
    return start, end, [(d.isoformat(), f"{d.day}") for d in days], f"{first:%B %Y}"


def _rows(start: str, end: str, source: str) -> list[dict]:
    """
    Usage rows from both sources in one shape.

    :param start: Period start (ISO local, no offset)
    :param end: Period end (ISO local, no offset)
    :param source: 'all', 'gapa' or 'claude_code'
    :return: List of row dictionaries
    """
    out = []
    with db.connect() as conn:
        if source in ("all", "gapa"):
            for r in conn.execute("SELECT * FROM api_usage WHERE substr(ts,1,19) >= ? AND substr(ts,1,19) < ?", (start, end)):
                out.append(
                    {**dict(r), "source": "gapa", "group": JOB_LABELS.get(r["job"], r["job"]), "session_id": None, "title": None}
                )
        if source in ("all", "claude_code"):
            for r in conn.execute(
                "SELECT m.*, s.project, s.title FROM cc_messages m LEFT JOIN cc_sessions s USING (session_id)"
                " WHERE substr(m.ts,1,19) >= ? AND substr(m.ts,1,19) < ?",
                (start, end),
            ):
                out.append({**dict(r), "source": "claude_code", "group": r["project"] or "?"})
    return out


def summary(kind: str, anchor: date, currency: str = "EUR", source: str = "all") -> dict:
    """
    Everything the usage page shows for one period.

    :param kind: 'day', 'week' or 'month'
    :param anchor: Any date inside the period
    :param currency: 'EUR' or 'USD'
    :param source: 'all', 'gapa' or 'claude_code'
    :return: Dictionary with totals, chart buckets, per-model, per-group and per-session breakdowns
    """
    start, end, buckets, title = period_bounds(kind, anchor)
    rows = _rows(start.isoformat(), end.isoformat(), source)
    conv = Converter()
    money = (lambda usd, day: conv.to_eur(usd, day)) if currency == "EUR" else (lambda usd, day: usd)

    totals = {"cost": 0.0, "gapa": 0.0, "claude_code": 0.0, "tokens": 0, "calls": 0}
    by_bucket = defaultdict(lambda: defaultdict(float))
    by_model = defaultdict(
        lambda: {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "searches": 0, "calls": 0, "cost": 0.0}
    )
    by_group = defaultdict(lambda: {"cost": 0.0, "calls": 0, "tokens": 0})
    sessions = defaultdict(lambda: {"cost": 0.0, "tokens": 0, "calls": 0, "models": set(), "first": None, "last": None})
    key_len = 13 if kind == "day" else 10
    for r in rows:
        c = money(r["cost_usd"], r["ts"][:10])
        tok = r["input_tok"] + r["output_tok"] + r["cache_read_tok"] + r["cache_write_tok"]
        totals["cost"] += c
        totals[r["source"]] += c
        totals["tokens"] += tok
        totals["calls"] += 1
        by_bucket[r["ts"][:key_len]][r["model"]] += c
        m = by_model[r["model"]]
        m["input"] += r["input_tok"]
        m["output"] += r["output_tok"]
        m["cache_read"] += r["cache_read_tok"]
        m["cache_write"] += r["cache_write_tok"]
        m["searches"] += r["web_searches"]
        m["calls"] += 1
        m["cost"] += c
        g = by_group[(r["source"], r["group"])]
        g["cost"] += c
        g["calls"] += 1
        g["tokens"] += tok
        if r["session_id"]:
            s = sessions[r["session_id"]]
            s.update(title=r["title"] or "(untitled session)", project=r["group"])
            s["cost"] += c
            s["tokens"] += tok
            s["calls"] += 1
            s["models"].add(model_label(r["model"]))
            s["first"] = min(filter(None, [s["first"], r["ts"]]))
            s["last"] = max(filter(None, [s["last"], r["ts"]]))

    models = sorted(by_model, key=lambda k: -by_model[k]["cost"])
    return {
        "kind": kind,
        "anchor": anchor.isoformat(),
        "title": title,
        "currency": currency,
        "source": source,
        "totals": totals,
        "models": [{"model": k, "label": model_label(k), **by_model[k]} for k in models],
        "buckets": [{"key": key, "label": label, "values": dict(by_bucket.get(key, {}))} for key, label in buckets],
        "groups": sorted(({"source": src, "name": name, **v} for (src, name), v in by_group.items()), key=lambda g: -g["cost"]),
        "sessions": sorted(
            ({"session_id": sid, **{**v, "models": sorted(v["models"])}} for sid, v in sessions.items()),
            key=lambda s: s["last"],
            reverse=True,
        ),
        "credit": llm.credit_status(),
        "rate_usd_to_eur": conv.rate(anchor.isoformat()),
    }
