"""Gym tracker: gyms, exercises per muscle group, and dated sessions of sets (never overwritten)."""

import datetime as dt
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from gapa import clock, db

MUSCLES = [
    ("chest", "Chest"),
    ("shoulders", "Shoulders"),
    ("triceps", "Triceps"),
    ("back", "Back"),
    ("biceps", "Biceps"),
    ("legs", "Legs"),
    ("abs", "Abs"),
]
EMOJI = {"chest": "🏋️", "shoulders": "🤸", "triceps": "🔱", "back": "🐢", "biceps": "💪", "legs": "🦵", "abs": "🍫"}
PROGRESS_WEEKS = 4
Muscle = Literal["chest", "shoulders", "triceps", "back", "biceps", "legs", "abs"]
DEFAULT_GYM = "Alter-Life-Ampelokipi-Athens"
STALE_DAYS = 14  # "not trained in 2 weeks" hint
TREND_POINTS = 12  # sessions shown in the per-exercise progress chart
EWMA_ALPHA = 0.3  # smoothing of the per-exercise trend line (weight of the newest session)
NOISE_PCT = 5.0  # strength varies ~4-5% day to day (1RM test-retest CV), so smaller changes count as "steady"
PHASE_EDGE = 3  # a phase's start and end level: median score of its first and last 3 sessions
PERIODS = [("morning", "Morning", "07–12"), ("midday", "Midday", "12–20"), ("night", "Night", "20–24")]


PHASES = [("cut", "Cut"), ("bulk", "Bulk"), ("maintain", "Maintain")]
Phase = Literal["cut", "bulk", "maintain"]


class PhaseIn(BaseModel):
    """The training phase from today on."""

    phase: Phase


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


def phase_view() -> dict:
    """
    The current training phase and every change before it (all gyms: it's about the person, not the gym).

    :return: {phases: [{key, label}], current: {phase, since} or None, history: [{phase, since}] newest first}
    """
    with db.connect() as conn:
        rows = [
            {"phase": r["phase"], "since": r["date"]}
            for r in conn.execute("SELECT date, phase FROM gym_phases ORDER BY date DESC")
        ]
    return {"phases": [{"key": k, "label": v} for k, v in PHASES], "current": rows[0] if rows else None, "history": rows}


def _weights(start: date, end: date) -> list[tuple[str, float]]:
    """
    Body weights from the weekly check-ins of the weeks that overlap a period.

    :param start: First day
    :param end: Last day
    :return: [(week_id, kg)] oldest first
    """
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT week_id, weight_kg FROM weekly_checkin WHERE weight_kg IS NOT NULL ORDER BY week_id"
        ).fetchall()
    out = []
    for r in rows:
        y, w = r["week_id"].split("-W")
        monday = date.fromisocalendar(int(y), int(w), 1)
        if monday <= end and monday + timedelta(days=6) >= start:
            out.append((r["week_id"], r["weight_kg"]))
    return out


def _pct(a: float, b: float) -> float:
    """
    Percent change from a to b.

    :param a: Before (non-zero)
    :param b: After
    :return: Change in %, rounded to 0.1
    """
    return round((b - a) / a * 100, 1)


