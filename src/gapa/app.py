"""Local web app served at http://127.0.0.1:8765."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from gapa import appointments, ccusage, checkin, clock, db, digest, expenses, fx, gym, llm, settings, today, usage
from gapa.appointments import AppointmentIn
from gapa.checkin import CheckinIn, DiaryIn

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    """
    Make sure the database exists when the server starts.

    :param _: The FastAPI app (unused)
    :return: Async context manager
    """
    db.connect().close()
    yield


app = FastAPI(title="GAPA", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/health")
def health() -> dict:
    """
    Simple liveness check.

    :return: Status dictionary
    """
    return {"ok": True}


@app.get("/")
def home() -> FileResponse:
    """
    Today (home) page.

    :return: The Today HTML file
    """
    return FileResponse(STATIC / "today.html")


@app.get("/calendar")
def calendar_page() -> FileResponse:
    """
    Calendar page.

    :return: The calendar HTML file
    """
    return FileResponse(STATIC / "calendar.html")


@app.get("/api/status")
def status() -> dict:
    """
    Small status info shown in the sidebar.

    :return: Dictionary with key expiry date and estimated API credit
    """
    return {"api_key_expires": settings.load()["api_key_expires"], "credit": llm.credit_status()}


@app.get("/api/today")
def today_data() -> dict:
    """
    Everything the Today page shows.

    :return: Today summary
    """
    ccusage.import_logs()
    return today.summary()


@app.get("/api/appointments")
def list_appointments(start: str, end: str) -> list[dict]:
    """
    Appointments in a date range (FullCalendar event feed).

    :param start: Range start (ISO)
    :param end: Range end (ISO)
    :return: List of events
    """
    return appointments.list_between(start, end)


@app.post("/api/appointments")
def create_appointment(a: AppointmentIn) -> dict:
    """
    Create an appointment.

    :param a: Appointment data
    :return: Created event
    """
    return appointments.create(a)


@app.put("/api/appointments/{appt_id}")
def update_appointment(appt_id: int, a: AppointmentIn) -> dict:
    """
    Update an appointment.

    :param appt_id: Appointment id
    :param a: New appointment data
    :return: Updated event
    """
    ev = appointments.update(appt_id, a)
    if ev is None:
        raise HTTPException(404, "Appointment not found")
    return ev


@app.delete("/api/appointments/{appt_id}")
def delete_appointment(appt_id: int) -> dict:
    """
    Delete an appointment.

    :param appt_id: Appointment id
    :return: Status dictionary
    """
    if not appointments.delete(appt_id):
        raise HTTPException(404, "Appointment not found")
    return {"ok": True}


# ---------------- Weekly check-in & diary ----------------

@app.get("/checkin")
def checkin_page() -> FileResponse:
    """
    Weekly check-in page.

    :return: The check-in HTML file
    """
    return FileResponse(STATIC / "checkin.html")


@app.get("/api/checkin")
def checkin_state(week_id: str | None = None) -> dict:
    """
    Everything the check-in page needs for one week.

    :param week_id: Week to load, defaults to the week a check-in today would be about
    :return: Week info, saved answers, diary entries, known locations, recent history
    """
    week = week_id or checkin.target_week()
    history = checkin.list_checkins()
    return {
        "week_id": week, "week_range": checkin.week_range(week),
        "answers": checkin.get_checkin(week), "diary": checkin.get_diary(week),
        "locations": checkin.known_locations(),
        "last_location": history[0]["main_location"] if history else None,
        "history": history,
    }


@app.post("/api/checkin")
def checkin_save(c: CheckinIn) -> dict:
    """
    Save (or overwrite) a week's check-in.

    :param c: Check-in answers
    :return: Status dictionary
    """
    checkin.save_checkin(c)
    return {"ok": True}


@app.post("/api/checkin/{week_id}/snooze")
def checkin_snooze(week_id: str) -> dict:
    """
    Ask again on Monday instead.

    :param week_id: Week id
    :return: Status dictionary
    """
    checkin.snooze(week_id)
    return {"ok": True}


@app.post("/api/checkin/{week_id}/skip")
def checkin_skip(week_id: str) -> dict:
    """
    Do not ask about this week again.

    :param week_id: Week id
    :return: Status dictionary
    """
    checkin.skip(week_id)
    return {"ok": True}


@app.post("/api/diary")
def diary_add(d: DiaryIn) -> dict:
    """
    Save a diary entry.

    :param d: Diary entry
    :return: Status dictionary
    """
    checkin.add_diary(d)
    return {"ok": True}


@app.get("/api/checkins.csv", response_class=PlainTextResponse)
def checkins_export() -> PlainTextResponse:
    """
    All check-ins as a downloadable CSV file.

    :return: CSV response
    """
    return PlainTextResponse(checkin.checkins_csv(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=gapa_checkins.csv"})


# ---------------- Usage dashboard ----------------

@app.get("/usage")
def usage_page() -> FileResponse:
    """
    Usage dashboard page.

    :return: The usage HTML file
    """
    return FileResponse(STATIC / "usage.html")


@app.get("/api/usage")
def usage_data(kind: str = "week", anchor: str | None = None, currency: str = "EUR", source: str = "all") -> dict:
    """
    Usage summary for a period (imports the latest Claude Code logs first).

    :param kind: 'day', 'week' or 'month'
    :param anchor: Any ISO date inside the period, defaults to today
    :param currency: 'EUR' or 'USD'
    :param source: 'all', 'gapa' or 'claude_code'
    :return: Usage summary
    """
    if kind not in ("day", "week", "month") or currency not in ("EUR", "USD") \
            or source not in ("all", "gapa", "claude_code"):
        raise HTTPException(400, "Invalid filter")
    ccusage.import_logs()
    fx.refresh()
    from datetime import date
    return usage.summary(kind, date.fromisoformat(anchor) if anchor else clock.today(), currency, source)


# ---------------- AI digest ----------------

@app.get("/digest")
def digest_page() -> FileResponse:
    """
    AI digest page.

    :return: The digest HTML file
    """
    return FileResponse(STATIC / "digest.html")


@app.get("/api/digest")
def digest_data(week_id: str | None = None) -> dict:
    """
    A digest (latest by default), the list of available weeks, and the full glossary.

    :param week_id: Week to show
    :return: Dictionary with digest, weeks and glossary
    """
    weeks = digest.weeks()
    week = week_id or (weeks[0] if weeks else None)
    return {"digest": digest.get(week) if week else None, "weeks": weeks, "glossary": digest.full_glossary()}


# ---------------- Gym tracker ----------------

@app.get("/gym")
def gym_page() -> FileResponse:
    """
    Gym tracker page.

    :return: The gym HTML file
    """
    return FileResponse(STATIC / "gym.html")


@app.get("/api/gym")
def gym_list() -> dict:
    """
    All gyms (the first one is created on first use).

    :return: Dictionary with the gym list
    """
    return {"gyms": gym.list_gyms()}


@app.post("/api/gym/gyms")
def gym_create(g: gym.NameIn) -> dict:
    """
    Add a gym.

    :param g: Gym name
    :return: The new gym
    """
    return gym.create_gym(g.name)


@app.put("/api/gym/gyms/{gym_id}")
def gym_rename(gym_id: int, g: gym.NameIn) -> dict:
    """
    Rename a gym.

    :param gym_id: Gym id
    :param g: New name
    :return: Status dictionary
    """
    if not gym.rename_gym(gym_id, g.name):
        raise HTTPException(404, "Gym not found")
    return {"ok": True}


@app.delete("/api/gym/gyms/{gym_id}")
def gym_delete(gym_id: int) -> dict:
    """
    Delete a gym with its exercises and history.

    :param gym_id: Gym id
    :return: Status dictionary
    """
    if not gym.delete_gym(gym_id):
        raise HTTPException(404, "Gym not found")
    return {"ok": True}


@app.post("/api/gym/gyms/{gym_id}/copy-from/{src_id}")
def gym_copy(gym_id: int, src_id: int) -> dict:
    """
    Copy another gym's exercise list into this gym.

    :param gym_id: Gym receiving the exercises
    :param src_id: Gym to copy from
    :return: Number of exercises added
    """
    return {"added": gym.copy_exercises(gym_id, src_id)}


@app.get("/api/gym/gyms/{gym_id}")
def gym_data(gym_id: int) -> dict:
    """
    Sections, exercises, latest values and hints for one gym.

    :param gym_id: Gym id
    :return: Gym page data
    """
    view = gym.gym_view(gym_id)
    if view is None:
        raise HTTPException(404, "Gym not found")
    return view


@app.post("/api/gym/exercises")
def gym_exercise_add(e: gym.ExerciseIn) -> dict:
    """
    Add an exercise to a gym's muscle section.

    :param e: Exercise data
    :return: The new exercise
    """
    return gym.add_exercise(e)


@app.put("/api/gym/exercises/{ex_id}")
def gym_exercise_rename(ex_id: int, n: gym.NameIn) -> dict:
    """
    Rename an exercise.

    :param ex_id: Exercise id
    :param n: New name
    :return: Status dictionary
    """
    if not gym.rename_exercise(ex_id, n.name):
        raise HTTPException(404, "Exercise not found")
    return {"ok": True}


@app.delete("/api/gym/exercises/{ex_id}")
def gym_exercise_remove(ex_id: int) -> dict:
    """
    Remove an exercise from the page (its history is kept).

    :param ex_id: Exercise id
    :return: Status dictionary
    """
    if not gym.archive_exercise(ex_id):
        raise HTTPException(404, "Exercise not found")
    return {"ok": True}


@app.get("/api/gym/exercises/{ex_id}/sessions")
def gym_history(ex_id: int) -> list[dict]:
    """
    Every saved session of an exercise.

    :param ex_id: Exercise id
    :return: Sessions, newest first
    """
    return gym.history(ex_id)


@app.post("/api/gym/exercises/{ex_id}/sessions")
def gym_save_session(ex_id: int, s: gym.SessionIn) -> dict:
    """
    Save a new dated session of an exercise.

    :param ex_id: Exercise id
    :param s: Sets and optional date
    :return: The stored session
    """
    saved = gym.save_session(ex_id, s)
    if saved is None:
        raise HTTPException(404, "Exercise not found")
    return saved


@app.delete("/api/gym/sessions/{session_id}")
def gym_delete_session(session_id: int) -> dict:
    """
    Delete one saved session.

    :param session_id: Session id
    :return: Status dictionary
    """
    if not gym.delete_session(session_id):
        raise HTTPException(404, "Session not found")
    return {"ok": True}


# ---------------- Expenses ----------------

MONTH_RE = r"^\d{4}-(0[1-9]|1[0-2])$"


@app.get("/expenses")
def expenses_page() -> FileResponse:
    """
    Expenses calendar page.

    :return: The expenses HTML file
    """
    return FileResponse(STATIC / "expenses.html")


@app.get("/api/expenses")
def expenses_month(month: str | None = Query(default=None, pattern=MONTH_RE)) -> dict:
    """
    Expenses, categories and dashboard numbers for one month.

    :param month: 'YYYY-MM', defaults to the current month
    :return: Month data
    """
    return expenses.month_view(month)


@app.post("/api/expenses")
def expense_add(e: expenses.ExpenseIn) -> dict:
    """
    Add an expense.

    :param e: Expense data
    :return: The stored expense
    """
    saved = expenses.add(e)
    if saved is None:
        raise HTTPException(400, "Unknown category")
    return saved


@app.put("/api/expenses/{exp_id}")
def expense_update(exp_id: int, e: expenses.ExpenseIn) -> dict:
    """
    Change an expense.

    :param exp_id: Expense id
    :param e: New data
    :return: Status dictionary
    """
    ok = expenses.update(exp_id, e)
    if ok is None:
        raise HTTPException(400, "Unknown category")
    if not ok:
        raise HTTPException(404, "Expense not found")
    return {"ok": True}


@app.delete("/api/expenses/{exp_id}")
def expense_delete(exp_id: int) -> dict:
    """
    Delete an expense.

    :param exp_id: Expense id
    :return: Status dictionary
    """
    if not expenses.delete(exp_id):
        raise HTTPException(404, "Expense not found")
    return {"ok": True}


@app.get("/api/expenses.csv", response_class=PlainTextResponse)
def expenses_export(month: str | None = Query(default=None, pattern=MONTH_RE)) -> PlainTextResponse:
    """
    Expenses as a downloadable CSV file (one month, or all).

    :param month: 'YYYY-MM', or empty for everything
    :return: CSV response
    """
    name = f"gapa_expenses_{month}.csv" if month else "gapa_expenses.csv"
    return PlainTextResponse(expenses.to_csv(month), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename={name}"})


@app.post("/api/expense-categories")
def category_add(c: expenses.CategoryIn) -> dict:
    """
    Add a category.

    :param c: Category data
    :return: The new category
    """
    return expenses.create_category(c)


@app.put("/api/expense-categories/{cat_id}")
def category_update(cat_id: int, c: expenses.CategoryIn) -> dict:
    """
    Change a category (name, emoji, colour, budget).

    :param cat_id: Category id
    :param c: New data
    :return: Status dictionary
    """
    if not expenses.update_category(cat_id, c):
        raise HTTPException(404, "Category not found")
    return {"ok": True}


@app.delete("/api/expense-categories/{cat_id}")
def category_delete(cat_id: int) -> dict:
    """
    Delete a category that has no expenses.

    :param cat_id: Category id
    :return: Status dictionary
    """
    err = expenses.delete_category(cat_id)
    if err:
        raise HTTPException(409, err)
    return {"ok": True}
