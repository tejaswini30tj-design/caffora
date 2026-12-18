"""
Caffora Kitchen & Roastery REST API Server (Flask + SQLite/PostgreSQL).
Serves public customer menu & table booking endpoints alongside private,
Argon2 + CSRF-protected Owner Admin Dashboard APIs.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from dotenv import load_dotenv
from flask import Flask, Response, g, jsonify, make_response, request, send_from_directory, stream_with_context
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

from auth import (  # noqa: E402
    attach_session_cookie,
    clear_session_cookie,
    client_ip,
    create_admin_session,
    hash_password,
    is_login_rate_limited,
    load_current_admin_session,
    record_login_attempt,
    require_admin,
    revoke_current_session,
    verify_password,
)
from database import fetch_full_menu, init_db, row_to_order, utc_now_iso  # noqa: E402
from db_adapter import get_conn, is_postgres_url  # noqa: E402
from notifications import (  # noqa: E402
    create_dashboard_notification,
    get_public_vapid_key,
    is_smtp_configured,
    send_customer_booking_pending_email,
    send_customer_booking_status_email,
    send_customer_push_notifications,
    send_owner_new_booking_email,
)
from storage import (  # noqa: E402
    ImageValidationError,
    cloudinary_configured,
    safe_delete_image,
    save_menu_image,
    upload_dir,
)

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("caffora.api")

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # type: ignore[method-assign]
app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024  # 6 MB multipart limit

_default_origins = (
    "http://127.0.0.1:5500,http://localhost:5500,"
    "http://127.0.0.1:5000,http://localhost:5000"
)
_cors_origins = [
    o.strip().rstrip("/")
    for o in os.environ.get("CAFFORA_CORS_ORIGINS", _default_origins).split(",")
    if o.strip()
]
CORS(
    app,
    resources={
        r"/api/*": {"origins": _cors_origins},
        r"/uploads/*": {"origins": "*"},
    },
    supports_credentials=True,
    allow_headers=["Content-Type", "Authorization", "X-CSRF-Token"],
)

# Run safe additive migrations and seed only if empty
init_db()

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^\d{2}:\d{2}$")

ALLOWED_RESERVATION_TRANSITIONS = {
    "pending": {"waitlisted", "confirmed", "rejected", "cancelled"},
    "waitlisted": {"confirmed", "rejected", "cancelled"},
    "confirmed": {"cancelled"},
    "rejected": set(),
    "cancelled": set(),
}

LOOKUP_MAX_FAILURES = 5
LOOKUP_WINDOW_MINUTES = 15


def _hash_status_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _viewer_secret() -> str:
    return os.environ.get("CAFFORA_SECRET_KEY", "caffora-dev-fallback-change-in-prod")


def _sign_view_token(res_id: int, reservation_code: str, ttl_days: int = 7) -> str:
    exp = int(time.time()) + ttl_days * 86400
    msg = f"{res_id}:{reservation_code}:{exp}".encode("utf-8")
    sig = hmac.new(_viewer_secret().encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"{res_id}.{exp}.{sig}"


def _verify_view_token(view_token: str) -> int | None:
    parts = view_token.strip().split(".")
    if len(parts) != 3:
        return None
    try:
        res_id = int(parts[0])
        exp = int(parts[1])
    except ValueError:
        return None
    if exp < int(time.time()):
        return None
    with get_conn() as db:
        row = db.fetchone("SELECT id, reservation_code FROM reservations WHERE id = ?", (res_id,))
    if not row:
        return None
    msg = f"{row['id']}:{row['reservation_code']}:{exp}".encode("utf-8")
    expected = hmac.new(_viewer_secret().encode("utf-8"), msg, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(parts[2], expected):
        return None
    return res_id


def _resolve_public_reservation(raw_token: str = "", view_token: str = "") -> dict[str, Any] | None:
    if raw_token and len(raw_token.strip()) >= 20:
        t_hash = _hash_status_token(raw_token.strip())
        with get_conn() as db:
            row = db.fetchone(
                "SELECT * FROM reservations WHERE status_token_hash = ? AND status_token_hash != ''",
                (t_hash,),
            )
        if row and hmac.compare_digest(row["status_token_hash"], t_hash):
            return row
    if view_token:
        res_id = _verify_view_token(view_token)
        if res_id is not None:
            with get_conn() as db:
                return db.fetchone("SELECT * FROM reservations WHERE id = ?", (res_id,))
    return None


def _public_status_payload(row: dict[str, Any]) -> dict[str, Any]:
    """Strictly non-PII booking snapshot safe for customer status views and push/SSE."""
    return {
        "reservation_code": row["reservation_code"],
        "status": row["status"],
        "date_str": row["date_str"],
        "time_str": row["time_str"],
        "party_size": row["party_size"],
        "seating_pref": row["seating_pref"],
        "admin_note": row.get("admin_note") or "",
        "reviewed_at": row.get("reviewed_at") or "",
        "created_at": row.get("created_at") or "",
    }


def _strip_internal_res_fields(row: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(row)
    cleaned.pop("status_token_hash", None)
    return cleaned


def _no_store(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _clean_str(value: Any, max_len: int = 400) -> str:
    if value is None:
        return ""
    return str(value).strip()[:max_len]


def _parse_price(value: Any) -> float | None:
    try:
        num = round(float(value), 2)
        if num < 0 or num > 99999:
            return None
        return num
    except (TypeError, ValueError):
        return None


def _parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in {"1", "true", "yes", "on"}:
            return True
        if v in {"0", "false", "no", "off"}:
            return False
    return default


def _sanitize_public_menu(menu: dict[str, Any]) -> dict[str, Any]:
    """Strip internal storage metadata before sending menu to public customers."""
    cleaned_cats = []
    for cat in menu.get("categories", []):
        cleaned_items = []
        for it in cat.get("items", []):
            item_copy = dict(it)
            item_copy.pop("image_storage_key", None)
            cleaned_items.append(item_copy)
        cat_copy = dict(cat)
        cat_copy["items"] = cleaned_items
        cleaned_cats.append(cat_copy)
    return {"meta": menu.get("meta", {}), "categories": cleaned_cats}


# ---------------------------------------------------------------------------
# Global JSON Error Handlers (never expose stack traces or secrets)
# ---------------------------------------------------------------------------
@app.errorhandler(413)
def handle_too_large(_err: Any) -> tuple[Any, int]:
    return jsonify({"error": "File exceeds maximum allowed upload size (5 MB)."}), 413


@app.errorhandler(404)
def handle_not_found(_err: Any) -> tuple[Any, int]:
    return jsonify({"error": "Requested resource was not found."}), 404


@app.errorhandler(500)
def handle_internal_error(err: Any) -> tuple[Any, int]:
    logger.exception("Unhandled server error: %s", type(err).__name__)
    return jsonify({"error": "An internal server error occurred."}), 500


# ---------------------------------------------------------------------------
# Public Customer Endpoints
# ---------------------------------------------------------------------------
@app.get("/")
def root_status() -> tuple[Any, int]:
    return (
        jsonify(
            {
                "status": "ok",
                "service": "caffora-backend",
                "health": "/api/health",
            }
        ),
        200,
    )


@app.get("/api/health")
def health() -> tuple[Any, int]:
    return (
        jsonify(
            {
                "status": "ok",
                "service": "caffora-backend",
                "db_engine": "postgresql" if is_postgres_url() else "sqlite",
            }
        ),
        200,
    )


@app.get("/uploads/<path:filename>")
def serve_uploaded_image(filename: str) -> Any:
    safe_name = secure_filename(filename)
    if not safe_name or safe_name != filename:
        return jsonify({"error": "Invalid image path."}), 400
    resp = make_response(send_from_directory(upload_dir(), safe_name))
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.get("/api/menu")
def get_public_menu() -> tuple[Any, int]:
    query = _clean_str(request.args.get("q"), 80).lower()
    cat_filter = _clean_str(request.args.get("category_id"), 12)
    featured_only = request.args.get("featured") == "1"

    menu = _sanitize_public_menu(fetch_full_menu(include_unavailable=True))

    if query or cat_filter or featured_only:
        filtered_cats = []
        for cat in menu["categories"]:
            if cat_filter and str(cat["id"]) != cat_filter:
                continue
            items = []
            for it in cat["items"]:
                if featured_only and not it.get("featured"):
                    continue
                if query:
                    hay = f"{it['name']} {it['description']} {it['badge']} {it['brew_spec']}".lower()
                    if query not in hay:
                        continue
                items.append(it)
            if items or not query:
                c_copy = dict(cat)
                c_copy["items"] = items
                filtered_cats.append(c_copy)
        menu["categories"] = filtered_cats

    return jsonify(menu), 200


@app.post("/api/reservations")
def create_customer_reservation() -> tuple[Any, int]:
    """Public table booking endpoint — stores Pending booking & returns non-PII confirmation."""
    data = request.get_json(silent=True) or {}
    guest_name = _clean_str(data.get("guest_name"), 60)
    guest_phone = _clean_str(data.get("guest_phone") or data.get("contact"), 30)
    guest_email = _clean_str(data.get("guest_email"), 120).lower()
    date_str = _clean_str(data.get("date_str"), 20)
    time_str = _clean_str(data.get("time_str"), 20)
    seating_pref = _clean_str(data.get("seating_pref"), 40) or "Garden Courtyard"
    notes = _clean_str(data.get("notes"), 240)

    # Support fallback if legacy client passed email in `contact`
    if not guest_email and "@" in guest_phone:
        guest_email = guest_phone.lower()
        guest_phone = ""

    if len(guest_name) < 2:
        return jsonify({"error": "Please enter your full name."}), 400
    digits_only = re.sub(r"\D", "", guest_phone)
    if len(digits_only) < 7:
        return jsonify({"error": "Please provide a valid phone number."}), 400
    if not guest_email or not _EMAIL_RE.match(guest_email):
        return jsonify({"error": "Please provide a valid email address for confirmation."}), 400
    if not _DATE_RE.match(date_str):
        return jsonify({"error": "Invalid reservation date format (YYYY-MM-DD)."}), 400
    if not _TIME_RE.match(time_str):
        return jsonify({"error": "Invalid reservation time format (HH:MM)."}), 400

    try:
        party_size = int(data.get("party_size", 2))
    except (TypeError, ValueError):
        party_size = 2
    if party_size < 1 or party_size > 20:
        return jsonify({"error": "Party size must be between 1 and 20 guests."}), 400

    now = utc_now_iso()
    code = f"CAF-RES-{secrets.token_hex(3).upper()}"
    raw_status_token = secrets.token_urlsafe(32)
    status_token_hash = _hash_status_token(raw_status_token)
    contact_combined = f"{guest_phone} | {guest_email}"

    with get_conn() as db:
        # Guard against duplicate active submission for same guest + slot
        dup = db.fetchone(
            """
            SELECT id FROM reservations
            WHERE date_str = ?
              AND time_str = ?
              AND status IN ('pending', 'waitlisted', 'confirmed')
              AND (LOWER(guest_email) = ? OR guest_phone = ?)
            """,
            (date_str, time_str, guest_email, guest_phone),
        )
        if dup:
            return (
                jsonify(
                    {
                        "error": "A reservation request for this date and time has already been submitted."
                    }
                ),
                409,
            )

        res_id = db.insert(
            """
            INSERT INTO reservations
            (reservation_code, guest_name, contact, guest_phone, guest_email,
             party_size, date_str, time_str, seating_pref, notes, status, admin_note,
             reviewed_at, created_at, status_token_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '', '', ?, ?)
            """,
            (
                code,
                guest_name,
                contact_combined,
                guest_phone,
                guest_email,
                party_size,
                date_str,
                time_str,
                seating_pref,
                notes,
                now,
                status_token_hash,
            ),
        )
        created_row = db.fetchone("SELECT * FROM reservations WHERE id = ?", (res_id,))
        create_dashboard_notification(
            db,
            notif_type="new_reservation",
            title=f"New Table Request · {code}",
            message=f"{guest_name} requested a table for {party_size} on {date_str} at {time_str}.",
            reference_id=res_id,
            created_at=now,
        )

    owner_email_result = send_owner_new_booking_email(created_row or {})
    customer_email_result = send_customer_booking_pending_email(
        created_row or {}, raw_token=raw_status_token
    )

    # Return ONLY non-sensitive confirmation data + private unguessable tracking token
    resp = make_response(
        jsonify(
            {
                "reservation": _public_status_payload(
                    created_row
                    or {
                        "reservation_code": code,
                        "status": "pending",
                        "date_str": date_str,
                        "time_str": time_str,
                        "party_size": party_size,
                        "seating_pref": seating_pref,
                        "admin_note": "",
                        "reviewed_at": "",
                        "created_at": now,
                    }
                ),
                "tracking_token": raw_status_token,
                "owner_notified": bool(owner_email_result.get("sent")),
                "customer_email_sent": bool(customer_email_result.get("sent")),
            }
        ),
        201,
    )
    return _no_store(resp)


def _is_lookup_rate_limited(ip: str) -> bool:
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=LOOKUP_WINDOW_MINUTES)).isoformat(
        timespec="seconds"
    )
    with get_conn() as db:
        row = db.fetchone(
            """
            SELECT COUNT(*) AS fails
            FROM status_lookup_attempts
            WHERE ip_address = ? AND success = 0 AND attempted_at >= ?
            """,
            (ip, cutoff),
        )
    return bool(row and int(row["fails"]) >= LOOKUP_MAX_FAILURES)


def _record_lookup_attempt(ip: str, code: str, success: bool) -> None:
    with get_conn() as db:
        db.insert(
            """
            INSERT INTO status_lookup_attempts (ip_address, reservation_code, attempted_at, success)
            VALUES (?, ?, ?, ?)
            """,
            (ip, code[:32], utc_now_iso(), 1 if success else 0),
        )
        if success:
            db.execute(
                "DELETE FROM status_lookup_attempts WHERE ip_address = ? AND success = 0",
                (ip,),
            )


@app.get("/api/reservations/status")
def get_public_reservation_status() -> Any:
    raw_token = _clean_str(request.args.get("token"), 128)
    view_token = _clean_str(request.args.get("view"), 180)
    row = _resolve_public_reservation(raw_token=raw_token, view_token=view_token)
    if not row:
        return _no_store(
            make_response(jsonify({"error": "Booking status link is invalid or unavailable."}), 404)
        )
    return _no_store(make_response(jsonify({"reservation": _public_status_payload(row)}), 200))


@app.post("/api/reservations/lookup")
def lookup_public_reservation() -> Any:
    ip = client_ip()
    if _is_lookup_rate_limited(ip):
        return _no_store(
            make_response(
                jsonify({"error": "Too many lookup attempts. Please wait 15 minutes and try again."}),
                429,
            )
        )

    data = request.get_json(silent=True) or {}
    code = _clean_str(data.get("reservation_code"), 32).upper()
    email = _clean_str(data.get("guest_email"), 120).lower()

    if not code or not _EMAIL_RE.match(email):
        _record_lookup_attempt(ip, code, False)
        return _no_store(
            make_response(jsonify({"error": "Enter both your Booking Code and registered Email."}), 400)
        )

    with get_conn() as db:
        row = db.fetchone(
            """
            SELECT * FROM reservations
            WHERE UPPER(reservation_code) = ? AND LOWER(guest_email) = ?
            """,
            (code, email),
        )

    if not row:
        _record_lookup_attempt(ip, code, False)
        return _no_store(
            make_response(
                jsonify({"error": "No booking matched that reference code and email."}),
                404,
            )
        )

    _record_lookup_attempt(ip, code, True)
    view_token = _sign_view_token(int(row["id"]), row["reservation_code"])
    return _no_store(
        make_response(
            jsonify({"reservation": _public_status_payload(row), "view_token": view_token}),
            200,
        )
    )


@app.get("/api/reservations/events")
def stream_public_reservation_events() -> Any:
    raw_token = _clean_str(request.args.get("token"), 128)
    view_token = _clean_str(request.args.get("view"), 180)
    once = request.args.get("once") == "1"

    initial_row = _resolve_public_reservation(raw_token=raw_token, view_token=view_token)
    if not initial_row:
        return _no_store(
            make_response(jsonify({"error": "Booking status stream unauthorized."}), 404)
        )

    res_id = int(initial_row["id"])

    def event_stream() -> Any:
        yield "retry: 4000\n\n"
        first_payload = _public_status_payload(initial_row)
        yield f"event: status\ndata: {json.dumps(first_payload)}\n\n"
        if once:
            return

        last_sig = (
            first_payload["status"],
            first_payload["reviewed_at"],
            first_payload["admin_note"],
        )
        deadline = time.monotonic() + 18.0
        ping_tick = 0
        while time.monotonic() < deadline:
            time.sleep(2.0)
            ping_tick += 1
            with get_conn() as db:
                current = db.fetchone("SELECT * FROM reservations WHERE id = ?", (res_id,))
            if not current:
                break
            payload = _public_status_payload(current)
            cur_sig = (payload["status"], payload["reviewed_at"], payload["admin_note"])
            if cur_sig != last_sig:
                last_sig = cur_sig
                yield f"event: status\ndata: {json.dumps(payload)}\n\n"
            elif ping_tick % 5 == 0:
                yield ": keepalive\n\n"

    resp = Response(stream_with_context(event_stream()), mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-store, no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@app.get("/api/push/vapid-public-key")
def public_vapid_key() -> Any:
    return jsonify({"public_key": get_public_vapid_key()}), 200


@app.post("/api/push/subscribe")
def subscribe_reservation_push() -> Any:
    data = request.get_json(silent=True) or {}
    raw_token = _clean_str(data.get("tracking_token"), 128)
    view_token = _clean_str(data.get("view_token"), 180)
    row = _resolve_public_reservation(raw_token=raw_token, view_token=view_token)
    if not row:
        return jsonify({"error": "Valid booking tracking session required to enable push alerts."}), 401

    sub = data.get("subscription") or {}
    endpoint = _clean_str(sub.get("endpoint"), 500)
    keys = sub.get("keys") or {}
    p256dh = _clean_str(keys.get("p256dh"), 256)
    auth_secret = _clean_str(keys.get("auth"), 128)

    if not endpoint.startswith("https://") or not p256dh or not auth_secret:
        return jsonify({"error": "Invalid browser push subscription payload."}), 400

    res_id = int(row["id"])
    now = utc_now_iso()
    with get_conn() as db:
        existing = db.fetchone(
            "SELECT id FROM reservation_push_subscriptions WHERE reservation_id = ? AND endpoint = ?",
            (res_id, endpoint),
        )
        if existing:
            db.execute(
                """
                UPDATE reservation_push_subscriptions
                SET p256dh = ?, auth_secret = ?, created_at = ?
                WHERE id = ?
                """,
                (p256dh, auth_secret, now, existing["id"]),
            )
        else:
            db.insert(
                """
                INSERT INTO reservation_push_subscriptions
                (reservation_id, endpoint, p256dh, auth_secret, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (res_id, endpoint, p256dh, auth_secret, now),
            )
    return jsonify({"status": "subscribed"}), 201


