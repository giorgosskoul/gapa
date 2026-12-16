"""Expenses: adding from Home or the Expenses tab, totals, periods, budgets, comparisons, CSV and validation."""

import csv
import io

import pytest
from conftest import set_now

from gapa import clock

TODAY = "2026-12-16"


def cats(client) -> dict[str, int]:
    """
    Category ids by name.

    :param client: Test client
    :return: {name: id}
    """
    return {c["name"]: c["id"] for c in client.get("/api/expenses").json()["categories"]}


def add(client, date: str, cents: int, cat: int, note: str | None = None) -> dict:
    """
    Add an expense exactly as the pages do (Home quick add, week quick add and day dialog all POST this).

    :param client: Test client
    :param date: ISO date
    :param cents: Amount in cents
    :param cat: Category id
    :param note: Optional note
    :return: Response JSON
    """
    r = client.post("/api/expenses", json={"date": date, "amount_cents": cents, "category_id": cat, "note": note})
    assert r.status_code == 200, r.text
    return r.json()


def test_default_categories_are_seeded(client):
    names = [c["name"] for c in client.get("/api/expenses").json()["categories"]]
    assert names == ["Super Market", "Entertainment", "Transport", "Delivery", "Other Expenses"]


def test_home_quick_add_shows_up_in_the_expenses_tab(client):
    """The scenario from the Home card: add today's expenses there, then compare with the Expenses tab."""
    c = cats(client)
    home = client.get("/api/today").json()["expenses"]
    assert home["today"] == TODAY  # the date the Home form sends
    add(client, home["today"], 1234, c["Delivery"], "pizza")
    add(client, home["today"], 10, c["Super Market"])
    add(client, home["today"], 20, c["Super Market"])

    home = client.get("/api/today").json()["expenses"]
    month = client.get("/api/expenses").json()
    week = client.get("/api/expenses?kind=week").json()
    today_cell = next(d for d in month["summary"]["daily"] if d["date"] == TODAY)

    assert home["today_cents"] == 1264
    assert home["month_cents"] == month["summary"]["total_cents"] == 1264      # Home tile == Expenses "Total this month"
    assert today_cell["total_cents"] == 1264                                   # the calendar day cell
    assert week["summary"]["total_cents"] == 1264                              # the week view tile
    assert sum(b["total_cents"] for b in month["summary"]["by_category"]) == 1264
    by_cat = {b["category_id"]: b["total_cents"] for b in month["summary"]["by_category"]}
    assert by_cat[c["Delivery"]] == 1234 and by_cat[c["Super Market"]] == 30
    assert [e["amount_cents"] for e in home["today_items"]] == [1234, 10, 20]
    assert home["avg_per_day_cents"] == month["summary"]["avg_per_day_cents"] == round(1264 / 16)


def test_cents_never_drift(client):
    """0.10 + 0.20 is exactly 0.30 here, unlike floats; many small amounts add up exactly."""
    c = cats(client)
    for _ in range(100):
        add(client, TODAY, 10, c["Transport"])
    add(client, TODAY, 20, c["Transport"])
    assert client.get("/api/expenses").json()["summary"]["total_cents"] == 1020


def test_edit_and_delete_update_the_totals(client):
    c = cats(client)
    e = add(client, TODAY, 500, c["Transport"])
    add(client, TODAY, 700, c["Delivery"])
    r = client.put(f"/api/expenses/{e['id']}", json={"date": TODAY, "amount_cents": 900, "category_id": c["Entertainment"]})
    assert r.status_code == 200
    s = client.get("/api/expenses").json()["summary"]
    assert s["total_cents"] == 1600
    by_cat = {b["category_id"]: b["total_cents"] for b in s["by_category"]}
    assert by_cat[c["Transport"]] == 0 and by_cat[c["Entertainment"]] == 900
    assert client.delete(f"/api/expenses/{e['id']}").status_code == 200
    assert client.get("/api/expenses").json()["summary"]["total_cents"] == 700
    assert client.get("/api/today").json()["expenses"]["month_cents"] == 700


