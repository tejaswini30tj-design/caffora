"""
Comprehensive automated verification suite for the upgraded Caffora platform.
Covers admin security, rate limiting, CSRF, menu & category CRUD, image upload/safety,
live customer menu sync, private reservations, email notifications, and SQLite migrations.
"""

from __future__ import annotations

import io
import os
import sqlite3
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _make_png_bytes(color=(180, 95, 62)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (120, 90), color=color)
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    db_file = tmp_path / "test_caffora.db"
    upload_folder = tmp_path / "uploads"
    upload_folder.mkdir()

    monkeypatch.setenv("CAFFORA_DB_PATH", str(db_file))
    monkeypatch.setenv("CAFFORA_UPLOAD_DIR", str(upload_folder))
    monkeypatch.setenv("CAFFORA_SECRET_KEY", "test-secret-key-for-pytest-123456")
    monkeypatch.setenv("CAFFORA_ADMIN_EMAIL", "owner@caffora.in")
    monkeypatch.setenv("CAFFORA_ADMIN_PASSWORD", "OwnerStrongPass!99")
    monkeypatch.setenv("CAFFORA_ADMIN_NAME", "Caffora Owner")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("CLOUDINARY_URL", raising=False)
    monkeypatch.delenv("CLOUDINARY_CLOUD_NAME", raising=False)

    import app as caffora_app
    import database as caffora_db

    caffora_db.init_db()
    client = caffora_app.app.test_client()
    return client, caffora_app, caffora_db, db_file, upload_folder


def _login_admin(client, email="owner@caffora.in", password="OwnerStrongPass!99"):
    res = client.post(
        "/api/admin/login",
        json={"email": email, "password": password},
        environ_base={"REMOTE_ADDR": "10.0.0.5"},
    )
    assert res.status_code == 200, res.get_json()
    data = res.get_json()
    headers = {
        "Authorization": f"Bearer {data['token']}",
        "X-CSRF-Token": data["csrf_token"],
    }
    return data, headers


# ---------------------------------------------------------------------------
# 1. ADMIN SECURITY TESTS
# ---------------------------------------------------------------------------
def test_admin_security_and_session_lifecycle(isolated_env):
    client, _app, _db, _db_file, _up = isolated_env

    # Unauthorized dashboard & legacy write routes must reject with 401
    for path in [
        "/api/admin/me",
        "/api/admin/overview",
        "/api/admin/items",
        "/api/admin/categories",
        "/api/admin/reservations",
        "/api/reservations",
        "/api/orders",
    ]:
        r = client.get(path)
        assert r.status_code == 401, f"{path} unexpectedly returned {r.status_code}"

    # No public registration endpoint
    assert client.post("/api/admin/register", json={"email": "x@y.com", "password": "123"}).status_code == 404

    # Incorrect password rejection
    bad = client.post(
        "/api/admin/login",
        json={"email": "owner@caffora.in", "password": "WrongPassword!"},
        environ_base={"REMOTE_ADDR": "10.0.0.11"},
    )
    assert bad.status_code == 401

    # Valid login succeeds
    login_data, headers = _login_admin(client)
    assert login_data["admin"]["email"] == "owner@caffora.in"

    # CSRF check: POST without X-CSRF-Token must fail with 403
    no_csrf = client.post(
        "/api/admin/categories",
        json={"name": "Cold Brews"},
        headers={"Authorization": headers["Authorization"]},
    )
    assert no_csrf.status_code == 403

    # Authorized access works
    me = client.get("/api/admin/me", headers=headers)
    assert me.status_code == 200
    assert me.get_json()["admin"]["email"] == "owner@caffora.in"

    # Logout invalidates token immediately
    out = client.post("/api/admin/logout", headers=headers)
    assert out.status_code == 200
    after_logout = client.get("/api/admin/me", headers=headers)
    assert after_logout.status_code == 401


def test_login_rate_limiting(isolated_env):
    client, *_ = isolated_env
    for _ in range(5):
        r = client.post(
            "/api/admin/login",
            json={"email": "owner@caffora.in", "password": "bad"},
            environ_base={"REMOTE_ADDR": "10.0.0.77"},
        )
        assert r.status_code == 401

    blocked = client.post(
        "/api/admin/login",
        json={"email": "owner@caffora.in", "password": "OwnerStrongPass!99"},
        environ_base={"REMOTE_ADDR": "10.0.0.77"},
    )
    assert blocked.status_code == 429


