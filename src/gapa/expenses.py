"""Expenses: amounts in whole cents per day and category, monthly summary, CSV export."""

import calendar
import csv
import datetime as dt
import io

from pydantic import BaseModel, Field

from gapa import clock, db

DEFAULT_CATEGORIES = [  # (name, description, emoji, colour)
    ("Super Market", None, "🛒", "#3ecf8e"),
    ("Entertainment", "coffee, drinks, cinema, social life", "🎉", "#b18cff"),
    ("Transport", "metro card, bus ticket", "🚇", "#5aa9ff"),
    ("Delivery", "coffee, pizza, brunch at home", "🛵", "#ff9f5a"),
    ("Other Expenses", "e.g. a phone case", "📦", "#9a94ad"),
]
MONTH = Field(pattern=r"^\d{4}-\d{2}$")


class ExpenseIn(BaseModel):
    """An expense sent by the page."""

    date: dt.date
    amount_cents: int = Field(gt=0, le=10_000_000)
    category_id: int
    note: str | None = Field(default=None, max_length=200)


class CategoryIn(BaseModel):
    """A new or changed category."""

    name: str = Field(min_length=1, max_length=40)
    description: str | None = Field(default=None, max_length=120)
    emoji: str = Field(min_length=1, max_length=8)
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    budget_cents: int | None = Field(default=None, ge=0, le=100_000_000)


def ensure_categories() -> None:
    """
    Create the default categories the first time.

    :return: None
    """
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM expense_categories LIMIT 1").fetchone():
            conn.executemany(
                "INSERT INTO expense_categories (name, description, emoji, color, position) VALUES (?, ?, ?, ?, ?)",
                [(*c, i) for i, c in enumerate(DEFAULT_CATEGORIES)],
            )


def categories() -> list[dict]:
    """
    All categories in display order.

    :return: List of category dictionaries
    """
    ensure_categories()
    with db.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT id, name, description, emoji, color, budget_cents FROM expense_categories ORDER BY position, id"
            )
        ]


def create_category(c: CategoryIn) -> dict:
    """
    Add a category at the end.

    :param c: Category data
    :return: The new category
    """
    with db.connect() as conn:
        pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM expense_categories").fetchone()[0]
        cur = conn.execute(
            "INSERT INTO expense_categories (name, description, emoji, color, position, budget_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (c.name, c.description, c.emoji, c.color, pos, c.budget_cents),
        )
    return {"id": cur.lastrowid, **c.model_dump()}


def update_category(cat_id: int, c: CategoryIn) -> bool:
    """
    Change a category.

    :param cat_id: Category id
    :param c: New data
    :return: True if it exists
    """
    with db.connect() as conn:
        return (
            conn.execute(
                "UPDATE expense_categories SET name = ?, description = ?, emoji = ?, color = ?, budget_cents = ? WHERE id = ?",
                (c.name, c.description, c.emoji, c.color, c.budget_cents, cat_id),
            ).rowcount
            == 1
        )


def delete_category(cat_id: int) -> str | None:
    """
    Delete a category that has no expenses.

    :param cat_id: Category id
    :return: None on success, otherwise the reason it was refused
    """
    with db.connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM expenses WHERE category_id = ?", (cat_id,)).fetchone()[0]
        if n:
            return f"It still has {n} expense(s). Move or delete them first."
        if conn.execute("DELETE FROM expense_categories WHERE id = ?", (cat_id,)).rowcount != 1:
            return "Category not found"
    return None


def _category_exists(conn, cat_id: int) -> bool:
    """
    Whether a category id exists.

    :param conn: Open database connection
    :param cat_id: Category id
    :return: True if it exists
    """
    return conn.execute("SELECT 1 FROM expense_categories WHERE id = ?", (cat_id,)).fetchone() is not None


