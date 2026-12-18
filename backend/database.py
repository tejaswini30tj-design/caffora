"""
Database initialization, non-destructive migrations, and data helpers for Caffora.
Supports both local SQLite (`backend/caffora.db`) and production PostgreSQL (`DATABASE_URL`).
Preserves all existing menu, category, order, and reservation records across upgrades.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from typing import Any

from db_adapter import DBConnection, DEFAULT_SQLITE_PATH, get_conn, get_database_url, is_postgres_url

DEFAULT_META = {
    "book_title": "Caffora Kitchen Ledger",
    "book_subtitle": "Nourish Bowls · Estate Coffee · Vegan & Gluten-Free Bakehouse",
    "edition_label": "INDIRANAGAR, BENGALURU · SEASONAL MENU",
    "cover_note": (
        "Whole Karnataka grains, seasonal Nilgiri berries, sprouted seeds, and single-estate "
        "Chikmagalur roasts—prepared fresh each morning in our Indiranagar garden kitchen."
    ),
}

DEFAULT_CATEGORIES: list[dict[str, Any]] = [
    {
        "name": "Nourish & Oat Bowls",
        "subtitle": "Stone-ground rolled oats · cold-whipped yogurt · sprouted seeds & orchard fruit",
        "items": [
            {
                "name": "Caffora Harvest Oats & Berry Bowl",
                "description": (
                    "Slow-soaked steel-cut oats folded with vanilla Greek yogurt, fresh Nilgiri "
                    "blueberries, figs, toasted almonds, pumpkin & chia seeds, and wild Coorg honey."
                ),
                "price": 360,
                "badge": "House Signature",
                "brew_spec": "High Protein · GF Option",
                "featured": True,
            },
            {
                "name": "Coorg Cacao & Roasted Almond Acai Bowl",
                "description": (
                    "Thick organic acai and single-origin Coorg dark cacao base layered with crisp "
                    "buckwheat granola, banana, cacao nibs, and stone-ground almond butter."
                ),
                "price": 390,
                "badge": "Vegan · GF",
                "brew_spec": "No Refined Sugar",
                "featured": False,
            },
            {
                "name": "Warm Millet, Avocado & Roasted Pumpkin Bowl",
                "description": (
                    "Toasted foxtail millet over baby spinach with miso-glazed roasted pumpkin, "
                    "hass avocado, toasted sesame, pomegranate, and herb-lemon tahini."
                ),
                "price": 420,
                "badge": "Vegan · GF",
                "brew_spec": "Served Warm · 480 kcal",
                "featured": False,
            },
            {
                "name": "Matcha Chia & Alphonso Mango Bowl",
                "description": (
                    "Coconut milk chia pudding whisked with first-harvest matcha, fresh mango "
                    "cubes, toasted coconut flakes, flax seeds, and crushed pistachios."
                ),
                "price": 370,
                "badge": "Dairy Free · GF",
                "brew_spec": "Omega-3 Rich",
                "featured": False,
            },
        ],
    },
    {
        "name": "Artisan Wraps & Sourdough",
        "subtitle": "Hand-rolled ragi & whole-millet flatbreads · slow-fermented country loaves",
        "items": [
            {
                "name": "Charred Paneer & Herb Pesto Millet Wrap",
                "description": (
                    "Warm pearl-millet roti filled with grilled artisanal malai paneer, basil-walnut "
                    "pesto, pickled red cabbage, baby arugula, and roasted pepper hummus."
                ),
                "price": 340,
                "badge": "House Favorite",
                "brew_spec": "High Protein · Fresh Herb",
                "featured": True,
            },
            {
                "name": "Smoked Chickpea, Tahini & Slaw Wrap",
                "description": (
                    "Cumin-roasted Kabuli chickpeas, crunchy fennel slaw, pomegranate molasses, "
                    "avocado mash, and lemon-garlic tahini wrapped in warm spinach flatbread."
                ),
                "price": 320,
                "badge": "Vegan",
                "brew_spec": "Plant-Based · 22g Protein",
                "featured": False,
            },
            {
                "name": "Avocado, Sprouted Moong & Dukkah Toast",
                "description": (
                    "48-hour fermented sourdough topped with smashed avocado, crunchy sprouted "
                    "green moong, roasted hazelnut dukkah, microgreens, and cold-pressed olive oil."
                ),
                "price": 350,
                "badge": "Vegan",
                "brew_spec": "Sourdough · Sprouted",
                "featured": False,
            },
            {
                "name": "Grilled Herbed Chicken & Quinoa Wrap",
                "description": (
                    "Free-range herb-marinated chicken breast, fluffy tri-color quinoa, roasted "
                    "bell peppers, crisp cucumber, and Greek yogurt mint-tzatziki."
                ),
                "price": 380,
                "badge": "High Protein",
                "brew_spec": "34g Protein · Whole Wheat",
                "featured": False,
            },
        ],
    },
    {
        "name": "Gluten-Free & Vegan Kitchen",
        "subtitle": "100% wheat-free flours · ragi, buckwheat, almond meal & plant milks",
        "items": [
            {
                "name": "Ragi & Almond Flour Banana Bread",
                "description": (
                    "Sprouted Karnataka finger millet and roasted almond meal loaf sweetened only "
                    "with ripe Elaichi bananas, toasted walnuts, and dark cacao chunks."
                ),
                "price": 240,
                "badge": "Gluten Free · Vegan",
                "brew_spec": "Baked Fresh 7:30 AM",
                "featured": True,
            },
            {
                "name": "Buckwheat & Raw Cacao Energy Tart",
                "description": (
                    "Activated buckwheat and medjool date crust filled with silky avocado-cacao "
                    "ganache, sea salt flakes, and toasted hazelnuts."
                ),
                "price": 290,
                "badge": "Gluten Free · Vegan",
                "brew_spec": "Raw · Zero Refined Sugar",
                "featured": False,
            },
            {
                "name": "Malabar Coconut Curry & Tofu Harvest Bowl",
                "description": (
                    "Simmered lemongrass coconut broth over organic red matta rice, crispy sesame "
                    "tofu, steamed greens, toasted cashews, and charred lime."
                ),
                "price": 430,
                "badge": "Gluten Free · Vegan",
                "brew_spec": "Warm Savory Bowl",
                "featured": False,
            },
            {
                "name": "Cashew Cream & Berry Chia Parfait",
                "description": (
                    "Whipped roasted cashew crema layered with organic chia jelly, poached seasonal "
                    "figs, hemp hearts, and toasted pumpkin seed brittle."
                ),
                "price": 320,
                "badge": "Gluten Free · Vegan",
                "brew_spec": "Cold Chilled Jar",
                "featured": False,
            },
        ],
    },
    {
        "name": "Estate Coffee & Botanicals",
        "subtitle": "Chikmagalur single-estate Arabica · house oat & almond milks · zero syrups",
        "items": [
            {
                "name": "Chikmagalur Single-Estate Pour Over",
                "description": (
                    "Hand-poured Bababudangiri washed Arabica brewed through Kalita Wave with "
                    "notes of roasted cacao, wild orange blossom, and jaggery finish."
                ),
                "price": 240,
                "badge": "Single Origin",
                "brew_spec": "260 ml · 93°C · V60",
                "featured": True,
            },
            {
                "name": "Caffora Filter Kaapi — Estate Reserve",
                "description": (
                    "100% shade-grown Arabica brass-filter decoction paired with textured A2 milk "
                    "or house oat milk, gently sweetened with organic palm jaggery."
                ),
                "price": 190,
                "badge": "Bengaluru Classic",
                "brew_spec": "180 ml · Brass Davara",
                "featured": False,
            },
            {
                "name": "Jaggery & Cinnamon Oat Flat White",
                "description": (
                    "Double ristretto pulled at 9 bars folded into velvety steamed barista oat milk, "
                    "infused with Ceylon cinnamon and unrefined sugarcane jaggery."
                ),
                "price": 270,
                "badge": "Vegan Option",
                "brew_spec": "190 ml · 62°C Microfoam",
                "featured": False,
            },
            {
                "name": "Cold-Pressed Ginger Turmeric Tonic",
                "description": (
                    "Sparkling botanical tonic layered with slow-steeped estate cold brew, fresh "
                    "Alleppey turmeric juice, ginger root, and crushed mint."
                ),
                "price": 280,
                "badge": "Iced · Zero Sugar",
                "brew_spec": "290 ml · Refreshing",
                "featured": False,
            },
        ],
    },
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _pk_col(db: DBConnection) -> str:
    return "SERIAL PRIMARY KEY" if db.is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"


def _backup_sqlite_before_migration() -> None:
    if is_postgres_url():
        return
    sqlite_path = os.environ.get("CAFFORA_DB_PATH", DEFAULT_SQLITE_PATH)
    if os.path.exists(sqlite_path) and os.path.getsize(sqlite_path) > 0:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        backup_path = f"{sqlite_path}.backup-{stamp}"
        # Keep only one automatic backup per run if none exists from the exact second
        if not os.path.exists(backup_path):
            shutil.copy2(sqlite_path, backup_path)


def _applied_migrations(db: DBConnection) -> set[str]:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        )
        """
    )
    rows = db.fetchall("SELECT version FROM schema_migrations")
    return {r["version"] for r in rows}


