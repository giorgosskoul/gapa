"""
SQLite database: connection helper, schema and migrations.

How to change the database structure (read this before touching SCHEMA):

- SCHEMA is frozen: it is version 1, the structure every existing database already has. Never edit it.
- To change anything (a new table, a new column, an index, renaming, moving data), append a function to
  MIGRATIONS. Each database runs every migration it hasn't run yet, once, in order, at the next connection,
  and records how far it got in SQLite's `PRAGMA user_version`.
- Prefer additive changes (new tables, new nullable columns or columns with a DEFAULT): older code keeps working
  with them, so a rollback is safe. Never DROP data in the same change that stops using it.
- tests/test_db.py fails if SCHEMA was edited instead, or if a migration loses rows.

Example, appended to MIGRATIONS:

    def _v2_checkin_mood(conn: sqlite3.Connection) -> None:
        '''Weekly check-in: add a 1-5 mood score.'''
        conn.execute("ALTER TABLE weekly_checkin ADD COLUMN mood INTEGER")
"""

import sqlite3
import threading
from collections.abc import Callable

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


Migration = Callable[[sqlite3.Connection], None]


def _v2_gym_phases(conn: sqlite3.Connection) -> None:
    """Gym: training phase history (cut, bulk, maintain), one row per day it was changed."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS gym_phases ("
        "date TEXT PRIMARY KEY, "  # ISO date the phase started
        "phase TEXT NOT NULL, "  # cut, bulk or maintain
        "created_at TEXT NOT NULL)"
    )


# Migration i (0-based) upgrades the database from version i + 1 to version i + 2. Append only; never edit or remove.
MIGRATIONS: list[Migration] = [_v2_gym_phases]

SCHEMA_VERSION = 1 + len(MIGRATIONS)

_migrated: set[str] = set()  # database files already brought up to date by this process
_migrate_lock = threading.Lock()


def migrate(conn: sqlite3.Connection) -> int:
    """
    Bring the database up to SCHEMA_VERSION: create the version-1 tables, then run the missing migrations.

    Safe when several processes start at once (the web app and the every-minute tick): the migrations run inside
    one write transaction, and the version is read again once the lock is held.

    :param conn: Open connection
    :return: The database's version afterwards
    """
    conn.executescript(SCHEMA)  # version 1; "IF NOT EXISTS" makes this a no-op on existing databases
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= SCHEMA_VERSION:
        if version > SCHEMA_VERSION:
            print(f"[gapa db] database is version {version}, newer than this code ({SCHEMA_VERSION}): was the code rolled back?")
        return version
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:  # another process got there first while we waited for the lock
            conn.rollback()
            return version
        version = max(version, 1)  # 0 = never versioned = version 1
        for number in range(version, SCHEMA_VERSION):
            MIGRATIONS[number - 1](conn)
            print(f"[gapa db] migrated to version {number + 1}: {MIGRATIONS[number - 1].__doc__ or ''}".strip())
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return SCHEMA_VERSION


def connect() -> sqlite3.Connection:
    """
    Open the GAPA database, creating or upgrading its structure the first time this process opens it.

    :return: SQLite connection with dict-like rows
    """
    ensure_dirs()
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    if str(DB_FILE) not in _migrated:
        with _migrate_lock:
            if str(DB_FILE) not in _migrated:
                migrate(conn)
                _migrated.add(str(DB_FILE))
    return conn


def structure(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    """
    Describe a database's tables, columns and indexes, to compare two databases.

    :param conn: Open connection
    :return: {"table name": [(column name, type, not null, default, primary key), ...], "index:name": [...]}
    """
    out: dict[str, list[tuple]] = {}
    for row in conn.execute("SELECT type, name, tbl_name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"):
        kind, name, table = row[0], row[1], row[2]
        if kind == "table":
            out[name] = [tuple(c)[1:] for c in conn.execute(f"PRAGMA table_info('{name}')")]
        elif kind == "index":
            out[f"index:{name}"] = [(table, *(c[2] for c in conn.execute(f"PRAGMA index_info('{name}')")))]
    return out


def expected_structure() -> dict[str, list[tuple]]:
    """
    The structure a fully up-to-date database should have: version 1 plus every migration, built in memory.

    :return: Same shape as structure()
    """
    mem = sqlite3.connect(":memory:")
    try:
        migrate(mem)
        return structure(mem)
    finally:
        mem.close()


def check() -> list[str]:
    """
    Compare the real database with expected_structure().

    :return: Human-readable differences; empty when the database matches the code
    """
    with connect() as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        actual = structure(conn)
    expected = expected_structure()
    problems = [f"database is version {version}, the code expects {SCHEMA_VERSION}"] if version != SCHEMA_VERSION else []
    for name, cols in expected.items():
        if name not in actual:
            problems.append(f"missing {name}")
            continue
        have = {c[0]: c for c in actual[name]}
        for col in cols:
            if col[0] not in have:
                problems.append(f"{name}: missing column {col[0]}")
            elif have[col[0]] != col:
                problems.append(f"{name}.{col[0]}: is {have[col[0]][1:]}, the code expects {col[1:]}")
    return problems
