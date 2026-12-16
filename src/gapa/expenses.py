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
            conn.executemany("INSERT INTO expense_categories (name, description, emoji, color, position) "
                             "VALUES (?, ?, ?, ?, ?)", [(*c, i) for i, c in enumerate(DEFAULT_CATEGORIES)])


def categories() -> list[dict]:
    """
    All categories in display order.

    :return: List of category dictionaries
    """
    ensure_categories()
    with db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT id, name, description, emoji, color, budget_cents "
                                              "FROM expense_categories ORDER BY position, id")]


def create_category(c: CategoryIn) -> dict:
    """
    Add a category at the end.

    :param c: Category data
    :return: The new category
    """
    with db.connect() as conn:
        pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM expense_categories").fetchone()[0]
        cur = conn.execute("INSERT INTO expense_categories (name, description, emoji, color, position, budget_cents) "
                           "VALUES (?, ?, ?, ?, ?, ?)", (c.name, c.description, c.emoji, c.color, pos, c.budget_cents))
    return {"id": cur.lastrowid, **c.model_dump()}


def update_category(cat_id: int, c: CategoryIn) -> bool:
    """
    Change a category.

    :param cat_id: Category id
    :param c: New data
    :return: True if it exists
    """
    with db.connect() as conn:
        return conn.execute("UPDATE expense_categories SET name = ?, description = ?, emoji = ?, color = ?, "
                            "budget_cents = ? WHERE id = ?",
                            (c.name, c.description, c.emoji, c.color, c.budget_cents, cat_id)).rowcount == 1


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
        cur = conn.execute("INSERT INTO expenses (date, amount_cents, category_id, note, created_at) VALUES (?, ?, ?, ?, ?)",
                           (e.date.isoformat(), e.amount_cents, e.category_id, (e.note or "").strip() or None,
                            clock.now().isoformat(timespec="seconds")))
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
        return conn.execute("UPDATE expenses SET date = ?, amount_cents = ?, category_id = ?, note = ? WHERE id = ?",
                            (e.date.isoformat(), e.amount_cents, e.category_id, (e.note or "").strip() or None,
                             exp_id)).rowcount == 1


def delete(exp_id: int) -> bool:
    """
    Delete an expense.

    :param exp_id: Expense id
    :return: True if it existed
    """
    with db.connect() as conn:
        return conn.execute("DELETE FROM expenses WHERE id = ?", (exp_id,)).rowcount == 1


def _bounds(month: str) -> tuple[dt.date, dt.date]:
    """
    First and last day of a month.

    :param month: 'YYYY-MM'
    :return: (first, last)
    """
    y, m = map(int, month.split("-"))
    return dt.date(y, m, 1), dt.date(y, m, calendar.monthrange(y, m)[1])


def _prev_month(month: str) -> str:
    """
    The month before.

    :param month: 'YYYY-MM'
    :return: 'YYYY-MM'
    """
    first, _ = _bounds(month)
    return (first - dt.timedelta(days=1)).strftime("%Y-%m")


def _rows(month: str) -> list[dict]:
    """
    Expenses of a month, oldest first.

    :param month: 'YYYY-MM'
    :return: List of expense dictionaries
    """
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, date, amount_cents, category_id, note FROM expenses WHERE substr(date, 1, 7) = ? ORDER BY date, id",
            (month,))]


def month_view(month: str | None = None) -> dict:
    """
    Expenses and dashboard numbers for one month.

    Average per day uses the days so far for the current month, every day for past months.
    The comparison with last month uses the same number of days, so a half-finished month is fair.

    :param month: 'YYYY-MM', defaults to the current month
    :return: Dictionary with categories, expenses and summary
    """
    today = clock.today()
    month = month or today.strftime("%Y-%m")
    first, last = _bounds(month)
    cats = categories()
    rows = _rows(month)
    total = sum(r["amount_cents"] for r in rows)

    by_cat = {c["id"]: {"category_id": c["id"], "total_cents": 0, "count": 0, "budget_cents": c["budget_cents"]} for c in cats}
    daily = {(first + dt.timedelta(days=i)).isoformat(): {} for i in range(last.day)}
    for r in rows:
        b = by_cat.setdefault(r["category_id"], {"category_id": r["category_id"], "total_cents": 0, "count": 0, "budget_cents": None})
        b["total_cents"] += r["amount_cents"]
        b["count"] += 1
        day = daily[r["date"]]
        day[r["category_id"]] = day.get(r["category_id"], 0) + r["amount_cents"]
    days = [{"date": d, "total_cents": sum(v.values()), "by_category": v} for d, v in daily.items()]

    if last < today:
        days_counted = last.day
    elif first > today:
        days_counted = 0
    else:
        days_counted = today.day

    prev = _prev_month(month)
    prev_rows = _rows(prev)
    prev_total = sum(r["amount_cents"] for r in prev_rows)
    if last < today:  # a finished month is compared with the whole previous month
        prev_same_days = prev_total
    else:
        prev_same_days = sum(r["amount_cents"] for r in prev_rows if int(r["date"][8:]) <= days_counted)
    current_so_far = sum(d["total_cents"] for d in days[:days_counted]) if days_counted else total

    return {
        "month": month, "today": today.isoformat(), "categories": cats, "expenses": rows,
        "summary": {
            "total_cents": total,
            "count": len(rows),
            "by_category": sorted(by_cat.values(), key=lambda b: -b["total_cents"]),
            "daily": days,
            "days_counted": days_counted,
            "avg_per_day_cents": round(total / days_counted) if days_counted else None,
            "top_days": sorted((d for d in days if d["total_cents"]), key=lambda d: -d["total_cents"])[:3],
            "prev_month": prev,
            "prev_total_cents": prev_total,
            "prev_same_days_cents": prev_same_days,
            "same_days_cents": current_so_far,
            "budget_total_cents": sum(c["budget_cents"] or 0 for c in cats) or None,
        },
    }


def to_csv(month: str | None = None) -> str:
    """
    Expenses as CSV (one month, or everything).

    :param month: 'YYYY-MM', or None for all expenses
    :return: CSV text
    """
    with db.connect() as conn:
        q = ("SELECT e.date, c.name category, e.amount_cents, e.note FROM expenses e "
             "LEFT JOIN expense_categories c ON c.id = e.category_id")
        rows = conn.execute(q + (" WHERE substr(e.date, 1, 7) = ?" if month else "") + " ORDER BY e.date, e.id",
                            (month,) if month else ()).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "category", "amount_eur", "note"])
    for r in rows:
        d = dt.date.fromisoformat(r["date"])
        w.writerow([f"{d:%d/%m/%Y}", r["category"] or "", f"{r['amount_cents'] / 100:.2f}", r["note"] or ""])
    return buf.getvalue()
