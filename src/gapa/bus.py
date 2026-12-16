"""OASA (Athens) bus strike check: free Google News headlines -> Haiku verdict -> notification."""

import json
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

import defusedxml.ElementTree as ET  # safe against malicious XML from the web

from gapa import clock, db, llm
from gapa.notify import notify

GREEK_DAYS = ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή"]
GREEK_MONTHS = [
    "Ιανουαρίου",
    "Φεβρουαρίου",
    "Μαρτίου",
    "Απριλίου",
    "Μαΐου",
    "Ιουνίου",
    "Ιουλίου",
    "Αυγούστου",
    "Σεπτεμβρίου",
    "Οκτωβρίου",
    "Νοεμβρίου",
    "Δεκεμβρίου",
]
QUERIES = [
    "απεργία λεωφορεία when:7d",
    "στάση εργασίας λεωφορεία when:7d",
    "ΟΣΥ στάση εργασίας when:7d",
    "ΟΑΣΑ απεργία when:7d",
]
CHECK_HOUR = 21  # evening check on Sun-Thu for the next day
MORNING_CATCHUP_UNTIL = 9  # if the evening check was missed (laptop off), check the same morning until 09:00

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["strike", "work_stoppage", "none", "unclear"]},
        "hours": {"type": "string", "description": "Affected hours, e.g. '11:00-16:00' or 'all day', empty if none"},
        "summary": {"type": "string", "description": "One short English sentence for a notification"},
        "evidence": {"type": "integer", "description": "Number of the most relevant headline, 0 if none/web only"},
    },
    "required": ["status", "hours", "summary", "evidence"],
    "additionalProperties": False,
}

SYSTEM = """You check whether Athens city buses (OASA / OSY: buses and trolleybuses) will be affected by a strike \
or work stoppage (απεργία / στάση εργασίας) on a specific date. Only buses matter: ignore metro, tram, \
ISAP, suburban rail, taxis, ferries and other cities, unless the same action also stops buses.
Rules:
- "strike": buses do not run (all day or most of it). "work_stoppage": buses stop for some hours.
- "none": nothing affects buses on that date (including articles saying buses run normally).
- "unclear": headlines hint at bus action on that date but you cannot tell whether it is confirmed or its hours.
- Headlines may be about other dates; only the target date counts. Do not guess.
- Keep the summary under 120 characters, in English, and include hours when known."""


def greek_date(d: date) -> str:
    """
    Greek date text used in headlines, e.g. 'Πέμπτη 17 Δεκεμβρίου'.

    :param d: Date
    :return: Greek date text
    """
    return f"{GREEK_DAYS[d.weekday()]} {d.day} {GREEK_MONTHS[d.month - 1]}"


def fetch_headlines(limit: int = 40) -> list[dict]:
    """
    Collect recent bus-strike headlines from Google News RSS (free, no API key).

    :param limit: Maximum number of headlines to return
    :return: List of {title, date, url}, newest first, de-duplicated
    """
    seen, items = set(), []
    for q in QUERIES:
        url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": "el", "gl": "GR", "ceid": "GR:el"})
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                root = ET.fromstring(r.read())
        except Exception:
            continue
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            key = title.lower()[:80]
            if not title or key in seen:
                continue
            seen.add(key)
            try:
                published = parsedate_to_datetime(it.findtext("pubDate")).astimezone(clock.TZ)
            except Exception:
                published = None
            items.append(
                {
                    "title": title,
                    "url": it.findtext("link") or "",
                    "date": published.strftime("%a %d %b %H:%M") if published else "?",
                    "_ts": published or datetime.min.replace(tzinfo=clock.TZ),
                }
            )
    items.sort(key=lambda x: x["_ts"], reverse=True)
    return [{k: v for k, v in x.items() if k != "_ts"} for x in items[:limit]]


def _verdict_from(resp) -> dict:
    """
    Parse the JSON verdict from the last text block of a response.

    :param resp: API response
    :return: Verdict dictionary
    """
    text = [b.text for b in resp.content if b.type == "text"][-1]
    return json.loads(text)


