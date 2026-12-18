"""
Authentication, Argon2 password hashing, server-side sessions, CSRF protection,
and login rate limiting for the private Caffora Owner Admin Dashboard.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Any, Callable

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from flask import g, jsonify, request

from db_adapter import get_conn

_ph = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)

SESSION_COOKIE_NAME = "caffora_admin_session"
MAX_LOGIN_ATTEMPTS = 5
RATE_LIMIT_WINDOW_MINUTES = 15


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    return (dt or utc_now()).isoformat(timespec="seconds")


def parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _secret_key() -> str:
    return os.environ.get("CAFFORA_SECRET_KEY", "caffora-dev-fallback-change-in-prod")


def hash_password(plain_password: str) -> str:
    return _ph.hash(plain_password)


def verify_password(plain_password: str, stored_hash: str) -> bool:
    try:
        return _ph.verify(stored_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def hash_session_token(raw_token: str) -> str:
    return hmac.new(
        _secret_key().encode("utf-8"),
        raw_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def session_ttl_minutes() -> int:
    try:
        return max(15, int(os.environ.get("CAFFORA_SESSION_MINUTES", "720")))
    except ValueError:
        return 720


def client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return (forwarded or request.remote_addr or "unknown")[:64]


def is_login_rate_limited(identifier: str, ip: str) -> tuple[bool, int]:
    """Check failed attempts over the recent window for either email or IP."""
    cutoff = utc_iso(utc_now() - timedelta(minutes=RATE_LIMIT_WINDOW_MINUTES))
    with get_conn() as db:
        row = db.fetchone(
            """
            SELECT COUNT(*) AS fails
            FROM login_attempts
            WHERE success = 0
              AND attempted_at >= ?
              AND (identifier = ? OR ip_address = ?)
            """,
            (cutoff, identifier.lower(), ip),
        )
        fails = int(row["fails"]) if row else 0
    return fails >= MAX_LOGIN_ATTEMPTS, max(0, MAX_LOGIN_ATTEMPTS - fails)


def record_login_attempt(identifier: str, ip: str, success: bool) -> None:
    with get_conn() as db:
        db.insert(
            """
            INSERT INTO login_attempts (identifier, ip_address, attempted_at, success)
            VALUES (?, ?, ?, ?)
            """,
            (identifier.lower(), ip, utc_iso(), 1 if success else 0),
        )
        if success:
            # Clear prior failed attempts for this identifier on successful login
            db.execute(
                "DELETE FROM login_attempts WHERE identifier = ? AND success = 0",
                (identifier.lower(),),
            )


def create_admin_session(admin_id: int, ip: str, user_agent: str) -> dict[str, Any]:
    raw_token = secrets.token_urlsafe(36)
    csrf_token = secrets.token_urlsafe(24)
    token_hash = hash_session_token(raw_token)
    now = utc_now()
    expires = now + timedelta(minutes=session_ttl_minutes())

    with get_conn() as db:
        db.insert(
            """
            INSERT INTO admin_sessions
            (admin_id, token_hash, csrf_token, ip_address, user_agent, expires_at, revoked_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, '', ?)
            """,
            (
                admin_id,
                token_hash,
                csrf_token,
                ip[:64],
                (user_agent or "")[:240],
                utc_iso(expires),
                utc_iso(now),
            ),
        )
        db.execute(
            "UPDATE admins SET last_login_at = ? WHERE id = ?",
            (utc_iso(now), admin_id),
        )

    return {
        "token": raw_token,
        "csrf_token": csrf_token,
        "expires_at": utc_iso(expires),
    }


def _extract_raw_token() -> str:
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    cookie_val = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    return cookie_val


def load_current_admin_session() -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    raw_token = _extract_raw_token()
    if not raw_token:
        return None, None
    token_hash = hash_session_token(raw_token)
    with get_conn() as db:
        row = db.fetchone(
            """
            SELECT s.id AS session_id, s.admin_id, s.csrf_token, s.expires_at, s.revoked_at,
                   a.email, a.name, a.role, a.created_at, a.last_login_at
            FROM admin_sessions s
            JOIN admins a ON a.id = s.admin_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        )
    if not row:
        return None, None
    if row["revoked_at"]:
        return None, None
    if parse_iso(row["expires_at"]) <= utc_now():
        return None, None

    admin = {
        "id": row["admin_id"],
        "email": row["email"],
        "name": row["name"],
        "role": row["role"],
        "created_at": row["created_at"],
        "last_login_at": row["last_login_at"],
    }
    session = {
        "id": row["session_id"],
        "csrf_token": row["csrf_token"],
        "expires_at": row["expires_at"],
    }
    return admin, session


def revoke_current_session() -> None:
    raw_token = _extract_raw_token()
    if not raw_token:
        return
    token_hash = hash_session_token(raw_token)
    with get_conn() as db:
        db.execute(
            "UPDATE admin_sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at = ''",
            (utc_iso(), token_hash),
        )


def is_production_env() -> bool:
    return os.environ.get("CAFFORA_ENV", "development").strip().lower() == "production"


def attach_session_cookie(response: Any, token: str) -> None:
    prod = is_production_env()
    response.set_cookie(
        SESSION_COOKIE_NAME,
        value=token,
        max_age=session_ttl_minutes() * 60,
        httponly=True,
        secure=prod,
        samesite="None" if prod else "Lax",
        path="/",
    )


def clear_session_cookie(response: Any) -> None:
    prod = is_production_env()
    response.delete_cookie(
        SESSION_COOKIE_NAME,
        path="/",
        secure=prod,
        samesite="None" if prod else "Lax",
    )


def require_admin(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Protect admin endpoints with server-side session verification and CSRF check."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        admin, session = load_current_admin_session()
        if not admin or not session:
            return jsonify({"error": "Authentication required."}), 401

        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            csrf_header = request.headers.get("X-CSRF-Token", "").strip()
            if not csrf_header or not secrets.compare_digest(csrf_header, session["csrf_token"]):
                return jsonify({"error": "Invalid or missing CSRF token."}), 403

        g.current_admin = admin
        g.current_session = session
        return fn(*args, **kwargs)

    return wrapper
