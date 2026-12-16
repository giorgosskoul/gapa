"""
Periodic tasks run by `gapa tick` every minute (launchd on the Mac, a systemd timer on the server).

Weekly jobs start at different moments:
- on the Mac, when the laptop is opened or woken at the weekend;
- on the server, which never sleeps, at fixed times: Saturday from 10:00 (Athens).
"""

from datetime import date, datetime, timedelta

from gapa import clock, db, runtime, settings
from gapa.notify import notify

APP_URL = runtime.APP_URL
KEY_WARN_DAYS = 7
AWAKE_GAP = timedelta(minutes=10)  # no tick for this long => the Mac was asleep/off
CHECKIN_MIN_INTERVAL = timedelta(hours=3)
WEEKLY_HOUR = 10  # server: weekly jobs and check-in prompts start at 10:00 Athens


def weekend_job_due(opened: bool) -> bool:
    """
    Whether this weekend's jobs (digest, papers) may start now.

    :param opened: Whether the Mac was just opened/woken (ignored on the server)
    :return: Mac: just opened. Server: Saturday from WEEKLY_HOUR, or Sunday (catch-up).
    """
    if runtime.ON_MAC:
        return opened
    now = clock.now()
    return now.weekday() == 6 or (now.weekday() == 5 and now.hour >= WEEKLY_HOUR)


def run_once(task: str, period: str) -> bool:
    """
    Claim a task for a period; returns True only the first time it is called for that pair.

    :param task: Task name, e.g. 'key_expiry'
    :param period: Period key, e.g. a date or week id
    :return: True if the task should run now, False if it already ran
    """
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO task_runs (task, period, ts) VALUES (?, ?, ?)",
            (task, period, clock.now().isoformat()),
        )
        return cur.rowcount == 1


def check_key_expiry() -> None:
    """
    Once a day, warn if the API key expires within KEY_WARN_DAYS days (or already expired).

    :return: None
    """
    expiry = settings.load()["api_key_expires"]
    if not expiry:
        return
    days = (date.fromisoformat(expiry) - clock.today()).days
    if days > KEY_WARN_DAYS or not run_once("key_expiry", clock.today().isoformat()):
        return
    if days < 0:
        msg = f"Your API key expired on {expiry}. Create a new one, then run: gapa set-key"
    elif days == 0:
        msg = "Your API key expires TODAY. Create a new one at platform.claude.com, then run: gapa set-key"
    else:
        msg = f"Your API key expires in {days} day(s) ({expiry}). Renew at platform.claude.com, then run: gapa set-key"
    notify("🔑 GAPA: API key", msg, url="https://platform.claude.com/settings/keys")


def send_appointment_reminders() -> None:
    """
    Notify about appointments whose reminder time has come.

    :return: None
    """
    from gapa import appointments

    for appt_id, title, msg, offsets in appointments.due_reminders():
        notify(f"📅 {title}", msg, url=f"{APP_URL}/calendar")
        appointments.mark_sent(appt_id, offsets)


def pc_just_opened() -> bool:
    """
    Detect that the Mac was just turned on / logged into / woken up, by looking at the
    gap since the previous tick (ticks only run while it is awake).

    :return: True if the previous tick was long ago (or never happened)
    """
    now = clock.now()
    last = db.kv_get("last_tick")
    db.kv_set("last_tick", now.isoformat())
    return last is None or now - datetime.fromisoformat(last) > AWAKE_GAP


def prompt_weekly_checkin(opened: bool) -> None:
    """
    On weekends (or Monday if snoozed), ask for the weekly check-in.

    Mac: when the PC is opened (at most every 3 hours), and the page opens by itself.
    Server: once a day at WEEKLY_HOUR, as a phone notification.

    :param opened: Whether the PC was just opened/woken (ignored on the server)
    :return: None
    """
    from gapa import checkin

    if runtime.ON_MAC and not opened:
        return
    if not runtime.ON_MAC and clock.now().hour < WEEKLY_HOUR:
        return
    week = checkin.should_prompt()
    if not week:
        return
    if runtime.ON_MAC:
        last = db.kv_get("checkin_last_prompt")
        if last and clock.now() - datetime.fromisoformat(last) < CHECKIN_MIN_INTERVAL:
            return
        db.kv_set("checkin_last_prompt", clock.now().isoformat())
    elif not run_once("checkin_prompt", clock.today().isoformat()):
        return
    url = f"{APP_URL}/checkin"
    notify("📝 GAPA: weekly check-in", "How was your week? Takes 1 minute.", url=url)
    runtime.open_url(url)


