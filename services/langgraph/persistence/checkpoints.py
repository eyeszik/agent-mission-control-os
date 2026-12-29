from __future__ import annotations

import atexit
import sqlite3
import threading
import time
from typing import Any, Optional

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver

from services.langgraph.persistence.database import is_postgres, require_database_url
from services.langgraph.persistence.sqlite_db import DB_PATH

_SERDE = JsonPlusSerializer(allowed_msgpack_modules=[("services.langgraph.graph.models", "AgentRun")])
_WAL_WAIT_SECONDS = 5.0
_WAL_RETRY_SECONDS = 0.02
_LOCK = threading.Lock()
_CONNECTION: Optional[Any] = None
_CHECKPOINTER: Optional[Any] = None


def _switch_to_wal(conn: sqlite3.Connection) -> None:
    """SQLite can refuse this switch at once, whatever the busy timeout, while another process opens or writes the file.

    Only the first switch can collide: the mode is stored in the file."""
    deadline = time.monotonic() + _WAL_WAIT_SECONDS
    while True:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() >= deadline:
                raise
        time.sleep(_WAL_RETRY_SECONDS)


def _open_sqlite() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        _switch_to_wal(conn)
    except sqlite3.Error:
        conn.close()
        raise
    return conn


def get_checkpointer():
    global _CONNECTION, _CHECKPOINTER
    with _LOCK:
        if _CHECKPOINTER is not None:
            return _CHECKPOINTER

        if is_postgres():
            import psycopg
            from langgraph.checkpoint.postgres import PostgresSaver
            from psycopg.rows import dict_row

            conn = psycopg.connect(
                require_database_url(),
                autocommit=True,
                prepare_threshold=0,
                row_factory=dict_row,
            )
            saver = PostgresSaver(conn, serde=_SERDE)
            saver.setup()
            _CONNECTION = conn
            _CHECKPOINTER = saver
            return saver

        conn = _open_sqlite()
        _CONNECTION = conn
        _CHECKPOINTER = SqliteSaver(conn, serde=_SERDE)
        return _CHECKPOINTER


def close_checkpointer() -> None:
    global _CONNECTION, _CHECKPOINTER
    with _LOCK:
        conn = _CONNECTION
        _CONNECTION = None
        _CHECKPOINTER = None
        if conn is not None:
            conn.close()


atexit.register(close_checkpointer)