def phase_summary() -> list[dict]:
    """
    How each training phase went: strength change per exercise and overall, next to the body weight change.

    An exercise's start and end level are the median scores (see score()) of its first and last few sessions in
    the phase, so one good or bad day doesn't decide the result; it needs at least two sessions in the phase.
    All gyms and removed exercises count, since this is about the person. Strength relative to body weight is
    the fair measure for a cut, where losing weight makes the same lifts harder.

    :return: Phases newest first: [{phase, label, since, until (None while current), days, exercises: [{name,
             from, to, pct}] best first, strength_pct, verdict (up/down/steady/None), weight_from, weight_to,
             weight_pct, relative_pct, noise_pct}]
    """
    today = clock.today()
    labels = dict(PHASES)
    with db.connect() as conn:
        starts = [
            (date.fromisoformat(r["date"]), r["phase"]) for r in conn.execute("SELECT date, phase FROM gym_phases ORDER BY date")
        ]
    if not starts:
        return []
    by_ex = _scored_exercises("1 = 1", ())
    out = []
    for i, (since, phase) in enumerate(starts):
        until = starts[i + 1][0] - timedelta(days=1) if i + 1 < len(starts) else None
        end = until or today
        exs = []
        for e in by_ex.values():
            vals = [h["score"] for h in e["hist"] if h["score"] is not None and since.isoformat() <= h["date"] <= end.isoformat()]
            if len(vals) < 2:
                continue
            n = min(PHASE_EDGE, len(vals) // 2)
            a, b = _median(vals[:n]), _median(vals[-n:])
            exs.append({"name": e["name"], "from": round(a, 1), "to": round(b, 1), "pct": _pct(a, b)})
        exs.sort(key=lambda x: -x["pct"])
        strength = round(sum(x["pct"] for x in exs) / len(exs), 1) if exs else None
        weights = _weights(since, end)
        w_from, w_to = (weights[0][1], weights[-1][1]) if len(weights) >= 2 else (None, None)
        w_pct = _pct(w_from, w_to) if w_from else None
        relative = (
            round(((1 + strength / 100) / (1 + w_pct / 100) - 1) * 100, 1) if strength is not None and w_pct is not None else None
        )
        verdict = None if strength is None else "steady" if abs(strength) < NOISE_PCT else "up" if strength > 0 else "down"
        out.append(
            {
                "phase": phase,
                "label": labels.get(phase, phase),
                "since": since.isoformat(),
                "until": until.isoformat() if until else None,
                "days": (end - since).days + 1,
                "exercises": exs,
                "strength_pct": strength,
                "verdict": verdict,
                "weight_from": w_from,
                "weight_to": w_to,
                "weight_pct": w_pct,
                "relative_pct": relative,
                "noise_pct": NOISE_PCT,
            }
        )
    return out[::-1]


def set_phase(phase: str) -> dict:
    """
    Start a phase today. Choosing the current phase again changes nothing; changing it twice in a day keeps the last.

    :param phase: cut, bulk or maintain
    :return: phase_view() afterwards
    """
    today = clock.today().isoformat()
    with db.connect() as conn:
        cur = conn.execute("SELECT date, phase FROM gym_phases ORDER BY date DESC LIMIT 1").fetchone()
        if not cur or cur["phase"] != phase:
            before = conn.execute("SELECT phase FROM gym_phases WHERE date < ? ORDER BY date DESC LIMIT 1", (today,)).fetchone()
            if cur and cur["date"] == today and before and before["phase"] == phase:
                conn.execute("DELETE FROM gym_phases WHERE date = ?", (today,))  # changed back the same day: undo
            else:
                conn.execute(
                    "INSERT INTO gym_phases (date, phase, created_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(date) DO UPDATE SET phase = excluded.phase, created_at = excluded.created_at",
                    (today, phase, clock.now().isoformat(timespec="seconds")),
                )
    return phase_view()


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
        conn.execute(
            "DELETE FROM gym_sets WHERE session_id IN (SELECT s.id FROM gym_sessions s "
            "JOIN gym_exercises e ON e.id = s.exercise_id WHERE e.gym_id = ?)",
            (gym_id,),
        )
        conn.execute("DELETE FROM gym_sessions WHERE exercise_id IN (SELECT id FROM gym_exercises WHERE gym_id = ?)", (gym_id,))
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
        have = {
            (r["muscle"], r["name"].lower())
            for r in conn.execute("SELECT muscle, name FROM gym_exercises WHERE gym_id = ? AND archived = 0", (dst_gym,))
        }
        added = 0
        for r in conn.execute(
            "SELECT muscle, name, position FROM gym_exercises WHERE gym_id = ? AND archived = 0 ORDER BY position, id", (src_gym,)
        ).fetchall():
            if (r["muscle"], r["name"].lower()) not in have:
                conn.execute(
                    "INSERT INTO gym_exercises (gym_id, muscle, name, position) VALUES (?, ?, ?, ?)",
                    (dst_gym, r["muscle"], r["name"], r["position"]),
                )
                added += 1
    return added


def add_exercise(e: ExerciseIn) -> dict:
    """
    Add an exercise at the end of its muscle section.

    :param e: Exercise data
    :return: The new exercise id and name
    """
    with db.connect() as conn:
        pos = conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM gym_exercises WHERE gym_id = ? AND muscle = ?", (e.gym_id, e.muscle)
        ).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO gym_exercises (gym_id, muscle, name, position) VALUES (?, ?, ?, ?)",
            (e.gym_id, e.muscle, e.name.strip(), pos),
        )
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
        cur = conn.execute(
            "INSERT INTO gym_sessions (exercise_id, date, created_at) VALUES (?, ?, ?)",
            (ex_id, d, clock.now().isoformat(timespec="seconds")),
        )
        conn.executemany(
            "INSERT INTO gym_sets (session_id, idx, kg, reps) VALUES (?, ?, ?, ?)",
            [(cur.lastrowid, i, st.kg, st.reps) for i, st in enumerate(s.sets, 1)],
        )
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
        f"WHERE {where} ORDER BY s.date DESC, s.id DESC, st.idx",
        params,
    ).fetchall()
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


