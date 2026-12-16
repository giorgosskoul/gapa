"""USD -> EUR exchange rates (European Central Bank data via frankfurter), cached per day."""

import json
import os
import urllib.request
from bisect import bisect_right

from gapa import clock, db

FALLBACK_USD_TO_EUR = 0.92
SOURCES = ["https://api.frankfurter.dev/v1/latest?base=USD&symbols=EUR",
           "https://api.frankfurter.app/latest?from=USD&to=EUR"]


def refresh() -> float | None:
    """
    Fetch today's USD->EUR rate once per day and store it.

    :return: The fetched rate, or None if already fetched today / offline
    """
    if os.environ.get("GAPA_OFFLINE"):  # tests / demo: no network
        return None
    today = clock.today().isoformat()
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM fx_rates WHERE date = ?", (today,)).fetchone():
            return None
    for url in SOURCES:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "gapa/0.1"})
            with urllib.request.urlopen(req, timeout=10) as r:
                rate = float(json.load(r)["rates"]["EUR"])
            with db.connect() as conn:
                conn.execute("INSERT OR REPLACE INTO fx_rates (date, usd_to_eur) VALUES (?, ?)", (today, rate))
            return rate
        except Exception:
            continue
    return None


class Converter:
    """Converts USD to EUR using the rate of each day (or the closest earlier day)."""

    def __init__(self) -> None:
        """
        Load all known rates.

        :return: None
        """
        with db.connect() as conn:
            rows = conn.execute("SELECT date, usd_to_eur FROM fx_rates ORDER BY date").fetchall()
        self.dates = [r["date"] for r in rows]
        self.rates = [r["usd_to_eur"] for r in rows]

    def rate(self, day: str) -> float:
        """
        Rate for a day.

        :param day: ISO date 'YYYY-MM-DD'
        :return: USD->EUR rate
        """
        if not self.rates:
            return FALLBACK_USD_TO_EUR
        i = bisect_right(self.dates, day) - 1
        return self.rates[max(i, 0)]

    def to_eur(self, usd: float, day: str) -> float:
        """
        Convert an amount from USD to EUR.

        :param usd: Amount in USD
        :param day: ISO date of the spend
        :return: Amount in EUR
        """
        return usd * self.rate(day)