# ---------------------------------------------------------------------------
# Private Owner Authentication Routes (No Public Registration)
# ---------------------------------------------------------------------------
@app.post("/api/admin/login")
def admin_login() -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    email = _clean_str(data.get("email"), 120).lower()
    password = data.get("password") or ""
    ip = client_ip()

    if not email or not password:
        return jsonify({"error": "Email and password are required."}), 400

    limited, _remaining = is_login_rate_limited(email, ip)
    if limited:
        return (
            jsonify(
                {
                    "error": "Too many failed login attempts. Please wait 15 minutes before trying again."
                }
            ),
            429,
        )

    with get_conn() as db:
        admin = db.fetchone("SELECT * FROM admins WHERE email = ?", (email,))

    if not admin or not verify_password(str(password), admin["password_hash"]):
        record_login_attempt(email, ip, success=False)
        return jsonify({"error": "Invalid email or password."}), 401

    record_login_attempt(email, ip, success=True)
    sess = create_admin_session(
        int(admin["id"]), ip=ip, user_agent=request.headers.get("User-Agent", "")
    )

    resp = make_response(
        jsonify(
            {
                "admin": {
                    "id": admin["id"],
                    "email": admin["email"],
                    "name": admin["name"],
                    "role": admin["role"],
                },
                "token": sess["token"],
                "csrf_token": sess["csrf_token"],
                "expires_at": sess["expires_at"],
            }
        ),
        200,
    )
    attach_session_cookie(resp, sess["token"])
    return resp


