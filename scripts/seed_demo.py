"""Create a demo database with synthetic gym and expense data, for trying the UI without touching real data.

Usage:
    uv run python scripts/seed_demo.py [--data-dir demo-data] [--seed 7]
    GAPA_DATA_DIR=demo-data uv run uvicorn gapa.app:app --port 8799

The data is generated from a fixed random seed, so the same command always produces the same database
(relative to today's date). The target folder is wiped first; the real `data/` folder is refused.
"""

import argparse
import os
import random
import shutil
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (muscle, exercise, start kg, kg step, reps) -- step 0 means a bodyweight exercise tracked by reps
EXERCISES = [
    ("chest", "Chest Press", 40, 2.5, 10),
    ("chest", "Incline Dumbbell Press", 16, 2, 10),
    ("chest", "Pec Fly", 35, 2.5, 12),
    ("shoulders", "Shoulder Press", 25, 2.5, 10),
    ("shoulders", "Lateral Raise", 8, 1, 12),
    ("triceps", "Triceps Pushdown", 20, 2.5, 12),
    ("triceps", "Dips Machine", 45, 5, 10),
    ("back", "Lat Pulldown", 45, 2.5, 10),
    ("back", "Seated Row", 40, 2.5, 10),
    ("back", "Back Extension", 0, 0, 15),
    ("biceps", "Biceps Curl Machine", 20, 2.5, 10),
    ("biceps", "Hammer Curl", 10, 1, 10),
    ("legs", "Leg Press", 100, 10, 10),
    ("legs", "Leg Extension", 40, 5, 12),
    ("legs", "Leg Curl", 35, 2.5, 12),
    ("abs", "Ab Crunch Machine", 30, 5, 15),
    ("abs", "Hanging Leg Raise", 0, 0, 12),
]
SPLIT = {0: ["chest", "shoulders", "triceps"], 2: ["back", "biceps"], 4: ["legs", "abs"]}  # Mon / Wed / Fri
TREND = {"chest": 1.0, "shoulders": 0.8, "triceps": 0.9, "back": 1.0, "biceps": -0.4, "legs": 0.7, "abs": 0.5}
WEEKS = 8
SKIP_LEGS_DAYS = 16  # legs not trained lately, to show the "not trained in 2 weeks" hint

EXPENSES = {  # category name -> (times per week, min €, max €, notes)
    "Super Market": (3, 8, 55, ["weekly shop", "fruit", "AB Vasilopoulos", "Lidl", None]),
    "Entertainment": (2, 4, 35, ["coffee with friends", "cinema", "drinks", "concert", None]),
    "Transport": (2, 1.2, 30, ["metro card", "bus ticket", "taxi", None]),
    "Delivery": (1.5, 7, 28, ["pizza", "souvlaki", "brunch at home", "coffee"]),
    "Other Expenses": (0.4, 5, 60, ["phone case", "haircut", "gift", "pharmacy"]),
}


