"""
Database structure: the frozen version-1 schema, migrations, and the check that compares the server's database
with what the code expects.

The point: a change to the database structure must reach databases that already exist (the server's), not only
brand-new ones. Every other test starts from an empty database, so without these tests a change made by editing
db.SCHEMA would pass CI and then fail on the server with "no such column".
"""

import sqlite3
from pathlib import Path

import pytest

from gapa import db

FROZEN_V1 = Path(__file__).parent / "fixtures" / "schema_v1.sql"
SAMPLE_VALUES = {"INTEGER": 1, "REAL": 1.5, "TEXT": "x"}


def old_database(path: Path, rows_per_table: int = 3) -> dict[str, int]:
    """
    Make a database the way an older GAPA left it: the frozen version-1 structure, never versioned, with rows.

    :param path: Where to create it
    :param rows_per_table: Rows to put in every table
    :return: Row count per table
    """
    conn = sqlite3.connect(path)
    conn.executescript(FROZEN_V1.read_text())
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for table in tables:
        cols = list(conn.execute(f"PRAGMA table_info('{table}')"))  # (cid, name, type, notnull, default, pk)
        for i in range(rows_per_table):
            names = [c[1] for c in cols]
            values = [(f"{SAMPLE_VALUES.get(c[2], 'x')}-{i}" if c[2] == "TEXT" else SAMPLE_VALUES.get(c[2], 1) + i) for c in cols]
            conn.execute(f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})", values)
    conn.commit()
    counts = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}
    conn.close()
    return counts


def test_schema_is_frozen():
    """db.SCHEMA must still build exactly version 1. To change the structure, add a migration instead."""
    from_code = sqlite3.connect(":memory:")
    from_code.executescript(db.SCHEMA)
    frozen = sqlite3.connect(":memory:")
    frozen.executescript(FROZEN_V1.read_text())
    assert db.structure(from_code) == db.structure(frozen), (
        "db.SCHEMA was edited. Existing databases (the server's) will never see that change. "
        "Put SCHEMA back and append the change to db.MIGRATIONS instead."
    )


def test_old_database_upgrades_to_the_current_structure_and_keeps_every_row(tmp_path: Path):
    path = tmp_path / "old.db"
    before = old_database(path)
    conn = sqlite3.connect(path)
    assert db.migrate(conn) == db.SCHEMA_VERSION
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert db.structure(conn) == db.expected_structure()
    for table, count in before.items():
        if table in db.structure(conn):  # a migration may have renamed a table on purpose
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == count, f"{table} lost rows"


def test_new_database_gets_the_current_structure(tmp_path: Path):
    with db.connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert db.check() == []


def test_migrate_twice_changes_nothing(tmp_path: Path):
    conn = sqlite3.connect(tmp_path / "x.db")
    db.migrate(conn)
    first = db.structure(conn)
    assert db.migrate(conn) == db.SCHEMA_VERSION
    assert db.structure(conn) == first


def test_a_new_migration_reaches_an_old_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def v2_mood(conn: sqlite3.Connection) -> None:
        """Add mood."""
        conn.execute("ALTER TABLE weekly_checkin ADD COLUMN mood INTEGER")

    monkeypatch.setattr(db, "MIGRATIONS", [v2_mood])
    monkeypatch.setattr(db, "SCHEMA_VERSION", 2)
    path = tmp_path / "old.db"
    before = old_database(path)
    conn = sqlite3.connect(path)
    assert db.migrate(conn) == 2
    assert "mood" in [c[1] for c in conn.execute("PRAGMA table_info('weekly_checkin')")]
    assert conn.execute("SELECT count(*) FROM weekly_checkin").fetchone()[0] == before["weekly_checkin"]


def test_a_failing_migration_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def v2_ok(conn: sqlite3.Connection) -> None:
        conn.execute("ALTER TABLE weekly_checkin ADD COLUMN mood INTEGER")

    def v3_broken(conn: sqlite3.Connection) -> None:
        conn.execute("ALTER TABLE no_such_table ADD COLUMN x INTEGER")

    monkeypatch.setattr(db, "MIGRATIONS", [v2_ok, v3_broken])
    monkeypatch.setattr(db, "SCHEMA_VERSION", 3)
    path = tmp_path / "old.db"
    old_database(path)
    conn = sqlite3.connect(path)
    with pytest.raises(sqlite3.OperationalError):
        db.migrate(conn)
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0  # still unversioned
    assert "mood" not in [c[1] for c in conn.execute("PRAGMA table_info('weekly_checkin')")]  # v2 rolled back too


def test_check_reports_a_missing_column(monkeypatch: pytest.MonkeyPatch):
    with db.connect():
        pass  # create the real (test) database at the current version

    def v2_mood(conn: sqlite3.Connection) -> None:
        conn.execute("ALTER TABLE weekly_checkin ADD COLUMN mood INTEGER")

    # The code now expects a column the database doesn't have, as if the migration had never run
    current = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS, v2_mood])
    monkeypatch.setattr(db, "SCHEMA_VERSION", current + 1)
    db._migrated.add(str(db.DB_FILE))  # pretend this process already migrated it
    problems = db.check()
    assert "weekly_checkin: missing column mood" in problems
    assert any(f"version {current}," in p for p in problems)


def test_newer_database_is_left_alone(tmp_path: Path):
    """Code rolled back to an older version must not lower the database's version or touch its structure."""
    conn = sqlite3.connect(tmp_path / "x.db")
    db.migrate(conn)
    conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    assert db.migrate(conn) == db.SCHEMA_VERSION + 1
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION + 1