@app.post("/api/admin/logout")
@require_admin
def admin_logout() -> Any:
    revoke_current_session()
    resp = make_response(jsonify({"status": "logged_out"}), 200)
    clear_session_cookie(resp)
    return resp


@app.get("/api/admin/me")
@require_admin
def admin_me() -> tuple[Any, int]:
    return (
        jsonify(
            {
                "admin": g.current_admin,
                "csrf_token": g.current_session["csrf_token"],
                "expires_at": g.current_session["expires_at"],
            }
        ),
        200,
    )


@app.put("/api/admin/profile")
@require_admin
def admin_update_profile() -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    name = _clean_str(data.get("name"), 80)
    current_pw = data.get("current_password") or ""
    new_pw = data.get("new_password") or ""

    admin_id = int(g.current_admin["id"])
    with get_conn() as db:
        admin_row = db.fetchone("SELECT * FROM admins WHERE id = ?", (admin_id,))
        if not admin_row:
            return jsonify({"error": "Administrator account not found."}), 404

        next_name = name or admin_row["name"]
        next_hash = admin_row["password_hash"]

        if new_pw:
            if not current_pw or not verify_password(str(current_pw), admin_row["password_hash"]):
                return jsonify({"error": "Current password is incorrect."}), 400
            if len(str(new_pw)) < 8:
                return jsonify({"error": "New password must be at least 8 characters."}), 400
            next_hash = hash_password(str(new_pw))

        db.execute(
            "UPDATE admins SET name = ?, password_hash = ? WHERE id = ?",
            (next_name, next_hash, admin_id),
        )
        updated = db.fetchone(
            "SELECT id, email, name, role, created_at, last_login_at FROM admins WHERE id = ?",
            (admin_id,),
        )

    return jsonify({"admin": updated}), 200