# ---------------------------------------------------------------------------
# 2. MENU, CATEGORY, IMAGE UPLOAD & CUSTOMER INTEGRATION TESTS
# ---------------------------------------------------------------------------
def test_menu_category_image_upload_and_customer_sync(isolated_env):
    client, _app, _db, _db_file, upload_folder = isolated_env
    _, headers = _login_admin(client)

    # Root & health check endpoints respond cleanly
    root_res = client.get("/")
    assert root_res.status_code == 200
    assert root_res.get_json()["service"] == "caffora-backend"
    assert client.get("/api/health").status_code == 200

    # Create category
    cat_res = client.post(
        "/api/admin/categories",
        json={"name": "Cold-Pressed Elixirs", "subtitle": "Fresh Bengaluru morning tonics"},
        headers=headers,
    )
    assert cat_res.status_code == 201
    cat_id = cat_res.get_json()["category"]["id"]

    # Invalid image upload rejected
    bad_img = client.post(
        "/api/admin/upload-image",
        data={"image": (io.BytesIO(b"not-an-image"), "malware.php")},
        content_type="multipart/form-data",
        headers=headers,
    )
    assert bad_img.status_code == 400

    # Valid PNG upload succeeds and serves over HTTP 200
    up1 = client.post(
        "/api/admin/upload-image",
        data={"image": (io.BytesIO(_make_png_bytes()), "elixir.png")},
        content_type="multipart/form-data",
        headers=headers,
    )
    assert up1.status_code == 201
    img1 = up1.get_json()
    assert img1["image_url"].startswith("/uploads/")
    assert client.get(img1["image_url"]).status_code == 200

    # Add new menu item with uploaded image
    add_res = client.post(
        "/api/admin/items",
        json={
            "category_id": cat_id,
            "name": "Amla Ginger Tonic",
            "description": "Wild Indian gooseberry with cold-pressed ginger.",
            "price": 210,
            "badge": "Vegan · GF",
            "brew_spec": "250 ml",
            "image_url": img1["image_url"],
            "image_storage_key": img1["image_storage_key"],
            "available": True,
            "featured": True,
        },
        headers=headers,
    )
    assert add_res.status_code == 201
    item = add_res.get_json()["item"]
    item_id = item["id"]

    # Verify change immediately appears on customer GET /api/menu
    pub_menu = client.get("/api/menu").get_json()
    pub_cat = next(c for c in pub_menu["categories"] if c["id"] == cat_id)
    pub_item = next(i for i in pub_cat["items"] if i["id"] == item_id)
    assert pub_item["name"] == "Amla Ginger Tonic"
    assert pub_item["price"] == 210.0
    assert pub_item["image_url"] == img1["image_url"]
    assert pub_item["featured"] is True
    assert "image_storage_key" not in pub_item

    # Shared image safety: create a second item using same storage_key
    item2_res = client.post(
        "/api/admin/items",
        json={
            "category_id": cat_id,
            "name": "Amla Tonic Large",
            "price": 290,
            "image_url": img1["image_url"],
            "image_storage_key": img1["image_storage_key"],
        },
        headers=headers,
    )
    assert item2_res.status_code == 201
    item2_id = item2_res.get_json()["item"]["id"]

    # Replace image on item 1 -> old file must NOT be deleted because item 2 still references it
    up2 = client.post(
        "/api/admin/upload-image",
        data={"image": (io.BytesIO(_make_png_bytes((60, 120, 80))), "elixir2.png")},
        content_type="multipart/form-data",
        headers=headers,
    )
    img2 = up2.get_json()
    upd = client.put(
        f"/api/admin/items/{item_id}",
        json={
            "price": 225,
            "image_url": img2["image_url"],
            "image_storage_key": img2["image_storage_key"],
            "available": False,
        },
        headers=headers,
    )
    assert upd.status_code == 200
    assert (upload_folder / img1["image_storage_key"].split("local:")[1]).exists()

    # Check updated price & Sold Out status on customer menu
    pub_menu2 = client.get("/api/menu").get_json()
    pub_item2 = next(
        i for c in pub_menu2["categories"] for i in c["items"] if i["id"] == item_id
    )
    assert pub_item2["price"] == 225.0
    assert pub_item2["available"] is False

    # Category deletion blocked while items remain
    assert client.delete(f"/api/admin/categories/{cat_id}", headers=headers).status_code == 409

    # Explicit DELETE /api/admin/items/<id>/image removes unused image cleanly
    rem_img = client.delete(f"/api/admin/items/{item_id}/image", headers=headers)
    assert rem_img.status_code == 200
    assert not (upload_folder / img2["image_storage_key"].split("local:")[1]).exists()

    # Delete items -> verify images cleaned up when no references remain -> delete category
    assert client.delete(f"/api/admin/items/{item_id}", headers=headers).status_code == 200
    assert client.delete(f"/api/admin/items/{item2_id}", headers=headers).status_code == 200
    assert not (upload_folder / img1["image_storage_key"].split("local:")[1]).exists()
    assert client.delete(f"/api/admin/categories/{cat_id}", headers=headers).status_code == 200

    # Verify deleted item no longer on customer website
    pub_menu3 = client.get("/api/menu").get_json()
    assert all(c["id"] != cat_id for c in pub_menu3["categories"])


