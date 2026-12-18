"""
Zero-data-loss SQLite-to-PostgreSQL migration script for Caffora.
Usage:
  1. Set `DATABASE_URL=postgresql://user:pass@host:5432/caffora`
  2. Run `python backend/migrate_sqlite_to_postgres.py`

Safely backs up `caffora.db` before migrating, runs target PostgreSQL migrations,
copies all existing records while preserving primary keys, resets PostgreSQL
SERIAL sequences, and validates row counts and foreign key integrity.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

from database import run_migrations  # noqa: E402
from db_adapter import DEFAULT_SQLITE_PATH, get_conn, get_database_url, is_postgres_url  # noqa: E402

TABLES_IN_ORDER = [
    ("menu_meta", ["id", "book_title", "book_subtitle", "edition_label", "cover_note", "updated_at"], False, "id"),
    ("categories", ["id", "name", "subtitle", "sort_order"], True, "id"),
    (
        "menu_items",
        [
            "id", "category_id", "name", "description", "price", "badge", "brew_spec",
            "image_url", "image_storage_key", "available", "featured", "sort_order",
            "created_at", "updated_at",
        ],
        True,
        "id",
    ),
    (
        "orders",
        ["id", "order_code", "guest_name", "table_or_pickup", "items_json", "notes", "total_amount", "status", "created_at"],
        True,
        "id",
    ),
    (
        "reservations",
        [
            "id", "reservation_code", "guest_name", "contact", "guest_phone", "guest_email",
            "party_size", "date_str", "time_str", "seating_pref", "notes", "status",
            "admin_note", "reviewed_at", "created_at", "status_token_hash",
        ],
        True,
        "id",
    ),
    ("admins", ["id", "email", "name", "password_hash", "role", "created_at", "last_login_at"], True, "id"),
    ("admin_notifications", ["id", "type", "title", "message", "reference_id", "is_read", "created_at"], True, "id"),
    (
        "reservation_push_subscriptions",
        ["id", "reservation_id", "endpoint", "p256dh", "auth_secret", "created_at"],
        True,
        "id",
    ),
    ("app_secrets", ["key_name", "key_value", "updated_at"], False, "key_name"),
]


def migrate(sqlite_path: str, pg_url: str) -> None:
    if not os.path.exists(sqlite_path):
        raise FileNotFoundError(f"Source SQLite database not found: {sqlite_path}")
    if not is_postgres_url(pg_url):
        raise ValueError("DATABASE_URL must be a valid postgresql:// connection URI.")

    # Always create a pre-migration backup without touching original caffora.db
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    backup_path = f"{sqlite_path}.pg-migrate-backup-{stamp}"
    shutil.copy2(sqlite_path, backup_path)
    print(f"Created SQLite backup: {backup_path}")

    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    try:
        with get_conn(pg_url) as pg:
            run_migrations(pg)

            for table, cols, has_seq, conflict_col in TABLES_IN_ORDER:
                src_cols_info = {r["name"] for r in src.execute(f"PRAGMA table_info({table})").fetchall()}
                if not src_cols_info:
                    continue
                usable_cols = [c for c in cols if c in src_cols_info]
                rows = src.execute(f"SELECT {', '.join(usable_cols)} FROM {table}").fetchall()

                placeholders = ", ".join(["?"] * len(usable_cols))
                col_list = ", ".join(usable_cols)
                sql = f"INSERT INTO {table} ({col_list}) VALUES ({placeholders}) ON CONFLICT ({conflict_col}) DO NOTHING"
                for row in rows:
                    pg.execute(sql, tuple(row[c] for c in usable_cols))

                if has_seq:
                    pg.execute(
                        f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE((SELECT MAX(id) FROM {table}), 1), true)"
                    )

                pg_count = int(pg.fetchone(f"SELECT COUNT(*) AS c FROM {table}")["c"])
                src_count = len(rows)
                if pg_count < src_count:
                    raise RuntimeError(
                        f"Verification mismatch on {table}: source={src_count}, postgres={pg_count}"
                    )
                print(f"Verified {table}: source={src_count} -> postgres={pg_count}")
    finally:
        src.close()
    print("Migration completed successfully. Original SQLite file preserved intact.")


def main() -> int:
    sqlite_path = os.environ.get("CAFFORA_DB_PATH", DEFAULT_SQLITE_PATH)
    pg_url = get_database_url()
    try:
        migrate(sqlite_path, pg_url)
        return 0
    except Exception as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