# ---------------------------------------------------------------------------
# Protected Admin Dashboard Overview & Notifications
# ---------------------------------------------------------------------------
@app.get("/api/admin/overview")
@require_admin
def admin_overview() -> tuple[Any, int]:
    with get_conn() as db:
        item_stats = db.fetchone(
            """
            SELECT
              COUNT(*) AS total_items,
              COALESCE(SUM(CASE WHEN available = 1 THEN 1 ELSE 0 END), 0) AS available_items,
              COALESCE(SUM(CASE WHEN available = 0 THEN 1 ELSE 0 END), 0) AS sold_out_items,
              COALESCE(SUM(CASE WHEN featured = 1 THEN 1 ELSE 0 END), 0) AS featured_items
            FROM menu_items
            """
        )
        cat_stats = db.fetchone("SELECT COUNT(*) AS total_categories FROM categories")
        res_stats = db.fetchone(
            """
            SELECT
              COUNT(*) AS total_reservations,
              COALESCE(SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END), 0) AS pending_reservations,
              COALESCE(SUM(CASE WHEN status = 'waitlisted' THEN 1 ELSE 0 END), 0) AS waitlisted_reservations,
              COALESCE(SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END), 0) AS confirmed_reservations,
              COALESCE(SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END), 0) AS rejected_reservations,
              COALESCE(SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END), 0) AS cancelled_reservations
            FROM reservations
            """
        )
        unread_row = db.fetchone(
            "SELECT COUNT(*) AS unread FROM admin_notifications WHERE is_read = 0"
        )
        recent_res_raw = db.fetchall(
            "SELECT * FROM reservations ORDER BY id DESC LIMIT 6"
        )
        recent_res = [_strip_internal_res_fields(r) for r in recent_res_raw]
        recent_items = db.fetchall(
            """
            SELECT m.*, c.name AS category_name
            FROM menu_items m
            JOIN categories c ON c.id = m.category_id
            ORDER BY m.updated_at DESC, m.id DESC
            LIMIT 6
            """
        )
        for it in recent_items:
            it["available"] = bool(it["available"])
            it["featured"] = bool(it["featured"])
        notifs = db.fetchall(
            "SELECT * FROM admin_notifications ORDER BY id DESC LIMIT 15"
        )
        for n in notifs:
            n["is_read"] = bool(n["is_read"])

    return (
        jsonify(
            {
                "stats": {
                    "total_items": int(item_stats["total_items"]) if item_stats else 0,
                    "available_items": int(item_stats["available_items"]) if item_stats else 0,
                    "sold_out_items": int(item_stats["sold_out_items"]) if item_stats else 0,
                    "featured_items": int(item_stats["featured_items"]) if item_stats else 0,
                    "total_categories": int(cat_stats["total_categories"]) if cat_stats else 0,
                    "total_reservations": int(res_stats["total_reservations"]) if res_stats else 0,
                    "pending_reservations": int(res_stats["pending_reservations"]) if res_stats else 0,
                    "waitlisted_reservations": int(res_stats["waitlisted_reservations"]) if res_stats else 0,
                    "confirmed_reservations": int(res_stats["confirmed_reservations"]) if res_stats else 0,
                    "rejected_reservations": int(res_stats["rejected_reservations"]) if res_stats else 0,
                    "cancelled_reservations": int(res_stats["cancelled_reservations"]) if res_stats else 0,
                    "unread_notifications": int(unread_row["unread"]) if unread_row else 0,
                },
                "smtp_configured": is_smtp_configured(),
                "cloudinary_configured": cloudinary_configured(),
                "recent_reservations": recent_res,
                "recent_menu_updates": recent_items,
                "notifications": notifs,
            }
        ),
        200,
    )