def main() -> None:
    """
    Wipe the target folder and fill a fresh GAPA database with demo data.

    :return: None
    """
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default=str(ROOT / "demo-data"))
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    target = Path(args.data_dir).resolve()
    if target == (ROOT / "data").resolve():
        sys.exit("Refusing to overwrite the real data folder.")
    shutil.rmtree(target, ignore_errors=True)
    os.environ["GAPA_DATA_DIR"] = str(target)  # must be set before gapa is imported

    from gapa import checkin, clock, db, expenses, gym

    rnd = random.Random(args.seed)
    today = clock.today()
    offset = clock.now().isoformat(timespec="seconds")[-6:]  # +02:00 / +03:00

    # ---- gym: two gyms, 8 weeks of a push / pull / legs split with gradual progress ----
    gym.ensure_default_gym()
    gym.create_gym("Holiday gym")
    main_gym = gym.list_gyms()[0]["id"]
    ids = {}
    for muscle, name, *_ in EXERCISES:
        ids[name] = gym.add_exercise(gym.ExerciseIn(gym_id=main_gym, muscle=muscle, name=name))["id"]
    monday = today - timedelta(days=today.weekday()) - timedelta(weeks=WEEKS - 1)
    sessions = sets = 0
    with db.connect() as conn:
        for w in range(WEEKS):
            for dow, muscles in SPLIT.items():
                day = monday + timedelta(weeks=w, days=dow + rnd.choice([0, 0, 0, 1]))
                if day > today or rnd.random() < 0.08:  # the future, or a missed workout
                    continue
                # when the workout happened: mostly evenings, sometimes mornings; one in ten entered the next day
                start_min = rnd.choice([8 * 60, 9 * 60 + 30, 13 * 60, 18 * 60, 19 * 60, 20 * 60 + 15, 21 * 60, 21 * 60 + 30])
                saved_day = day + timedelta(days=1) if rnd.random() < 0.1 else day
                for muscle, name, start, step, reps in EXERCISES:
                    if muscle not in muscles or (muscle == "legs" and (today - day).days < SKIP_LEGS_DAYS):
                        continue
                    level = max(0.0, (3 if TREND[muscle] < 0 else 0) + w * TREND[muscle] / 2 + rnd.uniform(-0.6, 0.6))
                    kg = round((start + step * round(level)) / (step or 1)) * (step or 1) if step else 0
                    n_reps = reps + (round(level * 2) if not step else rnd.choice([-1, 0, 0, 1]))
                    start_min += rnd.randint(6, 12)
                    saved_at = f"{saved_day.isoformat()}T{start_min // 60:02d}:{start_min % 60:02d}:00{offset}"
                    cur = conn.execute(
                        "INSERT INTO gym_sessions (exercise_id, date, created_at) VALUES (?, ?, ?)",
                        (ids[name], day.isoformat(), saved_at),
                    )
                    n_sets = rnd.choice([3, 3, 3, 4])
                    for i in range(1, n_sets + 1):
                        drop = step if (i == n_sets and step and rnd.random() < 0.3) else 0
                        conn.execute(
                            "INSERT INTO gym_sets (session_id, idx, kg, reps) VALUES (?, ?, ?, ?)",
                            (cur.lastrowid, i, max(0, kg - drop), max(1, n_reps - (i > 2))),
                        )
                    sessions += 1
                    sets += n_sets

        # ---- phases: a cut for the first half, then a bulk ----
        for d, phase in ((monday, "cut"), (monday + timedelta(weeks=WEEKS // 2), "bulk")):
            conn.execute(
                "INSERT INTO gym_phases (date, phase, created_at) VALUES (?, ?, ?)",
                (d.isoformat(), phase, f"{d}T09:00:00{offset}"),
            )

    # ---- weekly check-ins with body weight: down during the cut, up during the bulk ----
    weight = 80.0
    for w in range(WEEKS):
        week_monday = monday + timedelta(weeks=w)
        if week_monday + timedelta(days=4) > today:  # this week's check-in isn't due yet
            break
        weight += rnd.uniform(-0.7, -0.2) if w < WEEKS // 2 else rnd.uniform(0.1, 0.5)
        checkin.save_checkin(
            checkin.CheckinIn(
                week_id=clock.week_id(week_monday),
                **{k: rnd.randint(5, 9) for k in ("stress_free", "happy", "physical", "social", "unexpected")},
                weight_kg=round(weight, 1),
                times_out=rnd.randint(0, 4),
                psychologist=rnd.random() < 0.5,
                dnd=rnd.random() < 0.3,
                toastmasters=rnd.random() < 0.5,
            )
        )

    # ---- expenses: about 10 weeks of everyday spending, plus two monthly budgets ----
    cats = {c["name"]: c for c in expenses.categories()}
    for name, budget in (("Super Market", 300), ("Delivery", 80)):
        c = cats[name]
        expenses.update_category(
            c["id"],
            expenses.CategoryIn(
                name=c["name"], description=c["description"], emoji=c["emoji"], color=c["color"], budget_cents=budget * 100
            ),
        )
    start = (today.replace(day=1) - timedelta(days=1)).replace(day=1) - timedelta(days=10)
    n_exp = 0
    day = start
    while day <= today:
        for name, (per_week, lo, hi, notes) in EXPENSES.items():
            chance = per_week / 7 * (1.4 if day.weekday() >= 4 and name in ("Entertainment", "Delivery") else 1)
            while chance > 0:
                if rnd.random() < min(chance, 1):
                    expenses.add(
                        expenses.ExpenseIn(
                            date=day,
                            amount_cents=round(rnd.uniform(lo, hi) * 100),
                            category_id=cats[name]["id"],
                            note=rnd.choice(notes),
                        )
                    )
                    n_exp += 1
                chance -= 1
        day += timedelta(days=1)

    print(f"Demo data in {target}: {sessions} gym sessions ({sets} sets), {n_exp} expenses.")
    print(f"Run: GAPA_DATA_DIR={target} uv run uvicorn gapa.app:app --port 8799")


if __name__ == "__main__":
    main()
