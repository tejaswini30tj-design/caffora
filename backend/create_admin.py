"""
CLI tool to create or update the Caffora cafe owner administrator account.
Run locally in VS Code terminal: `python backend/create_admin.py`
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

from auth import hash_password, utc_iso  # noqa: E402
from database import init_db  # noqa: E402
from db_adapter import get_conn  # noqa: E402


def upsert_admin(email: str, name: str, password: str) -> None:
    clean_email = email.strip().lower()
    clean_name = name.strip() or "Caffora Owner"
    if "@" not in clean_email or len(clean_email) < 5:
        raise ValueError("Please provide a valid administrator email address.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")

    init_db()
    pw_hash = hash_password(password)
    now = utc_iso()

    with get_conn() as db:
        existing = db.fetchone("SELECT id FROM admins WHERE email = ?", (clean_email,))
        if existing:
            db.execute(
                "UPDATE admins SET name = ?, password_hash = ? WHERE id = ?",
                (clean_name, pw_hash, existing["id"]),
            )
            print(f"Updated owner account: {clean_email}")
        else:
            db.insert(
                """
                INSERT INTO admins (email, name, password_hash, role, created_at, last_login_at)
                VALUES (?, ?, ?, 'owner', ?, '')
                """,
                (clean_email, clean_name, pw_hash, now),
            )
            print(f"Created owner account: {clean_email}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Create or update the Caffora Owner Admin.")
    parser.add_argument("--email", help="Owner email address")
    parser.add_argument("--name", default="Caffora Owner", help="Owner display name")
    parser.add_argument("--password", help="Owner password (min 8 chars)")
    args = parser.parse_args()

    email = args.email or input("Owner Email: ").strip()
    name = args.name
    if not args.email:
        entered_name = input("Owner Name [Caffora Owner]: ").strip()
        if entered_name:
            name = entered_name
    password = args.password or getpass.getpass("Owner Password (min 8 chars): ")

    try:
        upsert_admin(email, name, password)
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