@app.get("/api/admin/notifications")
@require_admin
def admin_list_notifications() -> tuple[Any, int]:
    with get_conn() as db:
        rows = db.fetchall("SELECT * FROM admin_notifications ORDER BY id DESC LIMIT 40")
        unread = db.fetchone(
            "SELECT COUNT(*) AS c FROM admin_notifications WHERE is_read = 0"
        )
    for r in rows:
        r["is_read"] = bool(r["is_read"])
    return (
        jsonify(
            {
                "notifications": rows,
                "unread_count": int(unread["c"]) if unread else 0,
            }
        ),
        200,
    )


@app.patch("/api/admin/notifications/<int:notif_id>/read")
@require_admin
def admin_mark_notification_read(notif_id: int) -> tuple[Any, int]:
    with get_conn() as db:
        db.execute("UPDATE admin_notifications SET is_read = 1 WHERE id = ?", (notif_id,))
    return jsonify({"status": "ok"}), 200


@app.post("/api/admin/notifications/read-all")
@require_admin
def admin_mark_all_notifications_read() -> tuple[Any, int]:
    with get_conn() as db:
        db.execute("UPDATE admin_notifications SET is_read = 1 WHERE is_read = 0")
    return jsonify({"status": "ok"}), 200


# ---------------------------------------------------------------------------
# Protected Admin Category Management
# ---------------------------------------------------------------------------
@app.get("/api/admin/categories")
@require_admin
def admin_list_categories() -> tuple[Any, int]:
    with get_conn() as db:
        cats = db.fetchall(
            """
            SELECT c.id, c.name, c.subtitle, c.sort_order, COUNT(m.id) AS item_count
            FROM categories c
            LEFT JOIN menu_items m ON m.category_id = c.id
            GROUP BY c.id, c.name, c.subtitle, c.sort_order
            ORDER BY c.sort_order ASC, c.id ASC
            """
        )
    return jsonify({"categories": cats}), 200


@app.post("/api/admin/categories")
@require_admin
def admin_create_category() -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    name = _clean_str(data.get("name"), 60)
    subtitle = _clean_str(data.get("subtitle"), 140)
    if not name:
        return jsonify({"error": "Category name is required."}), 400

    with get_conn() as db:
        max_row = db.fetchone("SELECT COALESCE(MAX(sort_order), -1) AS m FROM categories")
        sort_order = data.get("sort_order")
        order_val = int(sort_order) if isinstance(sort_order, int) else int(max_row["m"]) + 1
        cat_id = db.insert(
            "INSERT INTO categories (name, subtitle, sort_order) VALUES (?, ?, ?)",
            (name, subtitle, order_val),
        )
        cat = db.fetchone("SELECT * FROM categories WHERE id = ?", (cat_id,))

    return jsonify({"category": cat, "menu": fetch_full_menu()}), 201


