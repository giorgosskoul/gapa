"""Weekly check-in and diary: storage, CSV export, and when to ask."""

import csv
import io
from datetime import date, timedelta

from pydantic import BaseModel, Field

from gapa import clock, db
from gapa.paths import DIARY_DIR, ensure_dirs

SCORE = Field(ge=1, le=10)
FIELDS = [
    "week_id",
    "stress_free",
    "happy",
    "physical",
    "social",
    "unexpected",
    "weight_kg",
    "times_out",
    "psychologist",
    "dnd",
    "toastmasters",
    "tm_speech",
    "tm_role",
    "main_location",
    "submitted_at",
]


class CheckinIn(BaseModel):
    """Answers sent by the check-in page."""

    week_id: str = Field(pattern=r"^\d{4}-W\d{2}$")
    stress_free: int = SCORE
    happy: int = SCORE
    physical: int = SCORE
    social: int = SCORE
    unexpected: int = SCORE
    weight_kg: float | None = Field(default=None, gt=20, lt=300)
    times_out: int = Field(ge=0, le=50)
    psychologist: bool
    dnd: bool
    toastmasters: bool
    tm_speech: bool = False
    tm_role: str | None = None
    main_location: str | None = None


class DiaryIn(BaseModel):
    """A diary entry sent by the check-in page."""

    week_id: str = Field(pattern=r"^\d{4}-W\d{2}$")
    text: str = Field(min_length=1)


def target_week(d: date | None = None) -> str:
    """
    Which week a check-in made on day `d` is about: the current week on Fri-Sun,
    otherwise the previous week (e.g. a snoozed check-in answered on Monday).

    :param d: Day of answering, defaults to today
    :return: Week id like '2026-W51'
    """
    d = d or clock.today()
    return clock.week_id(d if d.weekday() >= 4 else d - timedelta(days=7))


def week_range(week_id: str) -> str:
    """
    Human-readable date range for a week id.

    :param week_id: Week id like '2026-W51'
    :return: Text like '14 Dec – 20 Dec 2026'
    """
    y, w = week_id.split("-W")
    mon = date.fromisocalendar(int(y), int(w), 1)
    sun = mon + timedelta(days=6)
    return f"{mon:%-d %b} – {sun:%-d %b %Y}"


def save_checkin(c: CheckinIn) -> None:
    """
    Insert or replace the check-in for a week.

    :param c: Check-in answers
    :return: None
    """
    row = c.model_dump()
    if not row["toastmasters"]:
        row["tm_speech"], row["tm_role"] = False, None
    row["submitted_at"] = clock.now().isoformat(timespec="seconds")
    cols = ", ".join(row)
    with db.connect() as conn:
        conn.execute(
            f"INSERT OR REPLACE INTO weekly_checkin ({cols}) VALUES ({', '.join('?' * len(row))})",
            [int(v) if isinstance(v, bool) else v for v in row.values()],
        )


def get_checkin(week_id: str) -> dict | None:
    """
    Load the check-in for a week.

    :param week_id: Week id
    :return: Check-in dictionary, or None if not answered
    """
    with db.connect() as conn:
        r = conn.execute("SELECT * FROM weekly_checkin WHERE week_id = ?", (week_id,)).fetchone()
    return dict(r) if r else None


def list_checkins(limit: int = 12) -> list[dict]:
    """
    Most recent check-ins.

    :param limit: Maximum number of weeks
    :return: List of check-in dictionaries, newest first
    """
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM weekly_checkin ORDER BY week_id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def known_locations() -> list[str]:
    """
    Locations used before, most frequent first (for the dropdown).

    :return: List of location names
    """
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT main_location, COUNT(*) n FROM weekly_checkin WHERE main_location IS NOT NULL"
            " AND main_location != '' GROUP BY main_location ORDER BY n DESC"
        ).fetchall()
    return [r["main_location"] for r in rows]


def checkins_csv() -> str:
    """
    All check-ins as CSV text.

    :return: CSV string
    """
    with db.connect() as conn:
        rows = conn.execute(f"SELECT {', '.join(FIELDS)} FROM weekly_checkin ORDER BY week_id").fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(FIELDS)
    w.writerows([tuple(r) for r in rows])
    return buf.getvalue()


def add_diary(d: DiaryIn) -> None:
    """
    Save a diary entry to the database and append it to data/diary/<week>.md.

    :param d: Diary entry
    :return: None
    """
    ts = clock.now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO diary (week_id, text, created_at) VALUES (?, ?, ?)",
            (d.week_id, d.text.strip(), ts.isoformat(timespec="seconds")),
        )
    ensure_dirs()
    path = DIARY_DIR / f"{d.week_id}.md"
    header = "" if path.exists() else f"# Diary {d.week_id} ({week_range(d.week_id)})\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{header}\n## {ts:%a %-d %b %Y, %H:%M}\n\n{d.text.strip()}\n")


def get_diary(week_id: str) -> list[dict]:
    """
    Diary entries of a week.

    :param week_id: Week id
    :return: List of entries (text, created_at), oldest first
    """
    with db.connect() as conn:
        rows = conn.execute("SELECT text, created_at FROM diary WHERE week_id = ? ORDER BY id", (week_id,)).fetchall()
    return [dict(r) for r in rows]


def snooze(week_id: str) -> None:
    """
    Postpone this week's check-in prompt to Monday.

    :param week_id: Week id
    :return: None
    """
    db.kv_set(f"checkin_snooze:{week_id}", "1")


def skip(week_id: str) -> None:
    """
    Do not ask about this week again.

    :param week_id: Week id
    :return: None
    """
    db.kv_set(f"checkin_skip:{week_id}", "1")


def should_prompt(d: date | None = None) -> str | None:
    """
    Decide whether to ask for a check-in today.

    Asks on Saturday and Sunday; on Monday only if the user pressed "remind me Monday".

    :param d: Day to evaluate, defaults to today
    :return: The week id to ask about, or None
    """
    d = d or clock.today()
    week = target_week(d)
    if get_checkin(week) or db.kv_get(f"checkin_skip:{week}"):
        return None
    snoozed = db.kv_get(f"checkin_snooze:{week}")
    if d.weekday() in (5, 6) and not snoozed:
        return week
    if d.weekday() == 0 and snoozed:
        return week
    return None