def add(e: ExpenseIn) -> dict | None:
    """
    Store an expense.

    :param e: Expense data
    :return: The stored expense, or None if the category does not exist
    """
    with db.connect() as conn:
        if not _category_exists(conn, e.category_id):
            return None
        cur = conn.execute(
            "INSERT INTO expenses (date, amount_cents, category_id, note, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                e.date.isoformat(),
                e.amount_cents,
                e.category_id,
                (e.note or "").strip() or None,
                clock.now().isoformat(timespec="seconds"),
            ),
        )
    return {"id": cur.lastrowid, **e.model_dump(mode="json")}


def update(exp_id: int, e: ExpenseIn) -> bool | None:
    """
    Change an expense.

    :param exp_id: Expense id
    :param e: New data
    :return: True if updated, False if the expense does not exist, None if the category does not exist
    """
    with db.connect() as conn:
        if not _category_exists(conn, e.category_id):
            return None
        return (
            conn.execute(
                "UPDATE expenses SET date = ?, amount_cents = ?, category_id = ?, note = ? WHERE id = ?",
                (e.date.isoformat(), e.amount_cents, e.category_id, (e.note or "").strip() or None, exp_id),
            ).rowcount
            == 1
        )


def delete(exp_id: int) -> bool:
    """
    Delete an expense.

    :param exp_id: Expense id
    :return: True if it existed
    """
    with db.connect() as conn:
        return conn.execute("DELETE FROM expenses WHERE id = ?", (exp_id,)).rowcount == 1


def _period(kind: str, anchor: dt.date) -> tuple[dt.date, dt.date, dt.date, dt.date]:
    """
    The month or week (Monday-Sunday) containing a day, and the one before it.

    :param kind: 'month' or 'week'
    :param anchor: Any day inside the period
    :return: (first, last, previous first, previous last)
    """
    if kind == "week":
        first = anchor - dt.timedelta(days=anchor.weekday())
        return first, first + dt.timedelta(days=6), first - dt.timedelta(days=7), first - dt.timedelta(days=1)
    first = anchor.replace(day=1)
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    prev_last = first - dt.timedelta(days=1)
    return first, last, prev_last.replace(day=1), prev_last


def _rows(first: dt.date, last: dt.date) -> list[dict]:
    """
    Expenses between two days (inclusive), oldest first.

    :param first: First day
    :param last: Last day
    :return: List of expense dictionaries
    """
    with db.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT id, date, amount_cents, category_id, note FROM expenses WHERE date BETWEEN ? AND ? ORDER BY date, id",
                (first.isoformat(), last.isoformat()),
            )
        ]


