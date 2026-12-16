"""Gym tracker: gyms, exercises per muscle group, and dated sessions of sets (never overwritten)."""

import datetime as dt
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from gapa import clock, db

MUSCLES = [("chest", "Chest"), ("shoulders", "Shoulders"), ("triceps", "Triceps"), ("back", "Back"),
           ("biceps", "Biceps"), ("legs", "Legs"), ("abs", "Abs")]
Muscle = Literal["chest", "shoulders", "triceps", "back", "biceps", "legs", "abs"]
DEFAULT_GYM = "Alter-Life-Ampelokipi-Athens"
STALE_DAYS = 14          # "not trained in 2 weeks" hint
TREND_POINTS = 12        # sessions shown in the per-exercise progress chart


class NameIn(BaseModel):
    """A new or changed name (gym or exercise)."""

    name: str = Field(min_length=1, max_length=80)


class ExerciseIn(BaseModel):
    """A new exercise in one gym's muscle section."""

    gym_id: int
    muscle: Muscle
    name: str = Field(min_length=1, max_length=80)


class SetIn(BaseModel):
    """One set: weight and (optionally) reps."""

    kg: float = Field(ge=0, le=1000)
    reps: int | None = Field(default=None, ge=0, le=1000)


class SessionIn(BaseModel):
    """A saved session of one exercise."""

    sets: list[SetIn] = Field(min_length=1, max_length=20)
    date: dt.date | None = None


def ensure_default_gym() -> None:
    """
    Create the first gym if there are none yet.

    :return: None
    """
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM gyms LIMIT 1").fetchone():
            conn.execute("INSERT INTO gyms (name, position) VALUES (?, 0)", (DEFAULT_GYM,))


def list_gyms() -> list[dict]:
    """
    All gyms in tab order.

    :return: List of {id, name}
    """
    ensure_default_gym()
    with db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT id, name FROM gyms ORDER BY position, id")]


def create_gym(name: str) -> dict:
    """
    Add a gym at the end of the tabs.

    :param name: Gym name
    :return: The new gym
    """
    with db.connect() as conn:
        pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM gyms").fetchone()[0]
        cur = conn.execute("INSERT INTO gyms (name, position) VALUES (?, ?)", (name.strip(), pos))
    return {"id": cur.lastrowid, "name": name.strip()}


def rename_gym(gym_id: int, name: str) -> bool:
    """
    Rename a gym.

    :param gym_id: Gym id
    :param name: New name
    :return: True if the gym exists
    """
    with db.connect() as conn:
        return conn.execute("UPDATE gyms SET name = ? WHERE id = ?", (name.strip(), gym_id)).rowcount == 1


def delete_gym(gym_id: int) -> bool:
    """
    Delete a gym with all its exercises and their history.

    :param gym_id: Gym id
    :return: True if the gym existed
    """
    with db.connect() as conn:
        conn.execute("DELETE FROM gym_sets WHERE session_id IN (SELECT s.id FROM gym_sessions s "
                     "JOIN gym_exercises e ON e.id = s.exercise_id WHERE e.gym_id = ?)", (gym_id,))
        conn.execute("DELETE FROM gym_sessions WHERE exercise_id IN (SELECT id FROM gym_exercises WHERE gym_id = ?)",
                     (gym_id,))
        conn.execute("DELETE FROM gym_exercises WHERE gym_id = ?", (gym_id,))
        return conn.execute("DELETE FROM gyms WHERE id = ?", (gym_id,)).rowcount == 1


def copy_exercises(dst_gym: int, src_gym: int) -> int:
    """
    Copy the exercise list (names only, no history) from one gym to another, skipping names it already has.

    :param dst_gym: Gym receiving the exercises
    :param src_gym: Gym to copy from
    :return: Number of exercises added
    """
    with db.connect() as conn:
        have = {(r["muscle"], r["name"].lower()) for r in
                conn.execute("SELECT muscle, name FROM gym_exercises WHERE gym_id = ? AND archived = 0", (dst_gym,))}
        added = 0
        for r in conn.execute("SELECT muscle, name, position FROM gym_exercises WHERE gym_id = ? AND archived = 0 "
                              "ORDER BY position, id", (src_gym,)).fetchall():
            if (r["muscle"], r["name"].lower()) not in have:
                conn.execute("INSERT INTO gym_exercises (gym_id, muscle, name, position) VALUES (?, ?, ?, ?)",
                             (dst_gym, r["muscle"], r["name"], r["position"]))
                added += 1
    return added


def add_exercise(e: ExerciseIn) -> dict:
    """
    Add an exercise at the end of its muscle section.

    :param e: Exercise data
    :return: The new exercise id and name
    """
    with db.connect() as conn:
        pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM gym_exercises WHERE gym_id = ? AND muscle = ?",
                           (e.gym_id, e.muscle)).fetchone()[0]
        cur = conn.execute("INSERT INTO gym_exercises (gym_id, muscle, name, position) VALUES (?, ?, ?, ?)",
                           (e.gym_id, e.muscle, e.name.strip(), pos))
    return {"id": cur.lastrowid, "name": e.name.strip()}


def rename_exercise(ex_id: int, name: str) -> bool:
    """
    Rename an exercise.

    :param ex_id: Exercise id
    :param name: New name
    :return: True if it exists
    """
    with db.connect() as conn:
        return conn.execute("UPDATE gym_exercises SET name = ? WHERE id = ?", (name.strip(), ex_id)).rowcount == 1


def archive_exercise(ex_id: int) -> bool:
    """
    Remove an exercise from the page; its history stays in the database.

    :param ex_id: Exercise id
    :return: True if it exists
    """
    with db.connect() as conn:
        return conn.execute("UPDATE gym_exercises SET archived = 1 WHERE id = ?", (ex_id,)).rowcount == 1


