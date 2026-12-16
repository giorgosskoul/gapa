"""Time helpers - everything in GAPA uses Athens local time."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Athens")


def now() -> datetime:
    """
    Current time in Athens.

    :return: Timezone-aware datetime
    """
    return datetime.now(TZ)


def today() -> date:
    """
    Today's date in Athens.

    :return: Date
    """
    return now().date()


def week_id(d: date | None = None) -> str:
    """
    ISO week identifier such as '2026-W51'.

    :param d: Date to use, defaults to today
    :return: Week identifier string
    """
    y, w, _ = (d or today()).isocalendar()
    return f"{y}-W{w:02d}"