def test_moving_an_expense_to_another_month(client):
    c = cats(client)
    e = add(client, TODAY, 500, c["Transport"])
    client.put(f"/api/expenses/{e['id']}", json={"date": "2026-11-30", "amount_cents": 500, "category_id": c["Transport"]})
    assert client.get("/api/expenses").json()["summary"]["total_cents"] == 0
    assert client.get("/api/expenses?month=2026-11").json()["summary"]["total_cents"] == 500


def test_month_and_week_boundaries(client):
    """A week can span two months: each view counts only its own days."""
    c = cats(client)
    add(client, "2026-11-30", 100, c["Transport"])   # Monday of the week 30 Nov - 6 Dec
    add(client, "2026-12-01", 200, c["Transport"])
    add(client, "2026-12-06", 400, c["Transport"])   # Sunday
    add(client, "2026-12-07", 800, c["Transport"])   # next Monday
    week = client.get("/api/expenses?kind=week&anchor=2026-12-03").json()
    assert (week["start"], week["end"]) == ("2026-11-30", "2026-12-06")
    assert week["summary"]["total_cents"] == 700
    assert client.get("/api/expenses?month=2026-12").json()["summary"]["total_cents"] == 1400
    assert client.get("/api/expenses?month=2026-11").json()["summary"]["total_cents"] == 100


def test_comparison_uses_the_same_number_of_days(client):
    """16 Dec: compare 1-16 Dec with 1-16 Nov, not with all of November."""
    c = cats(client)
    add(client, "2026-11-10", 1000, c["Transport"])
    add(client, "2026-11-20", 5000, c["Transport"])   # after day 16: not in the comparison
    add(client, "2026-12-05", 1500, c["Transport"])
    s = client.get("/api/expenses").json()["summary"]
    assert s["days_counted"] == 16
    assert s["prev_same_days_cents"] == 1000
    assert s["same_days_cents"] == 1500
    assert s["prev_total_cents"] == 6000
    home = client.get("/api/today").json()["expenses"]
    assert home["prev_same_days_cents"] == 1000


def test_finished_month_is_compared_with_the_whole_previous_month(client):
    c = cats(client)
    add(client, "2026-10-31", 300, c["Transport"])   # day 31: still counts against a 30-day November
    add(client, "2026-11-30", 400, c["Transport"])
    s = client.get("/api/expenses?month=2026-11").json()["summary"]
    assert s["days_counted"] == 30
    assert s["prev_same_days_cents"] == s["prev_total_cents"] == 300


def test_week_comparison_and_average(client):
    c = cats(client)
    add(client, "2026-12-08", 600, c["Delivery"])    # last week's Tuesday
    add(client, "2026-12-11", 900, c["Delivery"])    # last week's Friday: after the 3 days so far
    add(client, "2026-12-15", 300, c["Delivery"])    # this week's Tuesday
    s = client.get("/api/expenses?kind=week").json()["summary"]
    assert s["days_counted"] == 3                     # Mon-Wed
    assert s["prev_same_days_cents"] == 600
    assert s["avg_per_day_cents"] == 100


def test_future_period_has_no_average(client):
    s = client.get("/api/expenses?month=2027-02").json()["summary"]
    assert s["days_counted"] == 0 and s["avg_per_day_cents"] is None and len(s["daily"]) == 28


def test_budget_left_matches_between_home_and_expenses_tab(client):
    cs = client.get("/api/expenses").json()["categories"]
    sm = next(c for c in cs if c["name"] == "Super Market")
    client.put(f"/api/expense-categories/{sm['id']}", json={**{k: sm[k] for k in ("name", "description", "emoji", "color")},
                                                            "budget_cents": 30000})
    add(client, TODAY, 12000, sm["id"])
    add(client, TODAY, 5000, cats(client)["Delivery"])  # no budget: must not reduce "budget left"
    home = client.get("/api/today").json()["expenses"]
    s = client.get("/api/expenses").json()["summary"]
    tab_left = sum(b["budget_cents"] - b["total_cents"] for b in s["by_category"] if b["budget_cents"])
    assert home["budget_left_cents"] == tab_left == 18000
    week = client.get("/api/expenses?kind=week").json()["summary"]
    assert next(b for b in week["by_category"] if b["category_id"] == sm["id"])["budget_cents"] == round(30000 * 7 / 30.44)


