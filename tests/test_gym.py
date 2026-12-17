"""Gym: gyms, exercises, sessions that never overwrite, 'last time' deltas, progress over 1-4 weeks and the Home card."""

from gapa import db

TODAY = "2026-12-16"  # a Wednesday (see conftest)


def setup_gym(client) -> int:
    """
    The default gym's id (created on first use).

    :param client: Test client
    :return: Gym id
    """
    return client.get("/api/gym").json()["gyms"][0]["id"]


def exercise(client, gym_id: int, muscle: str, name: str) -> int:
    """
    Add an exercise.

    :param client: Test client
    :param gym_id: Gym id
    :param muscle: Muscle key
    :param name: Exercise name
    :return: Exercise id
    """
    r = client.post("/api/gym/exercises", json={"gym_id": gym_id, "muscle": muscle, "name": name})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def save(client, ex_id: int, kgs: list[float], date: str | None = None, reps: int | None = 10) -> dict:
    """
    Save a session as the 'Save session' button does.

    :param client: Test client
    :param ex_id: Exercise id
    :param kgs: Weight per set
    :param date: ISO date, defaults to today
    :param reps: Reps for every set
    :return: Response JSON
    """
    body = {"sets": [{"kg": k, "reps": reps} for k in kgs]}
    if date:
        body["date"] = date
    r = client.post(f"/api/gym/exercises/{ex_id}/sessions", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def section(view: dict, muscle: str) -> dict:
    """
    One muscle section of the gym page.

    :param view: /api/gym/gyms/{id} response
    :param muscle: Muscle key
    :return: Section
    """
    return next(m for m in view["muscles"] if m["key"] == muscle)


def test_first_gym_and_sections(client):
    gyms = client.get("/api/gym").json()["gyms"]
    assert [g["name"] for g in gyms] == ["Alter-Life-Ampelokipi-Athens"]
    view = client.get(f"/api/gym/gyms/{gyms[0]['id']}").json()
    assert [(m["key"], m["emoji"]) for m in view["muscles"]] == [
        ("chest", "🏋️"),
        ("shoulders", "🤸"),
        ("triceps", "🔱"),
        ("back", "🐢"),
        ("biceps", "💪"),
        ("legs", "🦵"),
        ("abs", "🍫"),
    ]


def test_saving_twice_keeps_both_sessions_and_shows_the_change(client):
    g = setup_gym(client)
    ex = exercise(client, g, "chest", "Chest Press")
    save(client, ex, [40, 40, 37.5], "2026-12-09")
    save(client, ex, [42.5, 40], TODAY)
    save(client, ex, [42.5, 42.5], TODAY)  # same day again: still a new entry
    hist = client.get(f"/api/gym/exercises/{ex}/sessions").json()
    assert len(hist) == 3 and hist[0]["sets"] == [{"kg": 42.5, "reps": 10}, {"kg": 42.5, "reps": 10}]
    card = section(client.get(f"/api/gym/gyms/{g}").json(), "chest")["exercises"][0]
    assert card["sessions"] == 3
    assert card["delta_kg"] == 0  # 42.5 vs 42.5 (the two latest)
    client.delete(f"/api/gym/sessions/{hist[0]['id']}")
    card = section(client.get(f"/api/gym/gyms/{g}").json(), "chest")["exercises"][0]
    assert card["delta_kg"] == 2.5  # 42.5 vs 40 -> "(+2.5)"
    assert [t["kg"] for t in card["trend"]] == [40, 42.5]
    assert [t["score"] for t in card["trend"]] == [53.3, 56.7] and card["score"] == 56.7
    assert [t["smooth"] for t in card["trend"]] == [53.3, 54.3]  # 0.3 x 56.67 + 0.7 x 53.33


def test_reps_are_optional_and_bad_sets_rejected(client):
    g = setup_gym(client)
    ex = exercise(client, g, "abs", "Crunch")
    assert client.post(f"/api/gym/exercises/{ex}/sessions", json={"sets": [{"kg": 0}]}).status_code == 200
    for bad in ({"sets": []}, {"sets": [{"kg": -1}]}, {"sets": [{"kg": 10, "reps": -2}]}, {"sets": [{"kg": 1}] * 21}):
        assert client.post(f"/api/gym/exercises/{ex}/sessions", json=bad).status_code == 422
    assert client.post("/api/gym/exercises/9999/sessions", json={"sets": [{"kg": 1}]}).status_code == 404
    assert client.post("/api/gym/exercises", json={"gym_id": g, "muscle": "neck", "name": "x"}).status_code == 422


def test_week_sets_and_stale_hint(client):
    g = setup_gym(client)
    chest = exercise(client, g, "chest", "Chest Press")
    legs = exercise(client, g, "legs", "Leg Press")
    exercise(client, g, "back", "Row")  # never trained
    save(client, chest, [40, 40, 40], "2026-12-14")  # this week's Monday
    save(client, chest, [40, 40], "2026-12-13")  # last Sunday: not this week
    save(client, legs, [100], "2026-12-01")  # 15 days ago
    view = client.get(f"/api/gym/gyms/{g}").json()
    assert section(view, "chest")["week_sets"] == 3
    assert section(view, "chest")["stale"] is False
    assert section(view, "legs")["stale"] is True and section(view, "legs")["days_since"] == 15
    assert section(view, "back")["stale"] is True and section(view, "back")["days_since"] is None
    assert section(view, "biceps")["stale"] is False  # no exercises: no nagging


def test_progress_per_muscle_over_one_to_four_weeks(client):
    g = setup_gym(client)
    press = exercise(client, g, "chest", "Chest Press")
    fly = exercise(client, g, "chest", "Pec Fly")
    curl = exercise(client, g, "biceps", "Curl")
    # Chest Press: 40 -> 44 kg over four weeks; Pec Fly: 50 kg flat but only started 2 weeks ago
    for date, kg in (("2026-11-17", 40), ("2026-11-24", 41), ("2026-12-01", 42), ("2026-12-08", 43), (TODAY, 44)):
        save(client, press, [kg, kg - 2.5], date)
    for date in ("2026-12-02", "2026-12-09", TODAY):
        save(client, fly, [50], date)
    for date, kg in (("2026-11-18", 20), (TODAY, 18)):  # biceps went down
        save(client, curl, [kg], date)
    p = client.get(f"/api/gym/progress?gym_id={g}").json()
    chest = next(m for m in p["muscles"] if m["key"] == "chest")
    biceps = next(m for m in p["muscles"] if m["key"] == "biceps")
    # 1 week ago (9 Dec): press 43 -> 44 = +2.33%, fly 50 -> 50 = 0%  => avg 1.2 (rounded)
    assert chest["change"][0] == round((100 / 43 + 0) / 2, 1)
    assert chest["improved"][0] == [1, 2]
    # 4 weeks ago (18 Nov): only the press existed (40 -> 44 = +10%)
    assert chest["change"][3] == 10.0 and chest["improved"][3] == [1, 1]
    # all sets are 10 reps, so the scores are kg x 36/27 (Brzycki) and the % change is the same as in kg
    assert chest["best"] == {"name": "Chest Press", "pct": 10.0, "from": 53.3, "to": 58.7}
    assert biceps["change"] == [-10.0] * 4  # every cut-off still sees the 20 kg session of 18 Nov
    # weekly sets, oldest week first: weeks starting 23 Nov, 30 Nov, 7 Dec, 14 Dec
    assert p["week_starts"] == ["2026-11-23", "2026-11-30", "2026-12-07", "2026-12-14"]
    assert chest["weekly_sets"] == [2, 3, 3, 3]
    assert next(m for m in p["muscles"] if m["key"] == "legs")["change"] == [None] * 4


def test_home_card_agrees_with_the_gym_page(client):
    g = setup_gym(client)
    other = client.post("/api/gym/gyms", json={"name": "Holiday gym"}).json()["id"]
    a = exercise(client, g, "chest", "Chest Press")
    b = exercise(client, other, "chest", "Bench")
    save(client, a, [40, 40], "2026-12-14")
    save(client, b, [60, 60, 60], "2026-12-15")  # another gym counts on Home too
    home = client.get("/api/today").json()["gym"]
    assert home["week_sets"] == 5 and home["week_days"] == 2
    assert home["last_workout"] == "2026-12-15" and home["days_since"] == 1
    assert section(client.get(f"/api/gym/gyms/{g}").json(), "chest")["week_sets"] == 5  # weekly sets: all gyms


def test_copy_exercises_between_gyms_skips_duplicates(client):
    g = setup_gym(client)
    exercise(client, g, "chest", "Chest Press")
    exercise(client, g, "legs", "Leg Press")
    other = client.post("/api/gym/gyms", json={"name": "Other"}).json()["id"]
    exercise(client, other, "chest", "chest press")
    assert client.post(f"/api/gym/gyms/{other}/copy-from/{g}").json() == {"added": 1}
    assert client.post(f"/api/gym/gyms/{other}/copy-from/{g}").json() == {"added": 0}


def test_removing_an_exercise_keeps_its_history(client):
    g = setup_gym(client)
    ex = exercise(client, g, "chest", "Chest Press")
    save(client, ex, [40])
    client.delete(f"/api/gym/exercises/{ex}")
    assert section(client.get(f"/api/gym/gyms/{g}").json(), "chest")["exercises"] == []
    assert len(client.get(f"/api/gym/exercises/{ex}/sessions").json()) == 1


def test_deleting_a_gym_removes_everything_of_it(client):
    g = setup_gym(client)
    other = client.post("/api/gym/gyms", json={"name": "Other"}).json()["id"]
    ex = exercise(client, other, "chest", "Bench")
    save(client, ex, [60, 60])
    keep = exercise(client, g, "chest", "Chest Press")
    save(client, keep, [40])
    assert client.delete(f"/api/gym/gyms/{other}").status_code == 200
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM gym_sessions").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM gym_sets").fetchone()[0] == 1
    assert client.get(f"/api/gym/gyms/{other}").status_code == 404


