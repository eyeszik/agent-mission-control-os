"""Is the production database at the schema this release was built for?

``schema_expectations.json`` names, for every migration, the objects whose presence shows that it ran. Each
migration is applied in one transaction, so a few objects per file are enough: its tables, the columns it adds to
an older table, or, for a file that only changes constraints, functions or indexes, those. The file is generated
from a clean replay by ``scripts/schema_expectations.py`` and a test fails when it falls behind the migrations.

Read only. SQLite creates its schema in process, so there is nothing to compare.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from services.langgraph.persistence.database import is_postgres, transaction

EXPECTATIONS = Path(__file__).with_name("schema_expectations.json")

# One row per object, as the same "kind:name" strings the expectations use. pg_catalog, unlike
# information_schema, also lists objects the connected role has no privilege on.
_PRESENT = """
SELECT 'table:' || c.relname AS object FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'amc' AND c.relkind IN ('r', 'p')
UNION ALL
SELECT 'column:' || c.relname || '.' || a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'amc' AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
UNION ALL
SELECT 'index:' || c.relname FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'amc' AND c.relkind = 'i'
UNION ALL
SELECT 'function:' || p.proname FROM pg_proc p
  JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'amc'
UNION ALL
SELECT 'constraint:' || c.relname || '.' || k.conname || ':' || pg_get_constraintdef(k.oid) FROM pg_constraint k
  JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'amc'
"""


@lru_cache(maxsize=1)
def expected_objects() -> dict[str, list[str]]:
    return json.loads(EXPECTATIONS.read_text(encoding="utf-8"))["migrations"]


def present_objects(db: Any) -> set[str]:
    return {row["object"] for row in db.execute(_PRESENT).fetchall()}


def missing_migrations(db: Any) -> list[str]:
    """Migrations of this release with at least one expected object absent, in filename order."""
    present = present_objects(db)
    return [name for name, objects in expected_objects().items() if not present.issuperset(objects)]


def schema_errors() -> list[str]:
    """Secret-free readiness errors: empty when the database has every migration this release needs."""
    if not is_postgres():
        return []
    with transaction() as db:
        missing = missing_migrations(db)
    if not missing:
        return []
    total = len(expected_objects())
    return [f"database schema is behind this release: {len(missing)} of {total} migrations are not applied "
            f"(first: {missing[0]})"]


__all__ = ["EXPECTATIONS", "expected_objects", "missing_migrations", "present_objects", "schema_errors"]
