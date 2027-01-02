"""A local read does not repeat the database setup, and nothing that could make the setup stale is missed.

``transaction()`` used to run ``init_db`` every time: a second connection, a file lock and the schema checks, which
cost more than the read itself. SQLite changes ``schema_version`` on every schema change by any process, so a database
is set up again exactly when that number, or the file itself, is not the one the setup last checked.
"""

from __future__ import annotations

import os
import sqlite3

import pytest

from services.langgraph.persistence import database, sqlite_db

INDEX = "idx_approvals_brand_os_pending"


@pytest.fixture
def setups(tmp_path, monkeypatch) -> list[str]:
    """A database of this test's own, already set up, and every later setup of it."""
    monkeypatch.setenv("AMC_DATABASE_BACKEND", "sqlite")
    monkeypatch.setattr(sqlite_db, "DB_PATH", str(tmp_path / "amc.db"))
    read()
    seen, real = [], sqlite_db.init_db
    monkeypatch.setattr(sqlite_db, "init_db", lambda: (seen.append(sqlite_db.DB_PATH), real()))
    return seen


def read() -> int:
    with database.transaction() as db:
        return db.execute("SELECT COUNT(*) AS n FROM approvals").fetchone()["n"]


def by_hand(sql: str) -> None:
    """A change from outside this process's own code, as another process or a person would make it."""
    conn = sqlite3.connect(sqlite_db.DB_PATH)
    conn.executescript(sql)
    conn.close()


def test_reads_and_writes_of_a_ready_database_do_not_set_it_up_again(setups):
    for _ in range(3):
        read()
        with database.transaction(write=True) as db:
            db.execute("DELETE FROM approvals")
    assert setups == []


def test_an_index_dropped_by_someone_else_is_back_before_the_next_read(setups):
    by_hand(f"DROP INDEX {INDEX}")
    read()
    assert len(setups) == 1
    with database.transaction() as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name = ?", (INDEX,)).fetchone()
    assert len(setups) == 1


def test_an_index_replaced_by_a_weaker_one_is_refused_every_time(setups):
    by_hand(f"DROP INDEX {INDEX}; CREATE INDEX {INDEX} ON approvals(tenant_id)")
    for _ in range(2):  # a refused setup must not be remembered as a good one
        with pytest.raises(RuntimeError, match="another definition"):
            read()


@pytest.mark.parametrize("replacement", ["empty", "restored"])
def test_another_file_at_the_same_path_is_set_up(setups, tmp_path, replacement):
    other = tmp_path / "other.db"
    if replacement == "restored":  # the same schema_version as the live file, but without the unique index
        with sqlite3.connect(sqlite_db.DB_PATH) as live:
            version = live.execute("PRAGMA schema_version").fetchone()[0]
            live.execute("VACUUM INTO ?", (str(other),))
        with sqlite3.connect(other) as conn:
            conn.execute(f"DROP INDEX {INDEX}")
            conn.execute(f"PRAGMA schema_version = {version}")
    else:
        other.touch()
    os.replace(other, sqlite_db.DB_PATH)
    assert read() == 0
    assert len(setups) == 1
    with database.transaction() as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name = ?", (INDEX,)).fetchone()