def test_home_top_categories_and_last_seven_days(client):
    c = cats(client)
    add(client, "2026-12-14", 300, c["Transport"])
    add(client, "2026-12-15", 900, c["Delivery"])
    add(client, TODAY, 100, c["Super Market"])
    home = client.get("/api/today").json()["expenses"]
    assert [b["category_id"] for b in home["top_categories"]] == [c["Delivery"], c["Transport"], c["Super Market"]]
    assert [d["date"] for d in home["last7"]] == [f"2026-12-{d}" for d in range(10, 17)]


def test_csv_matches_the_month(client):
    c = cats(client)
    add(client, "2026-12-01", 1050, c["Transport"], "metro card")
    add(client, TODAY, 1999, c["Delivery"], 'pizza, "large"')
    add(client, "2026-11-01", 500, c["Transport"])
    rows = list(csv.DictReader(io.StringIO(client.get("/api/expenses.csv?month=2026-12").text)))
    assert [r["date"] for r in rows] == ["01/12/2026", "16/12/2026"]          # DD/MM/YYYY
    assert sum(round(float(r["amount_eur"]) * 100) for r in rows) == client.get("/api/expenses").json()["summary"]["total_cents"]
    assert rows[1]["note"] == 'pizza, "large"'
    assert len(list(csv.DictReader(io.StringIO(client.get("/api/expenses.csv").text)))) == 3


@pytest.mark.parametrize("body, status", [
    ({"date": TODAY, "amount_cents": 0, "category_id": 1}, 422),          # nothing spent
    ({"date": TODAY, "amount_cents": -50, "category_id": 1}, 422),
    ({"date": TODAY, "amount_cents": 12.5, "category_id": 1}, 422),       # cents must be whole
    ({"date": "16/12/2026", "amount_cents": 100, "category_id": 1}, 422),
    ({"date": TODAY, "amount_cents": 100, "category_id": 999}, 400),      # unknown category
])
def test_invalid_expenses_are_rejected(client, body, status):
    cats(client)
    assert client.post("/api/expenses", json=body).status_code == status
    assert client.get("/api/expenses").json()["summary"]["total_cents"] == 0


def test_categories_can_be_added_but_not_deleted_while_used(client):
    r = client.post("/api/expense-categories", json={"name": "Gym", "emoji": "🏋️", "color": "#123456", "budget_cents": 4000})
    new = r.json()["id"]
    add(client, TODAY, 3500, new)
    assert client.delete(f"/api/expense-categories/{new}").status_code == 409
    assert client.post("/api/expense-categories", json={"name": "x", "emoji": "x", "color": "red"}).status_code == 422
    expense = client.get("/api/expenses").json()["expenses"][0]
    client.delete(f"/api/expenses/{expense['id']}")
    assert client.delete(f"/api/expense-categories/{new}").status_code == 200


def test_home_today_follows_the_clock(client, monkeypatch):
    """Just after midnight the Home card must start a new day (and a new month on the 1st)."""
    c = cats(client)
    add(client, "2026-12-31", 999, c["Transport"])
    from datetime import datetime
    set_now(monkeypatch, datetime(2027, 1, 1, 0, 5, tzinfo=clock.TZ))
    home = client.get("/api/today").json()["expenses"]
    assert home["today"] == "2027-01-01" and home["today_cents"] == 0 and home["month_cents"] == 0
    assert home["prev_same_days_cents"] == 0  # 1 Dec had nothing; the 31st is not "the same days"