@app.put("/api/admin/categories/<int:cat_id>")
@require_admin
def admin_update_category(cat_id: int) -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    name = _clean_str(data.get("name"), 60)
    subtitle = _clean_str(data.get("subtitle"), 140)
    if not name:
        return jsonify({"error": "Category name cannot be empty."}), 400

    with get_conn() as db:
        existing = db.fetchone("SELECT * FROM categories WHERE id = ?", (cat_id,))
        if not existing:
            return jsonify({"error": "Category not found."}), 404
        sort_order = data.get("sort_order", existing["sort_order"])
        try:
            order_val = int(sort_order)
        except (TypeError, ValueError):
            order_val = int(existing["sort_order"])
        db.execute(
            "UPDATE categories SET name = ?, subtitle = ?, sort_order = ? WHERE id = ?",
            (name, subtitle, order_val, cat_id),
        )
        cat = db.fetchone("SELECT * FROM categories WHERE id = ?", (cat_id,))

    return jsonify({"category": cat, "menu": fetch_full_menu()}), 200


@app.delete("/api/admin/categories/<int:cat_id>")
@require_admin
def admin_delete_category(cat_id: int) -> tuple[Any, int]:
    with get_conn() as db:
        cnt = db.fetchone("SELECT COUNT(*) AS c FROM categories")
        if cnt and int(cnt["c"]) <= 1:
            return jsonify({"error": "At least one menu category must remain."}), 400
        existing = db.fetchone("SELECT id FROM categories WHERE id = ?", (cat_id,))
        if not existing:
            return jsonify({"error": "Category not found."}), 404
        items_in_cat = db.fetchone(
            "SELECT COUNT(*) AS c FROM menu_items WHERE category_id = ?", (cat_id,)
        )
        if items_in_cat and int(items_in_cat["c"]) > 0:
            return (
                jsonify(
                    {
                        "error": "Move or delete menu items inside this category before removing it."
                    }
                ),
                409,
            )
        db.execute("DELETE FROM categories WHERE id = ?", (cat_id,))

    return jsonify({"status": "deleted", "menu": fetch_full_menu()}), 200


# ---------------------------------------------------------------------------
# Protected Admin Menu Management & Image Upload
# ---------------------------------------------------------------------------
@app.get("/api/admin/items")
@require_admin
def admin_list_items() -> tuple[Any, int]:
    q = _clean_str(request.args.get("q"), 80).lower()
    cat_id = _clean_str(request.args.get("category_id"), 12)
    available = _clean_str(request.args.get("available"), 8)
    featured = _clean_str(request.args.get("featured"), 8)
    sort = _clean_str(request.args.get("sort"), 24) or "sort_order"

    order_map = {
        "sort_order": "c.sort_order ASC, m.sort_order ASC, m.id ASC",
        "price_asc": "m.price ASC, m.id ASC",
        "price_desc": "m.price DESC, m.id ASC",
        "updated_desc": "m.updated_at DESC, m.id DESC",
        "name_asc": "LOWER(m.name) ASC",
    }
    order_sql = order_map.get(sort, order_map["sort_order"])

    clauses: list[str] = []
    params: list[Any] = []
    if cat_id.isdigit():
        clauses.append("m.category_id = ?")
        params.append(int(cat_id))
    if available in {"0", "1"}:
        clauses.append("m.available = ?")
        params.append(int(available))
    if featured in {"0", "1"}:
        clauses.append("m.featured = ?")
        params.append(int(featured))
    if q:
        clauses.append(
            "(LOWER(m.name) LIKE ? OR LOWER(m.description) LIKE ? OR LOWER(m.badge) LIKE ?)"
        )
        like_q = f"%{q}%"
        params.extend([like_q, like_q, like_q])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT m.*, c.name AS category_name
        FROM menu_items m
        JOIN categories c ON c.id = m.category_id
        {where_sql}
        ORDER BY {order_sql}
    """
    with get_conn() as db:
        rows = db.fetchall(sql, tuple(params))

    for row in rows:
        row["available"] = bool(row["available"])
        row["featured"] = bool(row["featured"])

    return jsonify({"items": rows}), 200


@app.post("/api/admin/upload-image")
@require_admin
def admin_upload_image() -> tuple[Any, int]:
    file_obj = request.files.get("image")
    try:
        saved = save_menu_image(file_obj)  # type: ignore[arg-type]
    except ImageValidationError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    except Exception as exc:
        logger.exception("Image upload failed: %s", type(exc).__name__)
        return jsonify({"error": "Could not store uploaded image."}), 500
    return jsonify(saved), 201


@app.post("/api/admin/items")
@require_admin
def admin_create_item() -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    category_id = data.get("category_id")
    name = _clean_str(data.get("name"), 80)
    description = _clean_str(data.get("description"), 320)
    price = _parse_price(data.get("price"))
    badge = _clean_str(data.get("badge"), 40)
    brew_spec = _clean_str(data.get("brew_spec"), 60)
    image_url = _clean_str(data.get("image_url"), 500)
    image_storage_key = _clean_str(data.get("image_storage_key"), 240)
    available = 1 if _parse_bool(data.get("available"), True) else 0
    featured = 1 if _parse_bool(data.get("featured"), False) else 0

    if not name:
        return jsonify({"error": "Product name is required."}), 400
    if price is None:
        return jsonify({"error": "Valid price is required."}), 400

    now = utc_now_iso()
    with get_conn() as db:
        cat = db.fetchone("SELECT id FROM categories WHERE id = ?", (category_id,))
        if not cat:
            return jsonify({"error": "Selected category does not exist."}), 404
        max_order = db.fetchone(
            "SELECT COALESCE(MAX(sort_order), -1) AS m FROM menu_items WHERE category_id = ?",
            (category_id,),
        )
        sort_val = int(max_order["m"]) + 1 if max_order else 0

        item_id = db.insert(
            """
            INSERT INTO menu_items
            (category_id, name, description, price, badge, brew_spec, image_url, image_storage_key,
             available, featured, sort_order, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(category_id),
                name,
                description,
                price,
                badge,
                brew_spec,
                image_url,
                image_storage_key,
                available,
                featured,
                sort_val,
                now,
                now,
            ),
        )
        item = db.fetchone(
            "SELECT m.*, c.name AS category_name FROM menu_items m JOIN categories c ON c.id = m.category_id WHERE m.id = ?",
            (item_id,),
        )
    if item:
        item["available"] = bool(item["available"])
        item["featured"] = bool(item["featured"])

    return jsonify({"item": item, "menu": fetch_full_menu()}), 201


