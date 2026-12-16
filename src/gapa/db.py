"""SQLite database: connection helper and schema."""

import sqlite3

from gapa.paths import DB_FILE, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    start TEXT NOT NULL,              -- ISO datetime, local Athens time
    end TEXT,
    all_day INTEGER NOT NULL DEFAULT 0,
    location TEXT,
    notes TEXT,
    remind_minutes TEXT NOT NULL DEFAULT '[1440, 60, 10]',  -- JSON list
    notified TEXT NOT NULL DEFAULT '[]'                     -- JSON list of offsets already sent
);
CREATE TABLE IF NOT EXISTS api_usage (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    job TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tok INTEGER NOT NULL,
    output_tok INTEGER NOT NULL,
    cache_read_tok INTEGER NOT NULL DEFAULT 0,
    cache_write_tok INTEGER NOT NULL DEFAULT 0,
    web_searches INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cc_messages (  -- usage imported from Claude Code session logs
    msg_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,                 -- Athens local ISO time
    model TEXT NOT NULL,
    input_tok INTEGER NOT NULL,
    output_tok INTEGER NOT NULL,
    cache_read_tok INTEGER NOT NULL,
    cache_write_tok INTEGER NOT NULL,
    web_searches INTEGER NOT NULL,
    cost_usd REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS cc_messages_ts ON cc_messages (ts);
CREATE TABLE IF NOT EXISTS cc_sessions (
    session_id TEXT PRIMARY KEY,
    project TEXT,
    title TEXT
);
CREATE TABLE IF NOT EXISTS weekly_checkin (
    week_id TEXT PRIMARY KEY,         -- e.g. 2026-W51
    stress_free INTEGER, happy INTEGER, physical INTEGER,
    social INTEGER, unexpected INTEGER,
    weight_kg REAL, times_out INTEGER,
    psychologist INTEGER, dnd INTEGER,
    toastmasters INTEGER, tm_speech INTEGER, tm_role TEXT,
    main_location TEXT,
    submitted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS diary (
    id INTEGER PRIMARY KEY,
    week_id TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS digests (
    week_id TEXT PRIMARY KEY,
    markdown TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bus_checks (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    found INTEGER NOT NULL,
    summary TEXT,
    sources TEXT
);
CREATE TABLE IF NOT EXISTS fx_rates (
    date TEXT PRIMARY KEY,
    usd_to_eur REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS gyms (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS gym_exercises (  -- per gym, since machines differ between gyms
    id INTEGER PRIMARY KEY,
    gym_id INTEGER NOT NULL,
    muscle TEXT NOT NULL,             -- chest, shoulders, triceps, back, biceps, legs, abs
    name TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0  -- hidden from the page, history kept
);
CREATE TABLE IF NOT EXISTS gym_sessions (   -- one "Save session" of one exercise; never overwritten
    id INTEGER PRIMARY KEY,
    exercise_id INTEGER NOT NULL,
    date TEXT NOT NULL,               -- ISO date
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS gym_sessions_ex ON gym_sessions (exercise_id, date);
CREATE TABLE IF NOT EXISTS gym_sets (
    session_id INTEGER NOT NULL,
    idx INTEGER NOT NULL,             -- 1-based set number
    kg REAL NOT NULL,
    reps INTEGER,                     -- optional
    PRIMARY KEY (session_id, idx)
);
CREATE TABLE IF NOT EXISTS expense_categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    emoji TEXT NOT NULL,
    color TEXT NOT NULL,              -- CSS hex colour
    position INTEGER NOT NULL DEFAULT 0,
    budget_cents INTEGER              -- optional monthly budget
);
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY,
    date TEXT NOT NULL,               -- ISO date
    amount_cents INTEGER NOT NULL,    -- whole cents, so totals never drift from rounding
    category_id INTEGER NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS expenses_date ON expenses (date);
CREATE TABLE IF NOT EXISTS papers (
    arxiv_id TEXT PRIMARY KEY,
    week_id TEXT NOT NULL,            -- week it was picked
    title TEXT NOT NULL,
    authors TEXT NOT NULL,            -- JSON list
    orgs TEXT NOT NULL,               -- JSON list (labs / affiliations found)
    abstract TEXT NOT NULL,
    source_text TEXT NOT NULL,        -- abstract + introduction, what the model read
    published TEXT,
    upvotes INTEGER NOT NULL DEFAULT 0,
    citations INTEGER,
    score REAL NOT NULL,
    reasons TEXT NOT NULL,            -- JSON list of why it was picked
    summary TEXT,                     -- JSON, NULL while the batch is running
    status TEXT NOT NULL DEFAULT 'pending',  -- pending -> unread -> read -> quizzed
    created_at TEXT NOT NULL,
    read_at TEXT,
    quizzed_at TEXT
);
CREATE TABLE IF NOT EXISTS paper_quizzes (
    arxiv_id TEXT PRIMARY KEY,
    quiz TEXT NOT NULL,               -- JSON
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_attempts (
    id INTEGER PRIMARY KEY,
    arxiv_id TEXT NOT NULL,
    result TEXT NOT NULL,             -- JSON: answers, per-question feedback
    score INTEGER NOT NULL,
    max_score INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_reviews (  -- wrong answers that come back a week later
    id INTEGER PRIMARY KEY,
    arxiv_id TEXT NOT NULL,
    q_index INTEGER NOT NULL,
    due TEXT NOT NULL,                -- ISO date
    done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS kv (          -- small key/value state (last tick, snoozes, ...)
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS task_runs (   -- "did task X already run for period Y?"
    task TEXT NOT NULL,
    period TEXT NOT NULL,
    ts TEXT NOT NULL,
    PRIMARY KEY (task, period)
);
"""


def kv_get(key: str, default: str | None = None) -> str | None:
    """
    Read a value from the key/value table.

    :param key: Key name
    :param default: Value returned when the key is missing
    :return: Stored value or default
    """
    with connect() as conn:
        r = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return r["value"] if r else default


def kv_set(key: str, value: str) -> None:
    """
    Write a value to the key/value table.

    :param key: Key name
    :param value: Value to store
    :return: None
    """
    with connect() as conn:
        conn.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value)
        )


def connect() -> sqlite3.Connection:
    """
    Open the GAPA database, creating the schema if needed.

    :return: SQLite connection with dict-like rows
    """
    ensure_dirs()
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn
