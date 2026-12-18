"""
SMTP email, Web Push (VAPID), and in-dashboard notifications for Caffora owner and guests.
Credentials and VAPID private keys are loaded from environment variables or server-side
secrets storage and are never exposed to frontend code or public API responses.
"""

from __future__ import annotations

import base64
import html
import json
import logging
import os
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any
from urllib.parse import urlencode

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from db_adapter import DBConnection, get_conn

logger = logging.getLogger("caffora.notifications")


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def public_site_url() -> str:
    return (
        os.environ.get("CAFFORA_PUBLIC_SITE_URL", "http://127.0.0.1:5500").strip().rstrip("/")
        or "http://127.0.0.1:5500"
    )


def build_tracking_url(raw_token: str = "", reservation_code: str = "") -> str:
    base = public_site_url()
    if raw_token:
        return f"{base}/?{urlencode({'booking': raw_token})}#visit-section"
    if reservation_code:
        return f"{base}/?{urlencode({'code': reservation_code})}#visit-section"
    return f"{base}/#visit-section"


def _smtp_config() -> dict[str, Any]:
    host = os.environ.get("SMTP_HOST", "").strip()
    port_raw = os.environ.get("SMTP_PORT", "587").strip() or "587"
    try:
        port = int(port_raw)
    except ValueError:
        port = 587
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASS", "").strip()
    use_tls = os.environ.get("SMTP_USE_TLS", "true").strip().lower() in {"1", "true", "yes"}
    owner_email = os.environ.get("OWNER_EMAIL", "").strip()
    from_email = os.environ.get("FROM_EMAIL", "").strip() or user or "no-reply@caffora.in"
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "use_tls": use_tls,
        "owner_email": owner_email,
        "from_email": from_email,
    }


def is_smtp_configured() -> bool:
    cfg = _smtp_config()
    return bool(cfg["host"])


def _send_smtp_email(to_addr: str, subject: str, text_body: str, html_body: str) -> dict[str, Any]:
    cfg = _smtp_config()
    if not cfg["host"] or not to_addr:
        return {"sent": False, "reason": "smtp_not_configured"}

    msg = EmailMessage()
    msg["From"] = cfg["from_email"]
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(cfg["host"], cfg["port"], timeout=10) as server:
            if cfg["use_tls"]:
                server.starttls()
            if cfg["user"] and cfg["password"]:
                server.login(cfg["user"], cfg["password"])
            server.send_message(msg)
        return {"sent": True, "reason": "delivered"}
    except Exception as exc:
        logger.warning("SMTP delivery failed (%s): %s", type(exc).__name__, str(exc)[:120])
        return {"sent": False, "reason": "smtp_error"}


def create_dashboard_notification(
    db: DBConnection,
    notif_type: str,
    title: str,
    message: str,
    reference_id: int | None = None,
    created_at: str = "",
) -> int:
    return db.insert(
        """
        INSERT INTO admin_notifications (type, title, message, reference_id, is_read, created_at)
        VALUES (?, ?, ?, ?, 0, ?)
        """,
        (notif_type, title[:140], message[:320], reference_id, created_at),
    )