@app.put("/api/admin/items/<int:item_id>")
@require_admin
def admin_update_item(item_id: int) -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    now = utc_now_iso()

    with get_conn() as db:
        existing = db.fetchone("SELECT * FROM menu_items WHERE id = ?", (item_id,))
        if not existing:
            return jsonify({"error": "Menu item not found."}), 404

        category_id = data.get("category_id", existing["category_id"])
        cat = db.fetchone("SELECT id FROM categories WHERE id = ?", (category_id,))
        if not cat:
            return jsonify({"error": "Target category not found."}), 404

        name = _clean_str(data.get("name", existing["name"]), 80)
        if not name:
            return jsonify({"error": "Product name cannot be empty."}), 400
        price = _parse_price(data.get("price", existing["price"]))
        if price is None:
            return jsonify({"error": "Valid price is required."}), 400

        description = _clean_str(data.get("description", existing["description"]), 320)
        badge = _clean_str(data.get("badge", existing["badge"]), 40)
        brew_spec = _clean_str(data.get("brew_spec", existing["brew_spec"]), 60)
        available = 1 if _parse_bool(data.get("available"), bool(existing["available"])) else 0
        featured = 1 if _parse_bool(data.get("featured"), bool(existing["featured"])) else 0

        new_image_url = _clean_str(data.get("image_url", existing["image_url"]), 500)
        new_storage_key = _clean_str(
            data.get("image_storage_key", existing["image_storage_key"]), 240
        )
        old_storage_key = existing["image_storage_key"] or ""

        db.execute(
            """
            UPDATE menu_items
            SET category_id = ?, name = ?, description = ?, price = ?, badge = ?,
                brew_spec = ?, image_url = ?, image_storage_key = ?,
                available = ?, featured = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                int(category_id),
                name,
                description,
                price,
                badge,
                brew_spec,
                new_image_url,
                new_storage_key,
                available,
                featured,
                now,
                item_id,
            ),
        )

        # Clean up previous image ONLY if replaced/removed and unused by other items
        if old_storage_key and old_storage_key != new_storage_key:
            safe_delete_image(db, old_storage_key, exclude_item_id=item_id)

        item = db.fetchone(
            "SELECT m.*, c.name AS category_name FROM menu_items m JOIN categories c ON c.id = m.category_id WHERE m.id = ?",
            (item_id,),
        )
    if item:
        item["available"] = bool(item["available"])
        item["featured"] = bool(item["featured"])

    return jsonify({"item": item, "menu": fetch_full_menu()}), 200


@app.patch("/api/admin/items/<int:item_id>/availability")
@require_admin
def admin_toggle_item_availability(item_id: int) -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    now = utc_now_iso()
    with get_conn() as db:
        existing = db.fetchone("SELECT id, available FROM menu_items WHERE id = ?", (item_id,))
        if not existing:
            return jsonify({"error": "Menu item not found."}), 404
        next_val = (
            1
            if _parse_bool(data.get("available"), not bool(existing["available"]))
            else 0
        )
        db.execute(
            "UPDATE menu_items SET available = ?, updated_at = ? WHERE id = ?",
            (next_val, now, item_id),
        )
    return jsonify({"available": bool(next_val), "updated_at": now}), 200


@app.patch("/api/admin/items/<int:item_id>/featured")
@require_admin
def admin_toggle_item_featured(item_id: int) -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    now = utc_now_iso()
    with get_conn() as db:
        existing = db.fetchone("SELECT id, featured FROM menu_items WHERE id = ?", (item_id,))
        if not existing:
            return jsonify({"error": "Menu item not found."}), 404
        next_val = (
            1
            if _parse_bool(data.get("featured"), not bool(existing["featured"]))
            else 0
        )
        db.execute(
            "UPDATE menu_items SET featured = ?, updated_at = ? WHERE id = ?",
            (next_val, now, item_id),
        )
    return jsonify({"featured": bool(next_val), "updated_at": now}), 200


@app.delete("/api/admin/items/<int:item_id>/image")
@require_admin
def admin_remove_item_image(item_id: int) -> tuple[Any, int]:
    now = utc_now_iso()
    with get_conn() as db:
        existing = db.fetchone("SELECT image_storage_key FROM menu_items WHERE id = ?", (item_id,))
        if not existing:
            return jsonify({"error": "Menu item not found."}), 404
        old_key = existing["image_storage_key"] or ""
        db.execute(
            "UPDATE menu_items SET image_url = '', image_storage_key = '', updated_at = ? WHERE id = ?",
            (now, item_id),
        )
        if old_key:
            safe_delete_image(db, old_key, exclude_item_id=item_id)
    return jsonify({"status": "image_removed", "updated_at": now}), 200


@app.delete("/api/admin/items/<int:item_id>")
@require_admin
def admin_delete_item(item_id: int) -> tuple[Any, int]:
    with get_conn() as db:
        existing = db.fetchone(
            "SELECT id, image_storage_key FROM menu_items WHERE id = ?", (item_id,)
        )
        if not existing:
            return jsonify({"error": "Menu item not found."}), 404
        old_key = existing["image_storage_key"] or ""
        db.execute("DELETE FROM menu_items WHERE id = ?", (item_id,))
        if old_key:
            safe_delete_image(db, old_key)
    return jsonify({"status": "deleted", "menu": fetch_full_menu()}), 200


@app.put("/api/admin/menu/meta")
@require_admin
def admin_update_menu_meta() -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    book_title = _clean_str(data.get("book_title"), 80)
    book_subtitle = _clean_str(data.get("book_subtitle"), 140)
    edition_label = _clean_str(data.get("edition_label"), 90)
    cover_note = _clean_str(data.get("cover_note"), 320)
    if not book_title:
        return jsonify({"error": "Menu title cannot be empty."}), 400

    with get_conn() as db:
        existing = db.fetchone("SELECT * FROM menu_meta WHERE id = 1")
        if not existing:
            return jsonify({"error": "Menu metadata record not found."}), 404
        db.execute(
            """
            UPDATE menu_meta
            SET book_title = ?, book_subtitle = ?, edition_label = ?, cover_note = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                book_title,
                book_subtitle or existing["book_subtitle"],
                edition_label or existing["edition_label"],
                cover_note or existing["cover_note"],
                utc_now_iso(),
            ),
        )
    return jsonify({"menu": fetch_full_menu()}), 200