def test_phase_history(client, monkeypatch):
    from datetime import datetime

    from conftest import set_now

    from gapa import clock

    assert client.get("/api/gym/phase").json()["current"] is None
    assert client.put("/api/gym/phase", json={"phase": "fat"}).status_code == 422

    p = client.put("/api/gym/phase", json={"phase": "bulk"}).json()
    assert p["current"] == {"phase": "bulk", "since": TODAY}
    p = client.put("/api/gym/phase", json={"phase": "cut"}).json()  # same day: replaces, no new row
    assert p["history"] == [{"phase": "cut", "since": TODAY}]

    set_now(monkeypatch, datetime(2027, 2, 1, 9, 0, tzinfo=clock.TZ))
    assert client.put("/api/gym/phase", json={"phase": "cut"}).json()["history"] == [{"phase": "cut", "since": TODAY}]
    client.put("/api/gym/phase", json={"phase": "maintain"})
    p = client.get("/api/gym/phase").json()
    assert p["current"] == {"phase": "maintain", "since": "2027-02-01"}
    assert [h["phase"] for h in p["history"]] == ["maintain", "cut"]

    p = client.put("/api/gym/phase", json={"phase": "cut"}).json()  # changed back the same day: as if never changed
    assert p["history"] == [{"phase": "cut", "since": TODAY}]


