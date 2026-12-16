"""Local web app served at http://127.0.0.1:8765."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from gapa import appointments, ccusage, checkin, clock, db, digest, fx, llm, settings, today, usage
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