# ---------------------------------------------------------------------------
# Protected Admin Reservation Management
# ---------------------------------------------------------------------------
@app.get("/api/admin/reservations")
@require_admin
def admin_list_reservations() -> tuple[Any, int]:
    status_filter = _clean_str(request.args.get("status"), 20).lower()
    date_filter = _clean_str(request.args.get("date"), 20)
    q = _clean_str(request.args.get("q"), 80).lower()

    clauses: list[str] = []
    params: list[Any] = []
    if status_filter in {"pending", "waitlisted", "confirmed", "rejected", "cancelled"}:
        clauses.append("status = ?")
        params.append(status_filter)
    if date_filter and _DATE_RE.match(date_filter):
        clauses.append("date_str = ?")
        params.append(date_filter)
    if q:
        clauses.append(
            "(LOWER(guest_name) LIKE ? OR LOWER(guest_email) LIKE ? OR LOWER(guest_phone) LIKE ? OR LOWER(reservation_code) LIKE ?)"
        )
        like_q = f"%{q}%"
        params.extend([like_q, like_q, like_q, like_q])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM reservations {where_sql} ORDER BY id DESC LIMIT 200"

    with get_conn() as db:
        rows = [_strip_internal_res_fields(r) for r in db.fetchall(sql, tuple(params))]
    return jsonify({"reservations": rows}), 200


@app.patch("/api/admin/reservations/<int:res_id>/status")
@require_admin
def admin_update_reservation_status(res_id: int) -> tuple[Any, int]:
    data = request.get_json(silent=True) or {}
    next_status = _clean_str(data.get("status"), 20).lower()
    admin_note = _clean_str(data.get("admin_note"), 240)

    if next_status not in {"waitlisted", "confirmed", "rejected", "cancelled"}:
        return (
            jsonify(
                {"error": "Invalid target status. Use waitlisted, confirmed, rejected, or cancelled."}
            ),
            400,
        )

    now = utc_now_iso()
    with get_conn() as db:
        existing = db.fetchone("SELECT * FROM reservations WHERE id = ?", (res_id,))
        if not existing:
            return jsonify({"error": "Reservation not found."}), 404

        cur_status = (existing.get("status") or "pending").lower()
        allowed = ALLOWED_RESERVATION_TRANSITIONS.get(cur_status, set())
        if next_status not in allowed:
            return (
                jsonify(
                    {
                        "error": f"Cannot change reservation from '{cur_status}' to '{next_status}'."
                    }
                ),
                409,
            )

        db.execute(
            """
            UPDATE reservations
            SET status = ?, admin_note = ?, reviewed_at = ?
            WHERE id = ?
            """,
            (next_status, admin_note, now, res_id),
        )
        updated = db.fetchone("SELECT * FROM reservations WHERE id = ?", (res_id,))

    email_result = send_customer_booking_status_email(updated or {}, next_status)
    push_result = send_customer_push_notifications(updated or {}, next_status)
    return (
        jsonify(
            {
                "reservation": _strip_internal_res_fields(updated or {}),
                "email_result": email_result,
                "push_result": push_result,
            }
        ),
        200,
    )


# ---------------------------------------------------------------------------
# Protected Legacy Endpoints (Locked Behind Admin Auth)
# ---------------------------------------------------------------------------
@app.get("/api/reservations")
@require_admin
def legacy_list_reservations() -> tuple[Any, int]:
    return admin_list_reservations()


@app.get("/api/orders")
@require_admin
def legacy_list_orders() -> tuple[Any, int]:
    with get_conn() as db:
        rows = db.fetchall("SELECT * FROM orders ORDER BY id DESC LIMIT 50")
    return jsonify({"orders": [row_to_order(r) for r in rows]}), 200


@app.put("/api/menu/meta")
@require_admin
def legacy_update_meta() -> tuple[Any, int]:
    return admin_update_menu_meta()


@app.post("/api/menu/categories")
@require_admin
def legacy_create_cat() -> tuple[Any, int]:
    return admin_create_category()


@app.put("/api/menu/categories/<int:cat_id>")
@require_admin
def legacy_update_cat(cat_id: int) -> tuple[Any, int]:
    return admin_update_category(cat_id)


@app.delete("/api/menu/categories/<int:cat_id>")
@require_admin
def legacy_delete_cat(cat_id: int) -> tuple[Any, int]:
    return admin_delete_category(cat_id)


@app.post("/api/menu/items")
@require_admin
def legacy_create_item() -> tuple[Any, int]:
    return admin_create_item()


@app.put("/api/menu/items/<int:item_id>")
@require_admin
def legacy_update_item(item_id: int) -> tuple[Any, int]:
    return admin_update_item(item_id)


@app.delete("/api/menu/items/<int:item_id>")
@require_admin
def legacy_delete_item(item_id: int) -> tuple[Any, int]:
    return admin_delete_item(item_id)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    default_host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    host = os.environ.get("HOST", default_host)
    app.run(host=host, port=port, debug=False)