def e1rm(kg: float, reps: int | None) -> float | None:
    """
    Estimated one-rep max of one set: the weight you could lift once, judged from a heavier-rep set.

    Brzycki up to 10 reps (the most accurate range in studies), Epley for 11-12 (the two agree at exactly 10),
    and sets above 12 reps are counted as 12, since every formula gets unreliable there.

    :param kg: Weight of the set
    :param reps: Reps done, or None when not entered
    :return: Estimated 1RM in kg, or None without reps or weight
    """
    if not reps or kg <= 0:
        return None
    if reps == 1:
        return kg
    if reps <= 10:
        return kg * 36 / (37 - reps)
    return kg * (1 + min(reps, 12) / 30)


def score(sets: list[dict]) -> dict | None:
    """
    Progress score of one session: the best set's estimated 1RM, so 80 kg x 8 beats 85 kg x 5.

    Sets without reps can't be estimated; a session with none falls back to its top weight (flagged).

    :param sets: [{kg, reps}]
    :return: {score: kg (unrounded; round for display), estimated: True if from reps}, or None (no sets, or bodyweight only)
    """
    est = [v for s in sets if (v := e1rm(s["kg"], s["reps"])) is not None]
    if est:
        return {"score": max(est), "estimated": True}
    top = max((s["kg"] for s in sets), default=0)
    return {"score": top, "estimated": False} if top > 0 else None


def _median(values: list[float]) -> float:
    """
    Median of a non-empty list.

    :param values: Numbers
    :return: The middle value (mean of the two middle ones for an even count)
    """
    v = sorted(values)
    mid = len(v) // 2
    return v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2


def _smooth(values: list[float]) -> list[float]:
    """
    Exponentially weighted moving average, so one off day doesn't swing the trend line.

    :param values: Scores, oldest first
    :return: Smoothed values, same length
    """
    out: list[float] = []
    for v in values:
        out.append(round(v if not out else EWMA_ALPHA * v + (1 - EWMA_ALPHA) * out[-1], 1))
    return out


def _scored(sessions: list[dict]) -> list[dict]:
    """
    Sessions with their score, oldest first.

    :param sessions: [{id, date, sets}] in any order
    :return: [{date, sets: count, score (None for bodyweight-only), estimated}]
    """
    return [
        {"date": s["date"], "sets": len(s["sets"]), **(score(s["sets"]) or {"score": None, "estimated": False})}
        for s in sorted(sessions, key=lambda x: (x["date"], x["id"]))
    ]


def _period(hhmm: str) -> str:
    """
    Part of the day a time falls in. The gym closes at midnight, so anything from 20:00 on is night
    (and a save after midnight is a late night too).

    :param hhmm: 'HH:MM'
    :return: morning, midday or night
    """
    if "07:00" <= hhmm < "12:00":
        return "morning"
    if "12:00" <= hhmm < "20:00":
        return "midday"
    return "night"