def view(kind: str = "month", anchor: dt.date | None = None) -> dict:
    """
    Expenses and dashboard numbers for one month or one week.

    Average per day uses the days so far for the current period, every day for past periods.
    The comparison with the previous period uses the same number of days, so a half-finished period is fair.

    :param kind: 'month' or 'week'
    :param anchor: Any day inside the period, defaults to today
    :return: Dictionary with categories, expenses and summary
    """
    today = clock.today()
    first, last, prev_first, prev_last = _period(kind, anchor or today)
    cats = categories()
    rows = _rows(first, last)
    total = sum(r["amount_cents"] for r in rows)
    length = (last - first).days + 1

    by_cat = {c["id"]: {"category_id": c["id"], "total_cents": 0, "count": 0, "budget_cents": c["budget_cents"]} for c in cats}
    daily = {(first + dt.timedelta(days=i)).isoformat(): {} for i in range(length)}
    for r in rows:
        b = by_cat.setdefault(
            r["category_id"], {"category_id": r["category_id"], "total_cents": 0, "count": 0, "budget_cents": None}
        )
        b["total_cents"] += r["amount_cents"]
        b["count"] += 1
        day = daily[r["date"]]
        day[r["category_id"]] = day.get(r["category_id"], 0) + r["amount_cents"]
    days = [{"date": d, "total_cents": sum(v.values()), "by_category": v} for d, v in daily.items()]

    if last < today:
        days_counted = length
    elif first > today:
        days_counted = 0
    else:
        days_counted = (today - first).days + 1

    prev_rows = _rows(prev_first, prev_last)
    prev_total = sum(r["amount_cents"] for r in prev_rows)
    if last < today:  # a finished period is compared with the whole previous one
        prev_same_days = prev_total
    else:
        cut = (prev_first + dt.timedelta(days=days_counted - 1)).isoformat()
        prev_same_days = sum(r["amount_cents"] for r in prev_rows if r["date"] <= cut) if days_counted else 0
    if kind == "week":  # budgets are monthly: pro-rate them to a week
        for b in by_cat.values():
            if b["budget_cents"]:
                b["budget_cents"] = round(b["budget_cents"] * 7 / 30.44)

    budgets = [b["budget_cents"] for b in by_cat.values() if b["budget_cents"]]
    return {
        "kind": kind,
        "start": first.isoformat(),
        "end": last.isoformat(),
        "month": first.strftime("%Y-%m"),
        "today": today.isoformat(),
        "categories": cats,
        "expenses": rows,
        "summary": {
            "total_cents": total,
            "count": len(rows),
            "by_category": sorted(by_cat.values(), key=lambda b: -b["total_cents"]),
            "daily": days,
            "days_counted": days_counted,
            "avg_per_day_cents": round(total / days_counted) if days_counted else None,
            "top_days": sorted((d for d in days if d["total_cents"]), key=lambda d: -d["total_cents"])[:3],
            "prev_start": prev_first.isoformat(),
            "prev_end": prev_last.isoformat(),
            "prev_total_cents": prev_total,
            "prev_same_days_cents": prev_same_days,
            "same_days_cents": sum(d["total_cents"] for d in days[:days_counted]) if days_counted else total,
            "budget_total_cents": sum(budgets) or None,
        },
    }


def month_view(month: str | None = None) -> dict:
    """
    Expenses and dashboard numbers for one month.

    :param month: 'YYYY-MM', defaults to the current month
    :return: See view()
    """
    return view("month", dt.date.fromisoformat(month + "-01") if month else None)


def home_summary() -> dict:
    """
    Expense numbers for the Home page: today's expenses and this month at a glance.

    :return: Dictionary for the Home expenses card
    """
    m = view("month")
    today = m["today"]
    s = m["summary"]
    budgeted = [b for b in s["by_category"] if b["budget_cents"]]
    return {
        "today": today,
        "categories": m["categories"],
        "today_items": [e for e in m["expenses"] if e["date"] == today],
        "today_cents": next(d["total_cents"] for d in s["daily"] if d["date"] == today),
        "month": m["month"],
        "month_cents": s["total_cents"],
        "avg_per_day_cents": s["avg_per_day_cents"],
        "prev_same_days_cents": s["prev_same_days_cents"],
        "days_counted": s["days_counted"],
        "top_categories": [b for b in s["by_category"] if b["total_cents"]][:3],
        "budget_left_cents": sum(b["budget_cents"] - b["total_cents"] for b in budgeted) if budgeted else None,
        "last7": s["daily"][max(0, s["days_counted"] - 7) : s["days_counted"]],
    }


def to_csv(month: str | None = None) -> str:
    """
    Expenses as CSV (one month, or everything).

    :param month: 'YYYY-MM', or None for all expenses
    :return: CSV text
    """
    with db.connect() as conn:
        q = (
            "SELECT e.date, c.name category, e.amount_cents, e.note FROM expenses e "
            "LEFT JOIN expense_categories c ON c.id = e.category_id"
        )
        rows = conn.execute(
            q + (" WHERE substr(e.date, 1, 7) = ?" if month else "") + " ORDER BY e.date, e.id", (month,) if month else ()
        ).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "category", "amount_eur", "note"])
    for r in rows:
        d = dt.date.fromisoformat(r["date"])
        w.writerow([f"{d:%d/%m/%Y}", r["category"] or "", f"{r['amount_cents'] / 100:.2f}", r["note"] or ""])
    return buf.getvalue()
