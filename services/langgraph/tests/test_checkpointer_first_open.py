"""The API and the worker may open the checkpoint store for the first time at the same moment, on SQLite."""

from __future__ import annotations

import importlib.util
import sqlite3
import threading

import pytest

from services.langgraph.persistence import checkpoints

ROUNDS = 120


@pytest.fixture(autouse=True)
def on_sqlite(monkeypatch):
    monkeypatch.setenv("AMC_DATABASE_BACKEND", "sqlite")


def _process(path) -> object:
    """A separate copy of the module, with its own lock and connection, as another process has."""
    spec = importlib.util.spec_from_file_location("checkpoints_copy", checkpoints.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.DB_PATH = str(path)
    return module


def _open_together(modules: list) -> list[str]:
    ready, errors = threading.Barrier(len(modules)), []

    def first_open(module) -> None:
        ready.wait()
        try:
            module.get_checkpointer().setup()
        except sqlite3.OperationalError as exc:
            errors.append(str(exc))

    threads = [threading.Thread(target=first_open, args=(module,)) for module in modules]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return errors


def test_two_processes_can_open_it_first_at_the_same_moment(tmp_path):
    refused = []
    api, worker = _process(tmp_path), _process(tmp_path)
    for n in range(ROUNDS):
        api.DB_PATH = worker.DB_PATH = str(tmp_path / f"{n}.db")
        refused += _open_together([api, worker])
        api.close_checkpointer()
        worker.close_checkpointer()
    assert not refused, f"first open refused {len(refused)} time(s) in {ROUNDS}: {refused[0]}"


class _Refusing:
    """A connection whose switch to WAL is refused ``times`` times before it works."""

    def __init__(self, times: int, message: str = "database is locked") -> None:
        self.times, self.message, self.asked = times, message, 0

    def execute(self, _sql: str) -> None:
        self.asked += 1
        if self.asked <= self.times:
            raise sqlite3.OperationalError(self.message)


def test_a_refused_switch_is_tried_again():
    conn = _Refusing(3)
    checkpoints._switch_to_wal(conn)
    assert conn.asked == 4


def test_a_file_that_stays_locked_is_still_an_error(tmp_path, monkeypatch):
    """It gives up, keeps nothing half open, and works once the file is free."""
    module = _process(tmp_path / "held.db")
    monkeypatch.setattr(module, "_WAL_WAIT_SECONDS", 0.05)
    holder = sqlite3.connect(module.DB_PATH, isolation_level=None)
    real, opened = sqlite3.connect, []

    def connect(*args, **kwargs):
        opened.append(real(*args, **kwargs))
        return opened[-1]

    holder.execute("BEGIN EXCLUSIVE")
    monkeypatch.setattr(module.sqlite3, "connect", connect)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        module.get_checkpointer()
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        opened[0].execute("SELECT 1")
    holder.execute("ROLLBACK")
    holder.close()
    module.get_checkpointer().setup()
    module.close_checkpointer()


def test_any_other_error_is_not_retried():
    conn = _Refusing(3, "attempt to write a readonly database")
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        checkpoints._switch_to_wal(conn)
    assert conn.asked == 1