# ---------------------------------------------------------------------------
# 3. PRIVATE RESERVATIONS & EMAIL NOTIFICATIONS TESTS
# ---------------------------------------------------------------------------
def test_reservation_lifecycle_privacy_and_emails(isolated_env, monkeypatch):
    client, _app, _db, _db_file, _up = isolated_env
    _, headers = _login_admin(client)

    # Configure SMTP env + mock smtplib.SMTP to verify real email dispatch & failure safety
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "bot@caffora.in")
    monkeypatch.setenv("SMTP_PASS", "app-pass")
    monkeypatch.setenv("OWNER_EMAIL", "owner@caffora.in")

    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=10):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self):
            pass

        def login(self, u, p):
            pass

        def send_message(self, msg):
            sent_messages.append((msg["To"], msg["Subject"]))

    import notifications

    monkeypatch.setattr(notifications.smtplib, "SMTP", FakeSMTP)

    # Customer submits booking -> verifies non-PII response, tracking token, & Pending receipt email
    sub = client.post(
        "/api/reservations",
        json={
            "guest_name": "Meera <Krishnan>",
            "guest_phone": "+91 98450 99887",
            "guest_email": "meera@example.in",
            "date_str": "2026-12-10",
            "time_str": "10:00",
            "party_size": 4,
            "seating_pref": "Garden Courtyard",
            "notes": "Gluten-free brunch table",
        },
    )
    assert sub.status_code == 201
    sub_body = sub.get_json()
    res_payload = sub_body["reservation"]
    tracking_token = sub_body["tracking_token"]
    assert len(tracking_token) >= 24
    assert res_payload["status"] == "pending"
    assert res_payload["reservation_code"].startswith("CAF-RES-")
    assert "guest_phone" not in res_payload
    assert "guest_email" not in res_payload
    assert "guest_name" not in res_payload
    assert any(to == "owner@caffora.in" for to, _subj in sent_messages)
    assert any(
        to == "meera@example.in" and "Received" in subj for to, subj in sent_messages
    )

    # Zero-PII live public status endpoint requires valid secret token
    assert client.get("/api/reservations/status?token=invalid-token-1234567890").status_code == 404
    pub_status = client.get(f"/api/reservations/status?token={tracking_token}")
    assert pub_status.status_code == 200
    pub_res = pub_status.get_json()["reservation"]
    assert pub_res["status"] == "pending"
    for sensitive in ("guest_name", "guest_phone", "guest_email", "notes", "status_token_hash", "id"):
        assert sensitive not in pub_res

    # Duplicate active booking rejected cleanly
    dup = client.post(
        "/api/reservations",
        json={
            "guest_name": "Meera Krishnan",
            "guest_phone": "+91 98450 99887",
            "guest_email": "meera@example.in",
            "date_str": "2026-12-10",
            "time_str": "10:00",
            "party_size": 4,
        },
    )
    assert dup.status_code == 409

    # Customer subscribes to browser push alerts for this booking (VAPID auto-generated cleanly)
    vapid_res = client.get("/api/push/vapid-public-key")
    assert vapid_res.status_code == 200
    assert len(vapid_res.get_json()["public_key"]) >= 40

    push_calls = []

    def fake_webpush(**kwargs):
        push_calls.append(kwargs)
        return MagicMock(status_code=201)

    monkeypatch.setattr(notifications, "webpush", fake_webpush)
    sub_push = client.post(
        "/api/push/subscribe",
        json={
            "tracking_token": tracking_token,
            "subscription": {
                "endpoint": "https://fcm.googleapis.com/fcm/send/sample-endpoint-1",
                "keys": {"p256dh": "BTestKey123", "auth": "AuthSecret123"},
            },
        },
    )
    assert sub_push.status_code == 201

    # Owner moves booking Pending -> Waitlisted -> triggers waitlist email & Web Push
    admin_res_list = client.get("/api/admin/reservations?status=pending", headers=headers).get_json()
    assert len(admin_res_list["reservations"]) == 1
    booking = admin_res_list["reservations"][0]
    assert booking["guest_email"] == "meera@example.in"
    assert "status_token_hash" not in booking

    waitlist = client.patch(
        f"/api/admin/reservations/{booking['id']}/status",
        json={"status": "waitlisted", "admin_note": "Priority #1 for courtyard seating."},
        headers=headers,
    )
    assert waitlist.status_code == 200
    assert waitlist.get_json()["reservation"]["status"] == "waitlisted"
    assert waitlist.get_json()["push_result"]["delivered"] == 1
    assert len(push_calls) == 1
    assert "Waitlist" in push_calls[0]["data"]
    assert "meera@example.in" not in push_calls[0]["data"]
    assert any(to == "meera@example.in" and "Waitlist" in subj for to, subj in sent_messages)

    # Scoped SSE stream emits waitlisted status immediately with ?once=1
    sse_resp = client.get(f"/api/reservations/events?token={tracking_token}&once=1")
    assert sse_resp.status_code == 200
    assert b'"status": "waitlisted"' in sse_resp.data

    # Owner confirms from Waitlisted -> triggers confirmed email & Web Push (testing 410 pruning)
    def gone_webpush(**_kwargs):
        err = notifications.WebPushException("Gone")
        resp_mock = MagicMock()
        resp_mock.status_code = 410
        err.response = resp_mock
        raise err

    monkeypatch.setattr(notifications, "webpush", gone_webpush)
    confirm = client.patch(
        f"/api/admin/reservations/{booking['id']}/status",
        json={"status": "confirmed", "admin_note": "Shaded corner reserved."},
        headers=headers,
    )
    assert confirm.status_code == 200
    assert confirm.get_json()["reservation"]["status"] == "confirmed"
    assert confirm.get_json()["push_result"]["pruned"] == 1
    assert confirm.get_json()["email_result"]["sent"] is True
    assert any(to == "meera@example.in" and "Confirmed" in subj for to, subj in sent_messages)

    # Multi-device backup lookup (Code + Email) works and rejects brute-force with 429
    bad_lookup = client.post(
        "/api/reservations/lookup",
        json={"reservation_code": res_payload["reservation_code"], "guest_email": "wrong@example.in"},
        environ_base={"REMOTE_ADDR": "10.0.0.88"},
    )
    assert bad_lookup.status_code == 404

    ok_lookup = client.post(
        "/api/reservations/lookup",
        json={"reservation_code": res_payload["reservation_code"], "guest_email": "meera@example.in"},
        environ_base={"REMOTE_ADDR": "10.0.0.89"},
    )
    assert ok_lookup.status_code == 200
    assert ok_lookup.get_json()["reservation"]["status"] == "confirmed"
    assert "guest_email" not in ok_lookup.get_json()["reservation"]
    assert client.get(
        f"/api/reservations/status?view={ok_lookup.get_json()['view_token']}"
    ).status_code == 200

    for _ in range(5):
        client.post(
            "/api/reservations/lookup",
            json={"reservation_code": "CAF-RES-000000", "guest_email": "guess@test.in"},
            environ_base={"REMOTE_ADDR": "10.0.0.91"},
        )
    assert (
        client.post(
            "/api/reservations/lookup",
            json={"reservation_code": res_payload["reservation_code"], "guest_email": "meera@example.in"},
            environ_base={"REMOTE_ADDR": "10.0.0.91"},
        ).status_code
        == 429
    )

    # Simulate SMTP outage during cancellation: status MUST still save cleanly!
    def broken_smtp(*_a, **_kw):
        raise ConnectionRefusedError("SMTP down")

    monkeypatch.setattr(notifications.smtplib, "SMTP", broken_smtp)
    cancel = client.patch(
        f"/api/admin/reservations/{booking['id']}/status",
        json={"status": "cancelled"},
        headers=headers,
    )
    assert cancel.status_code == 200
    assert cancel.get_json()["reservation"]["status"] == "cancelled"
    assert cancel.get_json()["email_result"]["sent"] is False

    # Rejected/cancelled cannot transition back to confirmed
    invalid_trans = client.patch(
        f"/api/admin/reservations/{booking['id']}/status",
        json={"status": "confirmed"},
        headers=headers,
    )
    assert invalid_trans.status_code == 409

    # Verify overview reflects real counts
    ov = client.get("/api/admin/overview", headers=headers).get_json()["stats"]
    assert ov["total_items"] == 16
    assert ov["total_reservations"] == 1
    assert ov["cancelled_reservations"] == 1
    assert ov["unread_notifications"] >= 1


