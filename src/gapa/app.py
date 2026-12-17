"""Web app: http://127.0.0.1:8765 on the Mac, or the server's Tailscale address (see runtime.py)."""

import hmac
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from gapa import (
    appointments,
    ccusage,
    checkin,
    clock,
    db,
    digest,
    expenses,
    fx,
    gym,
    keystore,
    llm,
    papers,
    settings,
    today,
    usage,
)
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
    db.kv_set("papers_starting", "")  # a paper job cut off by a restart must not block the next one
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
        "week_id": week,
        "week_range": checkin.week_range(week),
        "answers": checkin.get_checkin(week),
        "diary": checkin.get_diary(week),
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
    return PlainTextResponse(
        checkin.checkins_csv(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=gapa_checkins.csv"}
    )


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
    if kind not in ("day", "week", "month") or currency not in ("EUR", "USD") or source not in ("all", "gapa", "claude_code"):
        raise HTTPException(400, "Invalid filter")
    ccusage.import_logs()
    fx.refresh()
    from datetime import date

    return usage.summary(kind, date.fromisoformat(anchor) if anchor else clock.today(), currency, source)


@app.post("/api/cc-usage")
def receive_cc_usage(body: ccusage.PushIn, authorization: str = Header(default="")) -> dict:
    """
    Store Claude Code usage pushed by the Mac (`gapa push-usage`); needs the shared push token.

    :param body: Sessions and message rows
    :param authorization: 'Bearer <token>' header
    :return: Number of messages stored
    """
    token = keystore.get_secret(keystore.PUSH_TOKEN)
    if not token:
        raise HTTPException(404, "Usage push is not set up on this server")
    if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Wrong push token")
    sessions = {sid: s.model_dump() for sid, s in body.sessions.items()}
    return {"stored": ccusage.store(sessions, [list(m) for m in body.messages])}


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


@app.get("/api/gym/phase")
def gym_phase() -> dict:
    """
    The current training phase (cut, bulk, maintain) and its history.

    :return: Phase data
    """
    return gym.phase_view()


@app.put("/api/gym/phase")
def gym_phase_set(p: gym.PhaseIn) -> dict:
    """
    Change the training phase from today on.

    :param p: The new phase
    :return: Phase data afterwards
    """
    return gym.set_phase(p.phase)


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


@app.get("/api/gym/progress")
def gym_progress(gym_id: int | None = None) -> dict:
    """
    Change in top weight per muscle group over the last 1-4 weeks, plus weekly sets.

    :param gym_id: Only this gym, or every gym when empty
    :return: Progress statistics
    """
    return gym.progress(gym_id)


@app.get("/api/gym/visits")
def gym_visits() -> dict:
    """
    Gym visits across all gyms: this week, average per week, and by part of the day.

    :return: See gym.visits()
    """
    return gym.visits()


@app.get("/api/gym/phases")
def gym_phases() -> list[dict]:
    """
    How each training phase (cut, bulk, maintain) went: strength and body weight change.

    :return: See gym.phase_summary()
    """
    return gym.phase_summary()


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
def expenses_period(
    month: str | None = Query(default=None, pattern=MONTH_RE),
    kind: str = Query(default="month", pattern="^(month|week)$"),
    anchor: str | None = None,
) -> dict:
    """
    Expenses, categories and dashboard numbers for one month or week.

    :param month: 'YYYY-MM' (month view shortcut)
    :param kind: 'month' or 'week'
    :param anchor: Any ISO date inside the period, defaults to today
    :return: Period data
    """
    from datetime import date

    if month and kind == "month":
        return expenses.month_view(month)
    try:
        day = date.fromisoformat(anchor) if anchor else None
    except ValueError:
        raise HTTPException(400, "anchor must be YYYY-MM-DD") from None
    return expenses.view(kind, day)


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
    return PlainTextResponse(
        expenses.to_csv(month), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"}
    )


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


# ---------------- AI papers ----------------


@app.get("/papers")
def papers_page() -> FileResponse:
    """
    AI papers page.

    :return: The papers HTML file
    """
    return FileResponse(STATIC / "papers.html")


def _poll_papers() -> None:
    """
    Collect a finished summary batch (at most once a minute), so the page doesn't wait for the tick.

    :return: None
    """
    now = clock.now()
    if not db.kv_get("papers_batch") or db.kv_get("papers_last_poll", "") >= now.strftime("%Y-%m-%dT%H:%M"):
        return
    db.kv_set("papers_last_poll", now.strftime("%Y-%m-%dT%H:%M"))
    try:
        papers.poll_batch()
    except Exception as exc:
        print(f"[gapa papers] poll failed: {exc!r}")


def _run_papers_job() -> None:
    """
    Background task: pick this week's papers and send the summary batch.

    :return: None
    """
    try:
        papers.start_weekly()
        db.kv_set("papers_last_error", "")
    except Exception as exc:
        db.kv_set("papers_last_error", str(exc))
    finally:
        db.kv_set("papers_starting", "")


@app.get("/api/papers")
def papers_list() -> dict:
    """
    All papers, the weekly job's state and how many review questions are due.

    :return: Dictionary with papers, job and review count
    """
    _poll_papers()
    return {
        "papers": papers.list_papers(),
        "job": {
            **papers.job_state(),
            "starting": bool(db.kv_get("papers_starting")),
            "error": db.kv_get("papers_last_error") or None,
        },
        "reviews_due": len(papers.due_reviews()),
        "week_id": clock.week_id(),
    }


@app.post("/api/papers/run")
def papers_run(bg: BackgroundTasks) -> dict:
    """
    Start the weekly paper job now (finding papers takes about a minute; summaries arrive later).

    :param bg: FastAPI background tasks
    :return: Status dictionary
    """
    if db.kv_get("papers_batch") or db.kv_get("papers_starting"):
        raise HTTPException(409, "The papers job is already running")
    db.kv_set("papers_starting", clock.now().isoformat())
    bg.add_task(_run_papers_job)
    return {"ok": True}


@app.get("/api/papers/review")
def papers_reviews() -> list[dict]:
    """
    Questions answered wrong a week ago, due again.

    :return: Review questions
    """
    return papers.due_reviews()


@app.post("/api/papers/review/{review_id}")
def papers_review_answer(review_id: int, answer: int = Query(ge=0, le=9)) -> dict:
    """
    Answer a review question.

    :param review_id: Review id
    :param answer: Chosen option index
    :return: Whether it was right, plus the explanation
    """
    r = papers.answer_review(review_id, answer)
    if r is None:
        raise HTTPException(404, "Review question not found")
    return r


@app.post("/api/papers/{arxiv_id}/read")
def papers_mark_read(arxiv_id: str, read: bool = True) -> dict:
    """
    Mark a paper as read or unread.

    :param arxiv_id: arXiv id
    :param read: True for read, False for unread
    :return: Status dictionary
    """
    papers.set_read(arxiv_id, read)
    return {"ok": True}


@app.post("/api/papers/{arxiv_id}/quiz")
def papers_quiz(arxiv_id: str) -> dict:
    """
    The quiz for a paper (generated the first time; answers are not included).

    :param arxiv_id: arXiv id
    :return: Quiz questions
    """
    try:
        q = papers.get_or_make_quiz(arxiv_id)
    except Exception as exc:
        raise HTTPException(502, f"Could not make the quiz: {exc}") from exc
    if q is None:
        raise HTTPException(404, "Paper not found or not summarized yet")
    return q


@app.post("/api/papers/{arxiv_id}/quiz/submit")
def papers_quiz_submit(arxiv_id: str, a: papers.QuizAnswers) -> dict:
    """
    Mark the quiz answers.

    :param arxiv_id: arXiv id
    :param a: Answers
    :return: Score and feedback per question
    """
    try:
        r = papers.submit_quiz(arxiv_id, a)
    except Exception as exc:
        raise HTTPException(502, f"Could not mark the quiz: {exc}") from exc
    if r is None:
        raise HTTPException(404, "No quiz for this paper yet")
    return r


@app.get("/api/papers/{arxiv_id}/result")
def papers_last_result(arxiv_id: str) -> dict:
    """
    The latest quiz result of a paper.

    :param arxiv_id: arXiv id
    :return: Result, or {} if never quizzed
    """
    return papers.last_attempt(arxiv_id) or {}