def test_estimated_1rm_per_set_and_session():
    from gapa.gym import e1rm, score

    assert e1rm(100, 1) == 100
    assert round(e1rm(100, 5), 1) == 112.5  # Brzycki: 100 x 36 / 32
    assert round(e1rm(100, 10), 2) == round(e1rm(100, 10.0), 2) == 133.33  # Brzycki and Epley agree at 10
    assert e1rm(100, 12) == 140 and e1rm(100, 20) == 140  # Epley, capped at 12 reps
    assert e1rm(100, None) is None and e1rm(100, 0) is None and e1rm(0, 10) is None
    # more reps with a little less weight counts as stronger: 80 x 8 beats 85 x 5
    assert score([{"kg": 85, "reps": 5}])["score"] < score([{"kg": 80, "reps": 8}])["score"]
    assert score([{"kg": 85, "reps": 5}, {"kg": 80, "reps": 8}])["score"] == score([{"kg": 80, "reps": 8}])["score"]
    assert score([{"kg": 50, "reps": None}, {"kg": 55, "reps": None}]) == {"score": 55, "estimated": False}
    assert score([{"kg": 0, "reps": 15}]) is None  # bodyweight: no score
    assert score([]) is None


def test_reps_count_in_progress_not_only_weight(client):
    g = setup_gym(client)
    ex = exercise(client, g, "chest", "Chest Press")
    save(client, ex, [60], "2026-12-02", reps=6)
    save(client, ex, [60], TODAY, reps=9)  # same weight, three more reps
    p = client.get(f"/api/gym/progress?gym_id={g}").json()
    chest = next(m for m in p["muscles"] if m["key"] == "chest")
    assert chest["change"][1] == round((36 / 28 - 36 / 31) / (36 / 31) * 100, 1)  # +10.7%


