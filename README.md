# Caffora — Dynamic Restaurant Platform (Indiranagar, Bengaluru)

A full-stack specialty kitchen & roastery platform featuring two separate interfaces:
1. **Customer Website (`frontend/index.html`)** — Preserves Caffora's 3D hover-exploding Harvest Bowl hero, botanical sage & linen design, GPU 3D page-turning Menu Book priced in INR (`₹`), live database-driven menu cards & food photography, validated table bookings, live status tracker (`Pending`, `Waitlisted`, `Confirmed`, `Rejected`, `Cancelled`), colour-coded message-box pop-ups, and opt-in Web Push alerts (`frontend/sw.js`).
2. **Private Owner Admin Dashboard (`frontend/admin/login/` & `frontend/admin/`)** — Hidden from public navigation and secured with Argon2 password hashing, server-side expiring sessions, CSRF tokens, login rate limiting, dynamic Menu & Category CRUD, Cloudinary/local persistent image uploads, private reservation management, live dashboard stats, Web Push dispatch, and SMTP email notifications.

---

## Project Structure

```text
caffora/
├── .gitignore
├── netlify.toml                     # Netlify static hosting & clean URLs for frontend/
├── render.yaml                      # Render Web Service + PostgreSQL blueprint for backend/
├── README.md
├── start_caffora.ps1
├── backend/
│   ├── .env.example                 # Copy to backend/.env with your secrets
│   ├── app.py                       # Flask REST API (public + @require_admin endpoints)
│   ├── auth.py                      # Argon2 hashing, server sessions, CSRF, rate limiting
│   ├── create_admin.py              # CLI command to create/update the owner account
│   ├── database.py                  # Non-destructive schema migrations & data helpers
│   ├── db_adapter.py                # Unified SQLite (dev) + PostgreSQL (prod) adapter
│   ├── migrate_sqlite_to_postgres.py# Zero-data-loss SQLite -> PostgreSQL migrator
│   ├── notifications.py             # Owner & customer SMTP email + Web Push alerts
│   ├── storage.py                   # Validated Cloudinary / local image upload & safe delete
│   ├── requirements.txt
│   ├── uploads/                     # Local persistent image folder (dev fallback)
│   └── tests/
│       └── test_caffora_upgrade.py  # Automated security, menu, upload, push & booking tests
└── frontend/
    ├── index.html                   # Public Customer Website (zero admin links)
    ├── sw.js                        # Customer Web Push Service Worker
    ├── css/
    ├── js/
    ├── assets/
    └── admin/
        ├── login/index.html         # Private Owner Login (/admin/login)
        ├── index.html               # Protected Owner Dashboard (/admin/)
        ├── admin.css
        └── admin.js
```

---

## Running Locally in VS Code

### 1. Configure Environment & Install Packages
```powershell
cd backend
copy .env.example .env
pip install -r requirements.txt
```
Edit `backend/.env` and set your own strong `CAFFORA_SECRET_KEY`, `CAFFORA_ADMIN_EMAIL`, and `CAFFORA_ADMIN_PASSWORD` (plus optional `SMTP_*` / `CLOUDINARY_*` keys).

### 2. Create the Owner Admin Account (CLI)
```powershell
python backend/create_admin.py
```

### 3. Start Backend (`http://127.0.0.1:5000`) & Frontend (`http://127.0.0.1:5500`)
Open two VS Code terminals (or run `./start_caffora.ps1`):
```powershell
# Terminal 1
cd backend
python app.py
```
```powershell
# Terminal 2
cd frontend
python -m http.server 5500
```

- **Customer Website:** `http://127.0.0.1:5500/`
- **Private Owner Login:** `http://127.0.0.1:5500/admin/login/`

---

## Automated Tests
Run the full pytest suite:
```powershell
python -m pytest backend/tests/test_caffora_upgrade.py -v
```

---

## Production Deployment (Render + PostgreSQL + Netlify)
1. **Backend & Database (Render):**
   - Deploy `backend/` as a Render Python Web Service (`render.yaml` included) connected to a PostgreSQL database (`DATABASE_URL`).
   - Build command: `pip install -r requirements.txt`
   - Start command: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 8 --worker-class gthread --timeout 120`
   - Health check path: `/api/health`
   - Set environment variables: `CAFFORA_ENV=production`, `CAFFORA_SECRET_KEY`, `DATABASE_URL`, `CAFFORA_CORS_ORIGINS=https://your-site.netlify.app`, `CAFFORA_PUBLIC_SITE_URL=https://your-site.netlify.app`, `CAFFORA_ADMIN_*`, `CLOUDINARY_*` (for persistent uploaded food photos), and `SMTP_*` / `OWNER_EMAIL`.
2. **Frontend (Netlify):**
   - Deploy `frontend/` using `netlify.toml` (`publish = "frontend"`, empty build command).
   - Configure `DEFAULT_PROD_API` in `frontend/js/config.js` (or `window.CAFFORA_API_URL`) to point to your live Render URL.
3. **Optional SQLite -> PostgreSQL Data Migration:**
   ```powershell
   $env:DATABASE_URL="postgresql://user:pass@host:5432/caffora"
   python backend/migrate_sqlite_to_postgres.py
   ```