# ---------------------------------------------------------------------------
# 4. NON-DESTRUCTIVE LEGACY SQLITE MIGRATION PRESERVATION TEST
# ---------------------------------------------------------------------------
def test_non_destructive_legacy_sqlite_migration(tmp_path, monkeypatch):
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.executescript(
        """
        CREATE TABLE menu_meta (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            book_title TEXT NOT NULL, book_subtitle TEXT NOT NULL,
            edition_label TEXT NOT NULL, cover_note TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, subtitle TEXT NOT NULL DEFAULT '', sort_order INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE menu_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT, category_id INTEGER NOT NULL,
            name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', price REAL NOT NULL,
            badge TEXT NOT NULL DEFAULT '', brew_spec TEXT NOT NULL DEFAULT '',
            available INTEGER NOT NULL DEFAULT 1, sort_order INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        CREATE TABLE orders (id INTEGER PRIMARY KEY AUTOINCREMENT, order_code TEXT NOT NULL, guest_name TEXT NOT NULL, table_or_pickup TEXT NOT NULL, items_json TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', total_amount REAL NOT NULL, status TEXT NOT NULL DEFAULT 'preparing', created_at TEXT NOT NULL);
        CREATE TABLE reservations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guest_name TEXT NOT NULL, contact TEXT NOT NULL,
            party_size INTEGER NOT NULL, date_str TEXT NOT NULL, time_str TEXT NOT NULL,
            seating_pref TEXT NOT NULL DEFAULT 'Garden Courtyard', notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
        );
        INSERT INTO menu_meta VALUES (1, 'Legacy Title', 'Sub', 'Ed', 'Note', '2026-01-01T00:00:00Z');
        INSERT INTO categories (name, subtitle, sort_order) VALUES ('Legacy Cat', 'Sub', 0);
        INSERT INTO menu_items (category_id, name, description, price, created_at) VALUES (1, 'Legacy Bowl', 'Yum', 250.0, '2026-01-01T00:00:00Z');
        INSERT INTO reservations (guest_name, contact, party_size, date_str, time_str, created_at) VALUES ('Rohan', 'rohan@test.in', 2, '2026-12-20', '11:00', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("CAFFORA_DB_PATH", str(legacy_db))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import database as caffora_db
    from db_adapter import get_conn

    caffora_db.init_db()

    with get_conn() as db:
        item = db.fetchone("SELECT * FROM menu_items WHERE name = 'Legacy Bowl'")
        assert item is not None
        assert item["price"] == 250.0
        assert item["updated_at"] == "2026-01-01T00:00:00Z"
        assert item["image_url"] == ""

        res = db.fetchone("SELECT * FROM reservations WHERE guest_name = 'Rohan'")
        assert res is not None
        assert res["status"] == "pending"
        assert res["guest_email"] == "rohan@test.in"
        assert res["reservation_code"].startswith("CAF-RES-")


def test_postgres_adapter_placeholder_and_migration_safety(monkeypatch):
    """Simulate full Postgres migration & seed through psycopg query parser to prevent placeholder bugs."""
    from psycopg._queries import PostgresQuery
    from psycopg.adapt import Transformer
    from db_adapter import DBConnection
    import database as caffora_db

    queries_seen = []

    class FakePgCursor:
        def __init__(self, rows):
            self._rows = rows

        def fetchone(self):
            return self._rows[0] if self._rows else None

        def fetchall(self):
            return list(self._rows)

    class FakePgRawConn:
        def execute(self, sql, params=None):
            queries_seen.append((sql, params))
            if params is not None:
                q = PostgresQuery(Transformer())
                q.convert(sql, params)
            low = sql.strip().lower()
            if "from schema_migrations" in low:
                return FakePgCursor([])
            if "count(*)" in low:
                return FakePgCursor([{"c": 0, "fails": 0, "unread": 0}])
            if "returning id" in low:
                return FakePgCursor([{"id": 1}])
            return FakePgCursor([])

    pg_db = DBConnection(FakePgRawConn(), is_pg=True)
    caffora_db.run_migrations(pg_db)
    caffora_db.seed_default_menu(pg_db)
    monkeypatch.setenv("CAFFORA_ADMIN_EMAIL", "owner@caffora.in")
    monkeypatch.setenv("CAFFORA_ADMIN_PASSWORD", "OwnerStrongPass!99")
    caffora_db._seed_env_admin_if_configured(pg_db)

    assert len(queries_seen) >= 25
    assert pg_db._adapt_sql("SELECT * FROM x WHERE name LIKE '%50%%' AND id = ?", has_params=True) == (
        "SELECT * FROM x WHERE name LIKE '%%50%%%%' AND id = %s"
    )
    assert pg_db._adapt_sql("SELECT * FROM x WHERE name LIKE '%Banana Bread%'", has_params=False) == (
        "SELECT * FROM x WHERE name LIKE '%Banana Bread%'"
    )
