"""Data for the 'Today' home page: a quick look at everything GAPA tracks."""

import json
from datetime import timedelta

from gapa import appointments, checkin, clock, db, digest, expenses, gym, usage
from gapa.bus import CHECK_HOUR


def _greeting(hour: int) -> str:
    """
    Greeting for the time of day.

    :param hour: Hour of the day (0-23)
    :return: Greeting text
    """
    if 5 <= hour < 12:
        return "Good morning"
    if 12 <= hour < 18:
        return "Good afternoon"
    return "Good evening"


def _next_bus_check(now) -> str:
    """
    When the next scheduled bus check runs.

    :param now: Current Athens time
    :return: Text like 'Thu 21:00'
    """
    for add in range(8):
        d = now + timedelta(days=add)
        if d.weekday() in (6, 0, 1, 2, 3) and (add > 0 or now.hour < CHECK_HOUR):
            return f"{d:%a} {CHECK_HOUR}:00"
    return "—"


def _bus() -> dict:
    """
    Latest bus check plus this month's numbers.

    :return: Dictionary for the bus card
    """
    now = clock.now()
    month = now.strftime("%Y-%m")
    with db.connect() as conn:
        last = conn.execute("SELECT * FROM bus_checks ORDER BY id DESC LIMIT 1").fetchone()
        stats = conn.execute(
            "SELECT COUNT(*) n, COALESCE(SUM(found), 0) found FROM bus_checks WHERE substr(ts,1,7) = ?", (month,)
        ).fetchone()
    latest = None
    if last:
        latest = {**json.loads(last["summary"]), "checked_at": last["ts"], "found": bool(last["found"])}
    return {"latest": latest, "next_check": _next_bus_check(now), "month_checks": stats["n"], "month_found": stats["found"]}


def summary() -> dict:
    """
    Everything the Today page shows.

    :return: Dictionary with greeting, agenda, bus, usage, digest and check-in sections
    """
    now = clock.now()
    today = now.date()
    start = today.isoformat()
    end = (today + timedelta(days=2)).isoformat()
    agenda = [
        e
        for e in appointments.list_between(start, end)
        if (e["end"] or e["start"]) >= now.strftime("%Y-%m-%dT%H:%M") or e["allDay"]
    ]

    week = usage.summary("week", today)
    latest_digest = next((digest.get(w) for w in digest.weeks()), None)
    history = checkin.list_checkins(1)
    due_week = checkin.should_prompt()
    return {
        "greeting": _greeting(now.hour),
        "now": now.isoformat(timespec="minutes"),
        "agenda": agenda,
        "bus": _bus(),
        "usage": {
            "title": week["title"],
            "totals": week["totals"],
            "days": [{"label": b["label"], "cost": sum(b["values"].values())} for b in week["buckets"]],
        },
        "digest": latest_digest
        and {
            "week_id": latest_digest["week_id"],
            "sentence": latest_digest["week_in_one_sentence"],
            "stories": [s["title"] for s in latest_digest["stories"][:3]],
            "terms": [g["term"] for g in latest_digest["glossary"]],
        },
        "gym": gym.home_summary(),
        "expenses": expenses.home_summary(),
        "checkin": {
            "last": history[0] if history else None,
            "due_week": due_week,
            "this_target": checkin.target_week(),
            "this_done": bool(checkin.get_checkin(checkin.target_week())),
        },
    }