def test_bodyweight_sets_still_count_as_weekly_sets(client):
    g = setup_gym(client)
    ex = exercise(client, g, "abs", "Leg Raise")
    save(client, ex, [0, 0, 0], TODAY, reps=12)
    abs_ = next(m for m in client.get(f"/api/gym/progress?gym_id={g}").json()["muscles"] if m["key"] == "abs")
    assert abs_["weekly_sets"][-1] == 3 and abs_["change"] == [None] * 4


def add_session_at(ex_id: int, day: str, saved_at: str) -> None:
    """
    Store a session with a chosen save time, as if it was saved then.

    :param ex_id: Exercise id
    :param day: Session date
    :param saved_at: ISO time it was saved
    :return: None
    """
    with db.connect() as conn:
        cur = conn.execute("INSERT INTO gym_sessions (exercise_id, date, created_at) VALUES (?, ?, ?)", (ex_id, day, saved_at))
        conn.execute("INSERT INTO gym_sets (session_id, idx, kg, reps) VALUES (?, 1, 50, 10)", (cur.lastrowid,))


def test_visits_per_week_and_part_of_day(client):
    g = setup_gym(client)
    a = exercise(client, g, "chest", "Chest Press")
    b = exercise(client, g, "back", "Row")
    assert client.get("/api/gym/visits").json()["avg_per_week"] is None
    add_session_at(a, "2026-11-30", "2026-11-30T08:10:00+02:00")  # Mon: morning
    add_session_at(a, "2026-12-02", "2026-12-02T11:50:00+02:00")  # Wed: started in the morning...
    add_session_at(b, "2026-12-02", "2026-12-02T12:20:00+02:00")  # ...but the last save counts: midday
    add_session_at(a, "2026-12-08", "2026-12-08T20:00:00+02:00")  # night from 20:00
    add_session_at(a, "2026-12-10", "2026-12-10T23:30:00+02:00")  # night
    add_session_at(a, "2026-12-11", "2026-12-14T10:00:00+02:00")  # entered days later: time unknown
    add_session_at(a, "2026-12-14", "2026-12-14T06:45:00+02:00")  # before 07:00: night (a very late one)
    add_session_at(a, TODAY, "2026-12-16T18:00:00+02:00")  # midday, this week
    v = client.get("/api/gym/visits").json()
    assert v["total"] == 7 and v["this_week"] == 2
    assert v["weeks"] == 2 and v["avg_per_week"] == 2.5  # 5 visits in the two complete weeks before this one
    assert {p["key"]: p["count"] for p in v["periods"]} == {"morning": 1, "midday": 2, "night": 3}
    assert v["unknown"] == 1
    assert client.get("/api/today").json()["gym"]["visits"] == v