def send_owner_new_booking_email(reservation: dict[str, Any]) -> dict[str, Any]:
    cfg = _smtp_config()
    owner_email = cfg["owner_email"]
    if not owner_email:
        return {"sent": False, "reason": "owner_email_not_configured"}

    code = str(reservation.get("reservation_code", ""))
    date_s = str(reservation.get("date_str", ""))
    time_s = str(reservation.get("time_str", ""))
    guest_name = str(reservation.get("guest_name", ""))
    guest_phone = str(reservation.get("guest_phone", ""))
    guest_email = str(reservation.get("guest_email", ""))
    party = reservation.get("party_size", "")
    seating = str(reservation.get("seating_pref", ""))
    notes = str(reservation.get("notes") or "None")

    subject = f"[Caffora] New Table Request {code} — {date_s} at {time_s}"
    text_body = (
        f"New Pending Table Reservation at Caffora Indiranagar\n\n"
        f"Reference: {code}\n"
        f"Guest: {guest_name}\n"
        f"Phone: {guest_phone}\n"
        f"Email: {guest_email}\n"
        f"Date & Time: {date_s} at {time_s}\n"
        f"Guests: {party}\n"
        f"Seating: {seating}\n"
        f"Special Requests: {notes}\n\n"
        f"Sign in to the Caffora Admin Dashboard to confirm, waitlist, or reject this request."
    )
    html_body = f"""
    <div style="font-family:Georgia,serif;color:#1d261f;background:#f6f0e4;padding:24px;border-radius:10px;">
      <h2 style="margin-top:0;color:#24362a;">New Table Request &middot; {_esc(code)}</h2>
      <p><strong>Guest:</strong> {_esc(guest_name)}</p>
      <p><strong>Phone:</strong> {_esc(guest_phone)} &nbsp;|&nbsp; <strong>Email:</strong> {_esc(guest_email)}</p>
      <p><strong>When:</strong> {_esc(date_s)} at {_esc(time_s)} ({_esc(party)} guests)</p>
      <p><strong>Seating:</strong> {_esc(seating)}</p>
      <p><strong>Notes:</strong> {_esc(notes)}</p>
      <p style="margin-top:18px;font-size:13px;color:#5a6157;">Sign in to your Caffora Admin Dashboard to confirm, waitlist, or reject this reservation.</p>
    </div>
    """
    return _send_smtp_email(owner_email, subject, text_body, html_body)


def _send_customer_lifecycle_email(
    reservation: dict[str, Any],
    *,
    subject: str,
    headline: str,
    status_label: str,
    status_line: str,
    tracking_url: str,
    extra_note: str = "",
) -> dict[str, Any]:
    guest_email = (reservation.get("guest_email") or "").strip()
    if not guest_email or "@" not in guest_email:
        return {"sent": False, "reason": "no_customer_email"}

    code = str(reservation.get("reservation_code", ""))
    name = str(reservation.get("guest_name", "Guest") or "Guest")
    note_text = f"\nNote from Caffora: {extra_note}\n" if extra_note else ""
    note_html = f"<p><strong>Note from our team:</strong> {_esc(extra_note)}</p>" if extra_note else ""
    track_text = f"\nCheck live status anytime: {tracking_url}\n" if tracking_url else ""
    track_html = (
        f'<p style="margin:18px 0;"><a href="{_esc(tracking_url)}" '
        f'style="display:inline-block;padding:10px 18px;border-radius:999px;background:#24362a;'
        f'color:#f6f0e4;text-decoration:none;font-family:sans-serif;font-size:13px;">'
        f"View Live Booking Status</a></p>"
        if tracking_url
        else ""
    )

    text_body = (
        f"Hello {name},\n\n"
        f"{headline}\n"
        f"Current Status: {status_label}\n"
        f"{status_line}\n"
        f"Reference Code: {code}\n"
        f"{note_text}"
        f"{track_text}\n"
        f"Caffora Kitchen & Roastery\n"
        f"742, 12th Main Road, HAL 2nd Stage, Indiranagar, Bengaluru 560038\n"
        f"+91 80 4123 8890"
    )
    html_body = f"""
    <div style="font-family:Georgia,serif;color:#1d261f;background:#f6f0e4;padding:24px;border-radius:10px;border:1px solid #d8cab2;">
      <p style="font-size:12px;letter-spacing:0.15em;text-transform:uppercase;color:#b85d3b;">Caffora &middot; Indiranagar, Bengaluru</p>
      <h2 style="margin:8px 0 12px;color:#24362a;">{_esc(headline)}</h2>
      <p>Dear {_esc(name)},</p>
      <p><strong>Status:</strong> {_esc(status_label)}</p>
      <p>{_esc(status_line)}</p>
      <p><strong>Reference:</strong> {_esc(code)}</p>
      {note_html}
      {track_html}
      <hr style="border:none;border-top:1px solid #d8cab2;margin:18px 0;" />
      <p style="font-size:13px;color:#5a6157;">742, 12th Main Road, HAL 2nd Stage, Indiranagar, Bengaluru 560038<br/>Open Daily &middot; 07:30 AM &ndash; 10:30 PM</p>
    </div>
    """
    return _send_smtp_email(guest_email, subject, text_body, html_body)