def visits() -> dict:
    """
    How often you go to the gym, across all gyms: a visit is a day with at least one saved session.

    A day's part of the day is taken from its last save. Sessions saved on another day (entered later for a past
    date) say nothing about the time of the workout, so such days count as visits with an unknown time.

    :return: {this_week, avg_per_week (complete weeks since the first visit, or None), weeks,
              total, periods: [{key, label, hours, count}], unknown}
    """
    today = clock.today()
    monday = today - timedelta(days=today.weekday())
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT date, MAX(CASE WHEN substr(created_at, 1, 10) = date THEN substr(created_at, 12, 5) END) last_save "
            "FROM gym_sessions GROUP BY date ORDER BY date"
        ).fetchall()
    counts = {k: 0 for k, *_ in PERIODS}
    unknown = 0
    for r in rows:
        if r["last_save"]:
            counts[_period(r["last_save"])] += 1
        else:
            unknown += 1
    this_week = sum(r["date"] >= monday.isoformat() for r in rows)
    avg, weeks = None, 0
    if rows:
        first = date.fromisoformat(rows[0]["date"])
        weeks = (monday - (first - timedelta(days=first.weekday()))).days // 7  # complete weeks before this one
        if weeks:
            avg = round((len(rows) - this_week) / weeks, 1)
    return {
        "this_week": this_week,
        "avg_per_week": avg,
        "weeks": weeks,
        "total": len(rows),
        "periods": [{"key": k, "label": label, "hours": hours, "count": counts[k]} for k, label, hours in PERIODS],
        "unknown": unknown,
    }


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
        exercises = conn.execute(
            "SELECT id, muscle, name FROM gym_exercises WHERE gym_id = ? AND archived = 0 ORDER BY position, id", (gym_id,)
        ).fetchall()
        sessions = _sessions(conn, "e.gym_id = ?", (gym_id,))
        stats = {
            r["muscle"]: r
            for r in conn.execute(
                "SELECT e.muscle, MAX(s.date) last, "
                "SUM(CASE WHEN s.date >= ? THEN (SELECT COUNT(*) FROM gym_sets WHERE session_id = s.id) ELSE 0 END) week_sets "
                "FROM gym_sessions s JOIN gym_exercises e ON e.id = s.exercise_id GROUP BY e.muscle",
                (monday.isoformat(),),
            )
        }
    muscles = []
    for key, label in MUSCLES:
        exs = []
        for e in (e for e in exercises if e["muscle"] == key):
            hist = sessions.get(e["id"], [])
            latest, prev = (hist + [None, None])[:2]
            delta = _top(latest) - _top(prev) if latest and prev and _top(latest) is not None and _top(prev) is not None else None
            trend = [
                {"date": h["date"], "kg": _top(h), **(score(h["sets"]) or {"score": None, "estimated": False})}
                for h in reversed(hist[:TREND_POINTS])
            ]
            smooth = iter(_smooth([t["score"] for t in trend if t["score"] is not None]))
            for t in trend:
                t["smooth"] = next(smooth) if t["score"] is not None else None
                t["score"] = round(t["score"], 1) if t["score"] is not None else None
            exs.append(
                {
                    "id": e["id"],
                    "name": e["name"],
                    "latest": latest,
                    "previous": prev,
                    "delta_kg": delta,
                    "sessions": len(hist),
                    "score": trend[-1]["score"] if trend else None,
                    "trend": trend,
                }
            )
        st = stats.get(key)
        last = st["last"] if st else None
        days = (today - date.fromisoformat(last)).days if last else None
        muscles.append(
            {
                "key": key,
                "label": label,
                "emoji": EMOJI[key],
                "exercises": exs,
                "last_trained": last,
                "days_since": days,
                "stale": bool(exs) and (days is None or days >= STALE_DAYS),
                "week_sets": (st["week_sets"] or 0) if st else 0,
            }
        )
    return {"gym": dict(gym), "muscles": muscles, "today": today.isoformat(), "stale_days": STALE_DAYS}


def history(ex_id: int) -> list[dict]:
    """
    Every saved session of an exercise, newest first.

    :param ex_id: Exercise id
    :return: List of {id, date, sets}
    """
    with db.connect() as conn:
        return _sessions(conn, "e.id = ?", (ex_id,)).get(ex_id, [])


def _score_at(hist: list[dict], day: date) -> float | None:
    """
    Score of the latest session on or before a day.

    :param hist: Scored sessions of one exercise, oldest first, each {date, score}
    :param day: Cut-off day
    :return: Score in kg, or None if there was no session yet
    """
    val = None
    for h in hist:
        if h["date"] > day.isoformat():
            break
        if h["score"] is not None:
            val = h["score"]
    return val


def _scored_exercises(where: str, params: tuple) -> dict[int, dict]:
    """
    Every matching exercise with its scored sessions.

    :param where: SQL condition on gym_exercises (alias e)
    :param params: Parameters for the condition
    :return: {exercise_id: {muscle, name, hist: [{date, score, estimated, sets}] oldest first}}
    """
    with db.connect() as conn:
        names = {r["id"]: r for r in conn.execute(f"SELECT e.id, e.muscle, e.name FROM gym_exercises e WHERE {where}", params)}
        sessions = _sessions(conn, where, params)
    return {i: {"muscle": names[i]["muscle"], "name": names[i]["name"], "hist": _scored(ss)} for i, ss in sessions.items()}