def test_phase_summary_strength_and_body_weight(client, monkeypatch):
    from datetime import datetime

    from conftest import set_now

    from gapa import clock

    g = setup_gym(client)
    press = exercise(client, g, "chest", "Chest Press")
    row = exercise(client, g, "back", "Row")
    assert client.get("/api/gym/phases").json() == []
    set_now(monkeypatch, datetime(2026, 10, 1, 9, 0, tzinfo=clock.TZ))
    client.put("/api/gym/phase", json={"phase": "bulk"})
    set_now(monkeypatch, datetime(2026, 11, 16, 9, 0, tzinfo=clock.TZ))
    client.put("/api/gym/phase", json={"phase": "cut"})
    set_now(monkeypatch, datetime(2026, 12, 16, 19, 0, tzinfo=clock.TZ))
    # bulk (1 Oct - 15 Nov): press 50 -> 60 kg, first and last three sessions decide (the odd 30 kg day doesn't)
    for day, kg in (
        ("2026-10-02", 50),
        ("2026-10-09", 30),
        ("2026-10-16", 50),
        ("2026-10-23", 55),
        ("2026-11-06", 60),
        ("2026-11-13", 60),
    ):
        save(client, press, [kg], day)
    save(client, row, [40], "2026-10-05")  # one session in the phase: left out
    # cut (16 Nov - today): press flat at 60
    for day in ("2026-11-20", "2026-12-04", "2026-12-15"):
        save(client, press, [60], day)
    for week, kg in (("2026-W40", 75.0), ("2026-W46", 78.0), ("2026-W47", 78.0), ("2026-W51", 76.0)):
        with db.connect() as conn:
            conn.execute("INSERT INTO weekly_checkin (week_id, weight_kg, submitted_at) VALUES (?, ?, ?)", (week, kg, "x"))
    cut, bulk = client.get("/api/gym/phases").json()
    assert (bulk["phase"], bulk["since"], bulk["until"], cut["until"]) == ("bulk", "2026-10-01", "2026-11-15", None)
    assert [x["name"] for x in bulk["exercises"]] == ["Chest Press"]
    assert bulk["strength_pct"] == 20.0 and bulk["verdict"] == "up"  # median 50 -> median 60
    assert (bulk["weight_from"], bulk["weight_to"], bulk["weight_pct"]) == (75.0, 78.0, 4.0)
    assert bulk["relative_pct"] == round((1.2 / 1.04 - 1) * 100, 1)
    assert cut["strength_pct"] == 0.0 and cut["verdict"] == "steady"
    assert (cut["weight_from"], cut["weight_to"]) == (78.0, 76.0)  # week 47 overlaps the cut's first days
    assert cut["relative_pct"] > 0  # same lifts at a lower body weight


def test_reading_gym_numbers_never_changes_the_database(client):
    g = setup_gym(client)
    ex = exercise(client, g, "chest", "Chest Press")
    save(client, ex, [40, 40], "2026-12-09")
    save(client, ex, [42.5], TODAY)
    client.put("/api/gym/phase", json={"phase": "bulk"})
    client.get("/api/today")  # the first Home visit creates the default expense categories (not a gym thing)

    def snapshot() -> dict:
        with db.connect() as conn:
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}

    before = snapshot()
    for url in (
        "/api/gym",
        f"/api/gym/gyms/{g}",
        "/api/gym/progress",
        f"/api/gym/progress?gym_id={g}",
        "/api/gym/visits",
        "/api/gym/phases",
        "/api/gym/phase",
        f"/api/gym/exercises/{ex}/sessions",
        "/api/today",
    ):
        assert client.get(url).status_code == 200, url
    after = snapshot()
    assert {t: [tuple(r) for r in rows] for t, rows in after.items() if t != "kv"} == {
        t: [tuple(r) for r in rows] for t, rows in before.items() if t != "kv"
    }