def send_customer_booking_pending_email(
    reservation: dict[str, Any], raw_token: str = ""
) -> dict[str, Any]:
    """Send immediate Pending confirmation receipt + private live status link to guest."""
    code = str(reservation.get("reservation_code", ""))
    date_s = str(reservation.get("date_str", ""))
    time_s = str(reservation.get("time_str", ""))
    party = reservation.get("party_size", 2)
    seating = str(reservation.get("seating_pref", "Garden Courtyard"))
    tracking_url = build_tracking_url(raw_token=raw_token, reservation_code=code)

    return _send_customer_lifecycle_email(
        reservation,
        subject=f"Caffora Indiranagar — Table Request Received ({code})",
        headline="We have received your table request.",
        status_label="Pending Confirmation",
        status_line=(
            f"Our Indiranagar host team is reviewing your request for {party} guests "
            f"on {date_s} at {time_s} ({seating}). You will receive another update as soon as it is reviewed."
        ),
        tracking_url=tracking_url,
    )


def send_customer_booking_status_email(
    reservation: dict[str, Any], new_status: str
) -> dict[str, Any]:
    """Send status change update email (confirmed, waitlisted, rejected, cancelled)."""
    code = str(reservation.get("reservation_code", ""))
    date_s = str(reservation.get("date_str", ""))
    time_s = str(reservation.get("time_str", ""))
    party = reservation.get("party_size", 2)
    seating = str(reservation.get("seating_pref", "Garden Courtyard"))
    owner_note = str(reservation.get("admin_note") or "").strip()

    status_copy = {
        "confirmed": (
            f"Caffora Indiranagar — Your Table is Confirmed ({code})",
            "Your table in Indiranagar is confirmed.",
            "Confirmed",
            f"We look forward to welcoming you on {date_s} at {time_s} ({party} guests, {seating}).",
        ),
        "waitlisted": (
            f"Caffora Indiranagar — You Are on Our Priority Waitlist ({code})",
            "Your booking is currently on our priority waiting list.",
            "Waitlisted",
            f"Our tables for {date_s} at {time_s} ({party} guests, {seating}) are near capacity, so you are on our priority waiting list and will be notified immediately if a spot opens.",
        ),
        "rejected": (
            f"Caffora Indiranagar — Reservation Update ({code})",
            "Update on your table request.",
            "Unable to Accommodate",
            f"Unfortunately we are fully booked for {date_s} at {time_s} and could not accommodate this request.",
        ),
        "cancelled": (
            f"Caffora Indiranagar — Reservation Cancelled ({code})",
            "Your reservation has been cancelled.",
            "Cancelled",
            f"Reservation {code} for {date_s} at {time_s} has been marked as cancelled.",
        ),
    }

    subject, headline, label, line = status_copy.get(
        new_status,
        (
            f"Caffora Indiranagar — Reservation Update ({code})",
            "Update on your reservation.",
            new_status.title(),
            f"Reservation {code} for {date_s} at {time_s} is now {new_status}.",
        ),
    )

    return _send_customer_lifecycle_email(
        reservation,
        subject=subject,
        headline=headline,
        status_label=label,
        status_line=line,
        tracking_url=build_tracking_url(reservation_code=code),
        extra_note=owner_note,
    )


# ---------------------------------------------------------------------------
# Browser Web Push (VAPID)
# ---------------------------------------------------------------------------
def _vapid_subject() -> str:
    return (
        os.environ.get("VAPID_SUBJECT", "").strip()
        or os.environ.get("OWNER_EMAIL", "").strip()
        or "mailto:hello@caffora.in"
    )