def check(target: date) -> tuple[dict, list[llm.CallUsage], int]:
    """
    Decide whether OASA buses are affected on `target`.

    Step 1 reads free headlines; only if that is 'unclear' does step 2 allow up to 2 web searches.

    :param target: Date to check
    :return: (verdict, usages of each API call, number of headlines read)
    """
    headlines = fetch_headlines()
    listing = "\n".join(f"{i}. [{h['date']}] {h['title']}" for i, h in enumerate(headlines, 1)) or "(no headlines found)"
    question = (
        f"Target date: {greek_date(target)} {target.year} ({target:%A %d %B %Y}).\n"
        f"Today is {clock.today():%A %d %B %Y}.\n\nRecent Greek news headlines:\n{listing}"
    )
    resp, u1 = llm.ask(
        "bus",
        system=SYSTEM,
        max_tokens=2048,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
        messages=[{"role": "user", "content": question}],
    )
    verdict, usages = _verdict_from(resp), [u1]

    if verdict["status"] == "unclear":
        resp, u2 = llm.ask(
            "bus",
            system=SYSTEM,
            max_tokens=4096,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
            tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 2}],
            messages=[
                {
                    "role": "user",
                    "content": question + "\n\nThe headlines were not conclusive. Use web search "
                    "(Greek queries work best, e.g. 'στάση εργασίας λεωφορεία' + the date) to confirm.",
                }
            ],
        )
        verdict = _verdict_from(resp)
        usages.append(u2)
        verdict["web_url"] = next(
            (
                r.url
                for b in resp.content
                if b.type == "web_search_tool_result" and isinstance(b.content, list)
                for r in b.content
            ),
            "",
        )
    n = verdict.pop("evidence", 0)
    verdict["evidence_url"] = headlines[n - 1]["url"] if 0 < n <= len(headlines) else verdict.pop("web_url", "")
    verdict.pop("web_url", None)
    return verdict, usages, len(headlines)


def run(target: date, notify_user: bool = True) -> dict:
    """
    Run the check for `target`, store the result, and send the notification.

    :param target: Date to check
    :param notify_user: Whether to send a macOS notification
    :return: Stored result dictionary
    """
    verdict, usages, n_headlines = check(target)
    total = llm.CallUsage(
        model=usages[-1].model,
        input_tok=sum(u.input_tok for u in usages),
        output_tok=sum(u.output_tok for u in usages),
        cache_read_tok=sum(u.cache_read_tok for u in usages),
        cache_write_tok=sum(u.cache_write_tok for u in usages),
        web_searches=sum(u.web_searches for u in usages),
        cost_usd=sum(u.cost_usd for u in usages),
        cost_eur=sum(u.cost_eur for u in usages),
    )
    found = verdict["status"] in ("strike", "work_stoppage")
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO bus_checks (ts, found, summary, sources) VALUES (?, ?, ?, ?)",
            (
                clock.now().isoformat(timespec="seconds"),
                int(found),
                json.dumps({"target": target.isoformat(), **verdict}, ensure_ascii=False),
                json.dumps({"headlines": n_headlines, "calls": len(usages)}),
            ),
        )
    day = "Tomorrow" if target == clock.today() + timedelta(days=1) else "Today"
    if found:
        kind = "Strike" if verdict["status"] == "strike" else "Work stoppage"
        title = f"🚌 {day}: OASA bus {kind.lower()}" + (f" {verdict['hours']}" if verdict["hours"] else "")
        msg = f"{verdict['summary']}\n{total.line()}"
    elif verdict["status"] == "unclear":
        title = f"🚌 {day}: OASA buses, unclear"
        msg = f"{verdict['summary']}\n{total.line()}"
    else:
        title = f"🚌 {day}: no OASA bus strike found"
        msg = f"Buses should run normally ({target:%a %-d %b}).\n{total.line()}"
    if notify_user:
        notify(title, msg, url=verdict["evidence_url"] or None)
    return {"target": target.isoformat(), **verdict, "usage": total.line(), "title": title}


def due_target(now: datetime | None = None) -> date | None:
    """
    Which date to check now, if any: tomorrow on Sun-Thu evenings from 21:00, or (catch-up when the
    laptop was off in the evening) today on Mon-Fri mornings before 09:00.

    :param now: Current Athens time, defaults to now
    :return: Date to check, or None
    """
    now = now or clock.now()
    wd = now.weekday()  # Mon=0 ... Sun=6
    if now.hour >= CHECK_HOUR and wd in (6, 0, 1, 2, 3):
        return now.date() + timedelta(days=1)
    if now.hour < MORNING_CATCHUP_UNTIL and wd in (0, 1, 2, 3, 4):
        return now.date()
    return None