def save_session(ex_id: int, s: SessionIn) -> dict | None:
    """
    Store a new dated session of an exercise (always a new row, never an overwrite).

    :param ex_id: Exercise id
    :param s: Sets and optional date (defaults to today)
    :return: The stored session, or None if the exercise does not exist
    """
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM gym_exercises WHERE id = ?", (ex_id,)).fetchone():
            return None
        d = (s.date or clock.today()).isoformat()
        cur = conn.execute("INSERT INTO gym_sessions (exercise_id, date, created_at) VALUES (?, ?, ?)",
                           (ex_id, d, clock.now().isoformat(timespec="seconds")))
        conn.executemany("INSERT INTO gym_sets (session_id, idx, kg, reps) VALUES (?, ?, ?, ?)",
                         [(cur.lastrowid, i, st.kg, st.reps) for i, st in enumerate(s.sets, 1)])
    return {"id": cur.lastrowid, "date": d, "sets": [st.model_dump() for st in s.sets]}


def delete_session(session_id: int) -> bool:
    """
    Delete one saved session (to fix a mistake).

    :param session_id: Session id
    :return: True if it existed
    """
    with db.connect() as conn:
        conn.execute("DELETE FROM gym_sets WHERE session_id = ?", (session_id,))
        return conn.execute("DELETE FROM gym_sessions WHERE id = ?", (session_id,)).rowcount == 1


def _sessions(conn, where: str, params: tuple) -> dict[int, list[dict]]:
    """
    Load sessions with their sets, grouped by exercise, newest first.

    :param conn: Open database connection
    :param where: SQL condition on gym_exercises (alias e)
    :param params: Parameters for the condition
    :return: {exercise_id: [{id, date, sets: [{kg, reps}]}]}
    """
    rows = conn.execute(
        "SELECT s.id, s.exercise_id, s.date, st.kg, st.reps FROM gym_sessions s "
        "JOIN gym_exercises e ON e.id = s.exercise_id LEFT JOIN gym_sets st ON st.session_id = s.id "
        f"WHERE {where} ORDER BY s.date DESC, s.id DESC, st.idx", params).fetchall()
    out: dict[int, list[dict]] = {}
    by_id: dict[int, dict] = {}
    for r in rows:
        if r["id"] not in by_id:
            by_id[r["id"]] = {"id": r["id"], "date": r["date"], "sets": []}
            out.setdefault(r["exercise_id"], []).append(by_id[r["id"]])
        if r["kg"] is not None:
            by_id[r["id"]]["sets"].append({"kg": r["kg"], "reps": r["reps"]})
    return out


def _top(session: dict | None) -> float | None:
    """
    Heaviest set of a session.

    :param session: Session dictionary
    :return: Top weight in kg, or None
    """
    return max((s["kg"] for s in session["sets"]), default=None) if session else None


def gym_view(gym_id: int) -> dict | None:
    """
    Everything the gym page shows for one gym: its sections, exercises, latest values and hints.

    Weekly sets and "last trained" count every gym, since a muscle doesn't care where it was trained.

    :param gym_id: Gym id
    :return: Page data, or None if the gym does not exist
    """
    today = clock.today()
    monday = today - timedelta(days=today.weekday())
    with db.connect() as conn:
        gym = conn.execute("SELECT id, name FROM gyms WHERE id = ?", (gym_id,)).fetchone()
        if not gym:
            return None
        exercises = conn.execute("SELECT id, muscle, name FROM gym_exercises WHERE gym_id = ? AND archived = 0 "
                                 "ORDER BY position, id", (gym_id,)).fetchall()
        sessions = _sessions(conn, "e.gym_id = ?", (gym_id,))
        stats = {r["muscle"]: r for r in conn.execute(
            "SELECT e.muscle, MAX(s.date) last, "
            "SUM(CASE WHEN s.date >= ? THEN (SELECT COUNT(*) FROM gym_sets WHERE session_id = s.id) ELSE 0 END) week_sets "
            "FROM gym_sessions s JOIN gym_exercises e ON e.id = s.exercise_id GROUP BY e.muscle",
            (monday.isoformat(),))}
    muscles = []
    for key, label in MUSCLES:
        exs = []
        for e in (e for e in exercises if e["muscle"] == key):
            hist = sessions.get(e["id"], [])
            latest, prev = (hist + [None, None])[:2]
            delta = _top(latest) - _top(prev) if latest and prev and _top(latest) is not None and _top(prev) is not None else None
            exs.append({"id": e["id"], "name": e["name"], "latest": latest, "previous": prev, "delta_kg": delta,
                        "sessions": len(hist),
                        "trend": [{"date": h["date"], "kg": _top(h)} for h in reversed(hist[:TREND_POINTS])]})
        st = stats.get(key)
        last = st["last"] if st else None
        days = (today - date.fromisoformat(last)).days if last else None
        muscles.append({"key": key, "label": label, "exercises": exs, "last_trained": last, "days_since": days,
                        "stale": bool(exs) and (days is None or days >= STALE_DAYS),
                        "week_sets": (st["week_sets"] or 0) if st else 0})
    return {"gym": dict(gym), "muscles": muscles, "today": today.isoformat(), "stale_days": STALE_DAYS}


def history(ex_id: int) -> list[dict]:
    """
    Every saved session of an exercise, newest first.

    :param ex_id: Exercise id
    :return: List of {id, date, sets}
    """
    with db.connect() as conn:
        return _sessions(conn, "e.id = ?", (ex_id,)).get(ex_id, [])