def _export_public_b64(vapid: Vapid) -> str:
    raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _load_or_create_vapid() -> tuple[str, Vapid, str]:
    env_pub = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    env_priv = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    subject = _vapid_subject()
    if not subject.startswith(("mailto:", "https:")):
        subject = f"mailto:{subject}"

    if env_pub and env_priv:
        vapid = (
            Vapid.from_pem(env_priv.encode("utf-8"))
            if "BEGIN" in env_priv
            else Vapid.from_string(env_priv)
        )
        return env_pub, vapid, subject

    with get_conn() as db:
        pub_row = db.fetchone(
            "SELECT key_value FROM app_secrets WHERE key_name = 'vapid_public_b64'"
        )
        priv_row = db.fetchone(
            "SELECT key_value FROM app_secrets WHERE key_name = 'vapid_private_pem'"
        )
        if pub_row and priv_row:
            vapid = Vapid.from_pem(priv_row["key_value"].encode("utf-8"))
            return pub_row["key_value"], vapid, subject

        vapid = Vapid()
        vapid.generate_keys()
        pub_b64 = _export_public_b64(vapid)
        priv_pem = vapid.private_pem().decode("utf-8")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")

        for k_name, k_val in [("vapid_public_b64", pub_b64), ("vapid_private_pem", priv_pem)]:
            existing = db.fetchone("SELECT key_name FROM app_secrets WHERE key_name = ?", (k_name,))
            if existing:
                db.execute(
                    "UPDATE app_secrets SET key_value = ?, updated_at = ? WHERE key_name = ?",
                    (k_val, now, k_name),
                )
            else:
                db.execute(
                    "INSERT INTO app_secrets (key_name, key_value, updated_at) VALUES (?, ?, ?)",
                    (k_name, k_val, now),
                )
        return pub_b64, vapid, subject


def get_public_vapid_key() -> str:
    pub_b64, _vapid, _subject = _load_or_create_vapid()
    return pub_b64


def send_customer_push_notifications(
    reservation: dict[str, Any], new_status: str
) -> dict[str, Any]:
    """Push status notification strictly to subscriptions linked to this reservation."""
    res_id = reservation.get("id")
    if not res_id:
        return {"attempted": 0, "delivered": 0, "pruned": 0, "reason": "missing_reservation"}

    with get_conn() as db:
        subs = db.fetchall(
            "SELECT id, endpoint, p256dh, auth_secret FROM reservation_push_subscriptions WHERE reservation_id = ?",
            (res_id,),
        )

    if not subs:
        return {"attempted": 0, "delivered": 0, "pruned": 0, "reason": "no_subscriptions"}

    code = str(reservation.get("reservation_code", ""))
    date_s = str(reservation.get("date_str", ""))
    time_s = str(reservation.get("time_str", ""))
    owner_note = str(reservation.get("admin_note") or "").strip()

    status_titles = {
        "confirmed": ("Caffora Table Confirmed", f"{code} · {date_s} at {time_s} is confirmed!"),
        "waitlisted": ("Caffora Waitlist Update", f"{code} · Placed on our priority waiting list."),
        "rejected": ("Caffora Booking Update", f"{code} · Unavailable for {date_s} at {time_s}."),
        "cancelled": ("Caffora Booking Cancelled", f"{code} · Reservation marked cancelled."),
    }
    title, body = status_titles.get(
        new_status, ("Caffora Booking Update", f"{code} status updated to {new_status}.")
    )
    if owner_note:
        body = f"{body} — {owner_note[:90]}"

    # Notice: push payload holds zero personal details (only code, date/time, and status).
    payload = json.dumps(
        {
            "title": title,
            "body": body,
            "status": new_status,
            "reservation_code": code,
            "url": "/#visit-section",
        }
    )

    _, vapid, subject = _load_or_create_vapid()
    delivered = 0
    pruned_ids: list[int] = []

    for sub in subs:
        sub_info = {
            "endpoint": sub["endpoint"],
            "keys": {"p256dh": sub["p256dh"], "auth": sub["auth_secret"]},
        }
        try:
            webpush(
                subscription_info=sub_info,
                data=payload,
                vapid_private_key=vapid,
                vapid_claims={"sub": subject},
                ttl=86400,
            )
            delivered += 1
        except WebPushException as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if status_code in (404, 410):
                pruned_ids.append(int(sub["id"]))
            logger.warning("WebPushException (HTTP %s) on reservation %s", status_code, res_id)
        except Exception as exc:
            logger.warning("Web push failed (%s) on reservation %s", type(exc).__name__, res_id)

    if pruned_ids:
        with get_conn() as db:
            for pid in pruned_ids:
                db.execute("DELETE FROM reservation_push_subscriptions WHERE id = ?", (pid,))

    return {
        "attempted": len(subs),
        "delivered": delivered,
        "pruned": len(pruned_ids),
        "reason": "delivered" if delivered else "push_failed",
    }
