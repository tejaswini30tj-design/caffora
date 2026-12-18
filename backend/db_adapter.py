"""
Unified database adapter for Caffora backend.
Supports SQLite for local VS Code development and PostgreSQL (DATABASE_URL)
for production deployments with consistent dict row access and parameter binding.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover - optional only if driver unavailable
    psycopg = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SQLITE_PATH = os.path.join(BASE_DIR, "caffora.db")


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def is_postgres_url(url: str | None = None) -> bool:
    u = (url if url is not None else get_database_url()).lower()
    return u.startswith("postgresql://")


class DBConnection:
    """Thin cross-driver wrapper normalizing SQLite and PostgreSQL operations."""

    def __init__(self, raw_conn: Any, is_pg: bool) -> None:
        self._conn = raw_conn
        self.is_postgres = is_pg

    def _adapt_sql(self, sql: str, has_params: bool = True) -> str:
        if not self.is_postgres:
            return sql
        # Convert SQLite `?` placeholders to psycopg `%s` outside string literals
        # and escape literal `%` characters whenever parameter binding is active.
        out: list[str] = []
        in_single = False
        i = 0
        while i < len(sql):
            ch = sql[i]
            if ch == "'":
                if in_single and i + 1 < len(sql) and sql[i + 1] == "'":
                    out.append("''")
                    i += 2
                    continue
                in_single = not in_single
                out.append(ch)
            elif ch == "?" and not in_single:
                out.append("%s")
            elif ch == "%" and has_params:
                out.append("%%")
            else:
                out.append(ch)
            i += 1
        return "".join(out)

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        if self.is_postgres:
            has_params = bool(params)
            adapted = self._adapt_sql(sql, has_params=has_params)
            return self._conn.execute(adapted, params if has_params else None)
        return self._conn.execute(sql, params)

    def insert(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        if self.is_postgres:
            has_params = bool(params)
            adapted = self._adapt_sql(sql, has_params=has_params).rstrip().rstrip(";")
            if "RETURNING" not in adapted.upper():
                adapted = f"{adapted} RETURNING id"
            row = self._conn.execute(adapted, params if has_params else None).fetchone()
            return int(row["id"])
        cur = self._conn.execute(sql, params)
        return int(cur.lastrowid)

    def fetchone(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
        row = self.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def fetchall(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        rows = self.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def table_exists(self, table_name: str) -> bool:
        if self.is_postgres:
            row = self.fetchone(
                "SELECT 1 AS ok FROM information_schema.tables WHERE table_schema = 'public' AND table_name = ?",
                (table_name,),
            )
            return row is not None
        row = self.fetchone(
            "SELECT 1 AS ok FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        )
        return row is not None

    def table_columns(self, table_name: str) -> set[str]:
        if self.is_postgres:
            rows = self.fetchall(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ?",
                (table_name,),
            )
            return {r["column_name"] for r in rows}
        rows = self.fetchall(f"PRAGMA table_info({table_name})")
        return {r["name"] for r in rows}


@contextmanager
def get_conn(db_url: str | None = None) -> Iterator[DBConnection]:
    """Open a transactional connection for either PostgreSQL or SQLite."""
    url = db_url if db_url is not None else get_database_url()
    if is_postgres_url(url):
        if psycopg is None:
            raise RuntimeError("psycopg is required when DATABASE_URL is configured.")
        raw = psycopg.connect(url, row_factory=dict_row)
        db = DBConnection(raw, is_pg=True)
        try:
            yield db
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            raw.close()
    else:
        sqlite_path = os.environ.get("CAFFORA_DB_PATH", DEFAULT_SQLITE_PATH)
        raw = sqlite3.connect(sqlite_path)
        raw.row_factory = sqlite3.Row
        raw.execute("PRAGMA foreign_keys = ON;")
        db = DBConnection(raw, is_pg=False)
        try:
            yield db
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            raw.close()
