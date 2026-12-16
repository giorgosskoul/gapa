"""Appointment storage and reminder logic."""

import json
from datetime import datetime, timedelta

from pydantic import BaseModel, Field

from gapa import clock, db

ALL_DAY_REMIND_HOUR = 9  # all-day events count as starting at 09:00 for reminders


class AppointmentIn(BaseModel):
    """Appointment fields sent by the calendar page."""

    title: str = Field(min_length=1)
    start: str  # ISO local datetime, e.g. 2026-12-16T14:00 (or date if all_day)
    end: str | None = None
    all_day: bool = False
    location: str | None = None
    notes: str | None = None
    remind_minutes: list[int] = [1440, 60, 10]


def _row_to_event(r) -> dict:
    """
    Convert a DB row to a FullCalendar event object.

    :param r: appointments row
    :return: Event dictionary
    """
    return {
        "id": r["id"],
        "title": r["title"],
        "start": r["start"],
        "end": r["end"],
        "allDay": bool(r["all_day"]),
        "extendedProps": {
            "location": r["location"],
            "notes": r["notes"],
            "remind_minutes": json.loads(r["remind_minutes"]),
        },
    }


def list_between(start: str, end: str) -> list[dict]:
    """
    Appointments overlapping a date range, in FullCalendar format.

    :param start: Range start (ISO)
    :param end: Range end (ISO)
    :return: List of event dictionaries
    """
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM appointments WHERE start < ? AND COALESCE(end, start) >= ? ORDER BY start",
            (end[:19], start[:19]),
        ).fetchall()
    return [_row_to_event(r) for r in rows]


def create(a: AppointmentIn) -> dict:
    """
    Insert a new appointment.

    :param a: Appointment data
    :return: The created event
    """
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO appointments (title, start, end, all_day, location, notes, remind_minutes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                a.title,
                a.start,
                a.end,
                int(a.all_day),
                a.location,
                a.notes,
                json.dumps(sorted(set(a.remind_minutes), reverse=True)),
            ),
        )
        row = conn.execute("SELECT * FROM appointments WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_event(row)


def update(appt_id: int, a: AppointmentIn) -> dict | None:
    """
    Update an appointment; resets sent reminders if its time changed.

    :param appt_id: Appointment id
    :param a: New appointment data
    :return: The updated event, or None if not found
    """
    with db.connect() as conn:
        old = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
        if old is None:
            return None
        reminders = json.dumps(sorted(set(a.remind_minutes), reverse=True))
        time_changed = old["start"] != a.start or bool(old["all_day"]) != a.all_day or old["remind_minutes"] != reminders
        conn.execute(
            "UPDATE appointments SET title=?, start=?, end=?, all_day=?, location=?, notes=?,"
            " remind_minutes=?, notified=CASE WHEN ? THEN '[]' ELSE notified END WHERE id=?",
            (a.title, a.start, a.end, int(a.all_day), a.location, a.notes, reminders, int(time_changed), appt_id),
        )
        row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
    return _row_to_event(row)


def delete(appt_id: int) -> bool:
    """
    Delete an appointment.

    :param appt_id: Appointment id
    :return: True if a row was deleted
    """
    with db.connect() as conn:
        return conn.execute("DELETE FROM appointments WHERE id = ?", (appt_id,)).rowcount == 1


def _start_dt(r) -> datetime:
    """
    Reminder reference time of an appointment, in Athens time.

    :param r: appointments row
    :return: Timezone-aware datetime
    """
    if r["all_day"]:
        d = datetime.fromisoformat(r["start"][:10])
        return d.replace(hour=ALL_DAY_REMIND_HOUR, tzinfo=clock.TZ)
    return datetime.fromisoformat(r["start"][:19]).replace(tzinfo=clock.TZ)


def _when_text(start: datetime, now: datetime, all_day: bool) -> str:
    """
    Describe how far away an appointment is, e.g. 'In 1 hour', 'Tomorrow', 'Now'.

    :param start: Appointment start (reminder reference time for all-day events)
    :param now: Current time
    :param all_day: Whether the appointment is all-day
    :return: Human-readable text
    """
    days = (start.date() - now.date()).days
    if all_day or days >= 1:
        return {0: "Today", 1: "Tomorrow"}.get(days, f"In {days} days")
    minutes = round((start - now).total_seconds() / 60)
    if minutes <= 1:
        return "Now"
    if minutes < 60:
        return f"In {minutes} min"
    hours = round(minutes / 60)
    return f"In {hours} hour{'s' if hours > 1 else ''}"


def due_reminders(now: datetime | None = None) -> list[tuple[int, str, str, list[int]]]:
    """
    Find appointments with reminders that are due and not yet sent.

    If several offsets are due at once (e.g. the laptop was asleep), one notification
    is sent and all of them are marked as sent.

    :param now: Current time (defaults to now in Athens)
    :return: List of (appointment id, title, message, offsets to mark as sent)
    """
    now = now or clock.now()
    horizon = (now + timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%S")
    floor = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    out = []
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM appointments WHERE start >= ? AND start <= ?", (floor, horizon)).fetchall()
    for r in rows:
        start = _start_dt(r)
        if now >= start + timedelta(minutes=1):
            continue  # already started
        sent = set(json.loads(r["notified"]))
        due = [m for m in json.loads(r["remind_minutes"]) if m not in sent and now >= start - timedelta(minutes=m)]
        if not due:
            continue
        when = "all day" if r["all_day"] else start.strftime("%H:%M")
        msg = f"{_when_text(start, now, bool(r['all_day']))} · {when}"
        if r["location"]:
            msg += f" · {r['location']}"
        out.append((r["id"], r["title"], msg, due))
    return out


def mark_sent(appt_id: int, offsets: list[int]) -> None:
    """
    Record reminder offsets as sent for an appointment.

    :param appt_id: Appointment id
    :param offsets: Offsets (minutes) to mark as sent
    :return: None
    """
    with db.connect() as conn:
        r = conn.execute("SELECT notified FROM appointments WHERE id = ?", (appt_id,)).fetchone()
        if r:
            sent = sorted(set(json.loads(r["notified"])) | set(offsets))
            conn.execute("UPDATE appointments SET notified = ? WHERE id = ?", (json.dumps(sent), appt_id))