def progress(gym_id: int | None = None, weeks: int = PROGRESS_WEEKS) -> dict:
    """
    Did each muscle group get stronger over the last 1..`weeks` weeks?

    For every exercise, the current score (latest session's best estimated 1RM, see score()) is compared with
    the score as it stood N weeks ago; a muscle's change is the average over its exercises. Weekly sets cover the
    last `weeks` calendar weeks. Exercises without a session before the cut-off are left out of that column.

    :param gym_id: Only this gym's exercises, or None for every gym
    :param weeks: How many weeks back
    :return: {weeks: [labels], muscles: [{key, label, emoji, change: [% or None], improved: [[n, of]],
              weekly_sets: [n], best: {name, pct, from, to} or None}], overall: [% or None], noise_pct}
    """
    today = clock.today()
    monday = today - timedelta(days=today.weekday())
    week_starts = [monday - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    where = "e.archived = 0" + (" AND e.gym_id = ?" if gym_id is not None else "")
    params = (gym_id,) if gym_id is not None else ()
    by_ex = _scored_exercises(where, params)
    muscles, all_changes = [], [[] for _ in range(weeks)]
    for key, label in MUSCLES:
        exs = [e for e in by_ex.values() if e["muscle"] == key]
        change, improved, best = [], [], None
        for n in range(1, weeks + 1):
            pcts = []
            for e in exs:
                now, then = _score_at(e["hist"], today), _score_at(e["hist"], today - timedelta(weeks=n))
                if now is not None and then:
                    pct = (now - then) / then * 100
                    pcts.append(pct)
                    if n == weeks and (best is None or pct > best["pct"]):
                        best = {"name": e["name"], "pct": round(pct, 1), "from": round(then, 1), "to": round(now, 1)}
            change.append(round(sum(pcts) / len(pcts), 1) if pcts else None)
            improved.append([sum(p > 0 for p in pcts), len(pcts)])
            all_changes[n - 1] += pcts
        weekly = [
            sum(h["sets"] for e in exs for h in e["hist"] if ws.isoformat() <= h["date"] < (ws + timedelta(days=7)).isoformat())
            for ws in week_starts
        ]
        muscles.append(
            {
                "key": key,
                "label": label,
                "emoji": EMOJI[key],
                "change": change,
                "improved": improved,
                "weekly_sets": weekly,
                "best": best,
            }
        )
    return {
        "weeks": [f"{n} wk" if n == 1 else f"{n} wks" for n in range(1, weeks + 1)],
        "week_starts": [w.isoformat() for w in week_starts],
        "muscles": muscles,
        "overall": [round(sum(c) / len(c), 1) if c else None for c in all_changes],
        "noise_pct": NOISE_PCT,
    }


def home_summary() -> dict:
    """
    Gym numbers for the Home page: this week, visits, last workout, stale muscles and 4-week progress (all gyms).

    :return: Dictionary for the Home gym card
    """
    today = clock.today()
    monday = today - timedelta(days=today.weekday())
    with db.connect() as conn:
        week = conn.execute(
            "SELECT COUNT(DISTINCT s.date) days, COUNT(st.idx) sets FROM gym_sessions s "
            "JOIN gym_sets st ON st.session_id = s.id WHERE s.date >= ?",
            (monday.isoformat(),),
        ).fetchone()
        last = conn.execute("SELECT MAX(date) d FROM gym_sessions").fetchone()["d"]
        has_exercises = conn.execute("SELECT 1 FROM gym_exercises WHERE archived = 0 LIMIT 1").fetchone() is not None
    prog = progress()
    stale = []
    for m in prog["muscles"]:
        if not any(m["weekly_sets"][-2:]) and (m["best"] or any(m["weekly_sets"])):
            stale.append(f"{m['emoji']} {m['label']}")
    return {
        "week_days": week["days"],
        "week_sets": week["sets"],
        "last_workout": last,
        "days_since": (today - date.fromisoformat(last)).days if last else None,
        "has_exercises": has_exercises,
        "progress": prog,
        "visits": visits(),
        "stale": stale,
    }