def _record_migration(db: DBConnection, version: str) -> None:
    db.execute(
        "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        (version, utc_now_iso()),
    )


def _ensure_column(db: DBConnection, table: str, column: str, definition: str) -> None:
    cols = db.table_columns(table)
    if column not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def run_migrations(db: DBConnection) -> None:
    """Idempotent, non-destructive migrations preserving all existing data."""
    applied = _applied_migrations(db)
    pk = _pk_col(db)
    real_t = "DOUBLE PRECISION" if db.is_postgres else "REAL"

    if "001_initial_tables" not in applied:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS menu_meta (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                book_title TEXT NOT NULL,
                book_subtitle TEXT NOT NULL,
                edition_label TEXT NOT NULL,
                cover_note TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS categories (
                id {pk},
                name TEXT NOT NULL,
                subtitle TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS menu_items (
                id {pk},
                category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                price {real_t} NOT NULL,
                badge TEXT NOT NULL DEFAULT '',
                brew_spec TEXT NOT NULL DEFAULT '',
                available INTEGER NOT NULL DEFAULT 1,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS orders (
                id {pk},
                order_code TEXT NOT NULL,
                guest_name TEXT NOT NULL,
                table_or_pickup TEXT NOT NULL,
                items_json TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                total_amount {real_t} NOT NULL,
                status TEXT NOT NULL DEFAULT 'preparing',
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS reservations (
                id {pk},
                guest_name TEXT NOT NULL,
                contact TEXT NOT NULL,
                party_size INTEGER NOT NULL,
                date_str TEXT NOT NULL,
                time_str TEXT NOT NULL,
                seating_pref TEXT NOT NULL DEFAULT 'Garden Courtyard',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        _record_migration(db, "001_initial_tables")

    if "002_admin_and_security" not in applied:
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS admins (
                id {pk},
                email TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'owner',
                created_at TEXT NOT NULL,
                last_login_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS admin_sessions (
                id {pk},
                admin_id INTEGER NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                csrf_token TEXT NOT NULL,
                ip_address TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                expires_at TEXT NOT NULL,
                revoked_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS login_attempts (
                id {pk},
                identifier TEXT NOT NULL,
                ip_address TEXT NOT NULL DEFAULT '',
                attempted_at TEXT NOT NULL,
                success INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS admin_notifications (
                id {pk},
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                reference_id INTEGER,
                is_read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_admin_sessions_token ON admin_sessions(token_hash)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_login_attempts_lookup ON login_attempts(identifier, ip_address, attempted_at)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_notifications_unread ON admin_notifications(is_read, created_at)"
        )
        _record_migration(db, "002_admin_and_security")

    if "003_menu_and_reservation_upgrades" not in applied:
        # Take SQLite backup before altering existing populated tables
        _backup_sqlite_before_migration()

        _ensure_column(db, "menu_items", "image_url", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "menu_items", "image_storage_key", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "menu_items", "featured", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "menu_items", "updated_at", "TEXT NOT NULL DEFAULT ''")

        # Backfill updated_at safely without overwriting any created_at values
        db.execute(
            "UPDATE menu_items SET updated_at = created_at WHERE updated_at = '' OR updated_at IS NULL"
        )
        # Mark house signatures / top picks as featured initially if none set
        featured_cnt = db.fetchone("SELECT COUNT(*) AS c FROM menu_items WHERE featured = 1")
        if featured_cnt and int(featured_cnt["c"]) == 0:
            db.execute(
                """
                UPDATE menu_items
                SET featured = 1
                WHERE badge IN ('House Signature', 'House Favorite', 'Single Origin')
                   OR name LIKE ?
                """,
                ("%Banana Bread%",),
            )

        _ensure_column(db, "reservations", "reservation_code", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "reservations", "guest_phone", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "reservations", "guest_email", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "reservations", "status", "TEXT NOT NULL DEFAULT 'pending'")
        _ensure_column(db, "reservations", "admin_note", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "reservations", "reviewed_at", "TEXT NOT NULL DEFAULT ''")

        # Backfill any existing reservation rows cleanly without losing data
        existing_res = db.fetchall(
            "SELECT id, contact, reservation_code FROM reservations WHERE reservation_code = '' OR guest_phone = ''"
        )
        for r in existing_res:
            code = r["reservation_code"] or f"CAF-RES-{1000 + int(r['id'])}"
            contact = (r["contact"] or "").strip()
            g_email = contact if "@" in contact else ""
            g_phone = "" if "@" in contact else contact
            db.execute(
                """
                UPDATE reservations
                SET reservation_code = ?,
                    guest_email = CASE WHEN guest_email = '' THEN ? ELSE guest_email END,
                    guest_phone = CASE WHEN guest_phone = '' THEN ? ELSE guest_phone END
                WHERE id = ?
                """,
                (code, g_email, g_phone, r["id"]),
            )

        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_menu_items_cat_order ON menu_items(category_id, sort_order, id)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_menu_items_featured ON menu_items(featured, available)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_reservations_status_date ON reservations(status, date_str)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_reservations_code ON reservations(reservation_code)"
        )
        _record_migration(db, "003_menu_and_reservation_upgrades")

    if "004_waitlist_tracking_and_push" not in applied:
        _backup_sqlite_before_migration()

        _ensure_column(db, "reservations", "status_token_hash", "TEXT NOT NULL DEFAULT ''")
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_reservations_token_hash ON reservations(status_token_hash)"
        )
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS reservation_push_subscriptions (
                id {pk},
                reservation_id INTEGER NOT NULL REFERENCES reservations(id) ON DELETE CASCADE,
                endpoint TEXT NOT NULL,
                p256dh TEXT NOT NULL,
                auth_secret TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(reservation_id, endpoint)
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS app_secrets (
                key_name TEXT PRIMARY KEY,
                key_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS status_lookup_attempts (
                id {pk},
                ip_address TEXT NOT NULL,
                reservation_code TEXT NOT NULL DEFAULT '',
                attempted_at TEXT NOT NULL,
                success INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_status_lookup_ip ON status_lookup_attempts(ip_address, attempted_at)"
        )
        _record_migration(db, "004_waitlist_tracking_and_push")


def seed_default_menu(db: DBConnection) -> None:
    """Populate initial Caffora menu ONLY when menu_meta / categories are empty."""
    now = utc_now_iso()
    db.execute(
        """
        INSERT INTO menu_meta (id, book_title, book_subtitle, edition_label, cover_note, updated_at)
        VALUES (1, ?, ?, ?, ?, ?)
        """,
        (
            DEFAULT_META["book_title"],
            DEFAULT_META["book_subtitle"],
            DEFAULT_META["edition_label"],
            DEFAULT_META["cover_note"],
            now,
        ),
    )

    for cat_idx, cat in enumerate(DEFAULT_CATEGORIES):
        cat_id = db.insert(
            "INSERT INTO categories (name, subtitle, sort_order) VALUES (?, ?, ?)",
            (cat["name"], cat["subtitle"], cat_idx),
        )
        for item_idx, item in enumerate(cat["items"]):
            db.insert(
                """
                INSERT INTO menu_items
                (category_id, name, description, price, badge, brew_spec, image_url, image_storage_key, available, featured, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, '', '', 1, ?, ?, ?, ?)
                """,
                (
                    cat_id,
                    item["name"],
                    item["description"],
                    float(item["price"]),
                    item["badge"],
                    item["brew_spec"],
                    1 if item.get("featured") else 0,
                    item_idx,
                    now,
                    now,
                ),
            )


def _seed_env_admin_if_configured(db: DBConnection) -> None:
    """Create initial admin account from env vars ONLY if no admin exists yet."""
    count_row = db.fetchone("SELECT COUNT(*) AS c FROM admins")
    if count_row and int(count_row["c"]) > 0:
        return
    email = os.environ.get("CAFFORA_ADMIN_EMAIL", "").strip().lower()
    password = os.environ.get("CAFFORA_ADMIN_PASSWORD", "")
    name = os.environ.get("CAFFORA_ADMIN_NAME", "Caffora Owner").strip() or "Caffora Owner"
    if not email or not password:
        return
    from auth import hash_password

    now = utc_now_iso()
    db.insert(
        """
        INSERT INTO admins (email, name, password_hash, role, created_at, last_login_at)
        VALUES (?, ?, ?, 'owner', ?, '')
        """,
        (email, name, hash_password(password), now),
    )


def init_db() -> None:
    """Run non-destructive migrations and seed defaults only when tables are empty."""
    with get_conn() as db:
        run_migrations(db)
        meta_exists = db.fetchone("SELECT 1 AS ok FROM menu_meta WHERE id = 1")
        if not meta_exists:
            seed_default_menu(db)
        _seed_env_admin_if_configured(db)


def fetch_full_menu(include_unavailable: bool = True) -> dict[str, Any]:
    with get_conn() as db:
        meta_row = db.fetchone("SELECT * FROM menu_meta WHERE id = 1")
        cat_rows = db.fetchall("SELECT * FROM categories ORDER BY sort_order ASC, id ASC")
        item_rows = db.fetchall("SELECT * FROM menu_items ORDER BY sort_order ASC, id ASC")

        items_by_cat: dict[int, list[dict[str, Any]]] = {}
        for item in item_rows:
            item["available"] = bool(item.get("available", 1))
            item["featured"] = bool(item.get("featured", 0))
            if not include_unavailable and not item["available"]:
                continue
            items_by_cat.setdefault(int(item["category_id"]), []).append(item)

        categories: list[dict[str, Any]] = []
        for cat in cat_rows:
            cat["items"] = items_by_cat.get(int(cat["id"]), [])
            categories.append(cat)

        return {
            "meta": meta_row if meta_row else dict(DEFAULT_META),
            "categories": categories,
        }


def row_to_order(row: dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    try:
        d["items"] = json.loads(d.pop("items_json"))
    except Exception:
        d["items"] = []
    return d