def refresh_usage_data() -> None:
    """
    Import new Claude Code session usage (every 5 minutes) and the daily exchange rate.

    :return: None
    """
    from gapa import ccusage, fx

    now = clock.now()
    if run_once("ccimport", now.strftime("%Y-%m-%dT%H:") + f"{now.minute // 5 * 5:02d}"):
        ccusage.import_logs()
    fx.refresh()


def check_bus_strikes() -> None:
    """
    Sun-Thu at 21:00 (Athens), check tomorrow's OASA bus strikes; catch up next morning if missed.

    :return: None
    """
    from gapa import bus

    target = bus.due_target()
    if target and run_once("bus", target.isoformat()):
        bus.run(target)


DIGEST_RETRY = timedelta(hours=3)


def make_weekly_digest(opened: bool) -> None:
    """
    Create this week's AI digest (if missing) and show it: on the Mac when it is opened Fri-Sun,
    on the server from Saturday WEEKLY_HOUR.

    :param opened: Whether the PC was just opened/woken (ignored on the server)
    :return: None
    """
    from gapa import digest

    if not weekend_job_due(opened) or clock.today().weekday() not in (4, 5, 6):
        return
    week = clock.week_id()
    existing = digest.get(week)
    if existing and datetime.fromisoformat(existing["created_at"]).weekday() >= 4:
        return  # already made this weekend (an early manual run before Friday gets refreshed)
    last = db.kv_get("digest_last_attempt")
    if last and clock.now() - datetime.fromisoformat(last) < DIGEST_RETRY:
        return
    db.kv_set("digest_last_attempt", clock.now().isoformat())
    data, usage = digest.generate(week)
    url = f"{APP_URL}/digest"
    notify(
        "🧠 GAPA: your weekly AI digest",
        f"{len(data['stories'])} stories · {len(data['glossary'])} new terms\n{usage.line()}",
        url=url,
    )
    runtime.open_url(url)


PAPERS_RETRY = timedelta(hours=3)


def make_weekly_papers(opened: bool) -> None:
    """
    Pick this week's papers and send the summary batch: on the Mac when it is opened Sat-Sun,
    on the server from Saturday WEEKLY_HOUR.

    :param opened: Whether the PC was just opened/woken (ignored on the server)
    :return: None
    """
    from gapa import papers

    if not weekend_job_due(opened) or clock.today().weekday() < 5 or db.kv_get("papers_batch"):
        return
    week = clock.week_id()
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM papers WHERE week_id = ? LIMIT 1", (week,)).fetchone():
            return
    last = db.kv_get("papers_last_attempt")
    if last and clock.now() - datetime.fromisoformat(last) < PAPERS_RETRY:
        return
    db.kv_set("papers_last_attempt", clock.now().isoformat())
    papers.start_weekly(week)


def collect_papers() -> None:
    """
    Every 5 minutes while a summary batch runs, check it; notify when this week's papers are ready.

    :return: None
    """
    from gapa import papers

    now = clock.now()
    if not db.kv_get("papers_batch") or not run_once("papers_poll", now.strftime("%Y-%m-%dT%H:") + f"{now.minute // 5 * 5:02d}"):
        return
    done = papers.poll_batch()
    if done and done["done"]:
        notify(
            "📚 GAPA: new AI papers to read",
            f"{done['done']} papers summarized · €{done['usage_eur']:.4f}",
            url=f"{APP_URL}/papers",
        )


def tick() -> None:
    """
    Run every periodic check; each check decides itself whether it is due.

    :return: None
    """
    opened = pc_just_opened()
    tasks = (
        send_appointment_reminders,
        check_key_expiry,
        refresh_usage_data,
        check_bus_strikes,
        lambda: prompt_weekly_checkin(opened),
        lambda: make_weekly_digest(opened),
        lambda: make_weekly_papers(opened),
        collect_papers,
    )
    for task in tasks:
        try:
            task()
        except Exception as exc:  # one failing task must not block the others
            print(f"[gapa tick] {getattr(task, '__name__', task)} failed: {exc!r}")
