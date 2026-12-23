# Plan: deploy Malta Store on Render (free, no card)

Status: NOT started. Nothing here has been run on Render or on Postgres.
Branch to build on: `feat/cms` (371 tests passing on SQLite).

## Goal
Run the app for free with no credit card:
Render (web, free) + Neon (Postgres, free) + external object storage for files.

## Why this stack
- Render free web service: runs `uvicorn`, but sleeps after 15 min without traffic and has an ephemeral disk.
- Neon free Postgres: persistent DB (Render's own free Postgres expires after ~30 days).
- External storage: Render's disk is wiped on every deploy/restart, so photos and receipts must live elsewhere.
- No card anywhere means no surprise charges. Going over a limit suspends the service instead.

## Known limits (verify again before relying on them; sources dated 2026)
- Render free: 750 instance hours/month per workspace. One always-on service uses ~744 h. Do NOT create a second free web service.
- Render free: ~5 GB outbound bandwidth/month. Suspends free services if exceeded and no card is on file. Serve product photos from the external storage, not from Render.
- Sleep after 15 min idle; cold start is about a minute (not measured with this app).
- Free plan is not meant for production; terms may change.

## Tasks

### T1. Health endpoint
- Add `GET /health` returning `{"status": "ok"}`, no DB access, no auth.
- Test: 200, JSON body, works without a session.
- Used by the external pinger.

### T2. Normalize DATABASE_URL (likely blocker)
- Neon/Render give `postgresql://...` or `postgres://...`.
- SQLAlchemy would pick the `psycopg2` driver, but the installed driver is `psycopg` (v3).
- In `app/config.py` or `app/db.py`, rewrite the scheme to `postgresql+psycopg://`.
- Confirm the driver in `requirements.txt` first (read it; this was inferred, not run).
- Test the rewrite with unit tests for `postgres://`, `postgresql://`, `sqlite:///`.

### T3. Run the suite against Postgres
- Docker is available locally: `docker run -e POSTGRES_PASSWORD=... -p 5432:5432 postgres:16`.
- Run the whole test suite with `DATABASE_URL` pointing at it.
- Things most likely to differ from SQLite:
  - row locking when selling (`SELECT ... FOR UPDATE`) in `app/services/inventory.py`
  - per-day grouping in `app/services/stats.py`
  - integer/boolean/datetime typing, case-sensitive string comparison
- Fix any difference and pin it with a test. Never weaken existing tests.

### T4. Alembic migrations
- There is no migration tool; schema changes were manual `ALTER TABLE`.
- Add Alembic, create the baseline migration from the current models, and run it on start (or as a pre-deploy command).
- Keep `create_all` out of production paths once Alembic exists.

### T5. Storage adapters for photos and receipts
- Today: `app/storage.py` writes to `UPLOAD_DIR` (receipts private under `receipts/`, photos public under `products/`).
- Introduce a small storage interface (save, read/stream, delete, public URL) with two backends:
  - local disk (current behavior, default, keeps working for VPS/local)
  - S3-compatible object storage (for example Supabase Storage or Cloudflare R2; check which one needs no card at the time).
- Receipts stay private: serve through the authenticated route (stream from storage) or signed URLs. Never make the receipts bucket public.
- Photos: public URL from the storage, so Render does not spend bandwidth on them.
- Select backend via env var (for example `STORAGE_BACKEND=local|s3`) plus credentials.
- Test the adapter against a local S3-compatible service in Docker (for example MinIO).
- Existing behavior to keep: 5 MB image cap, content checks, private receipts, `/media/products/{name}` GET and HEAD.

### T6. Render configuration
- Verify whether Render reads the `Procfile`; otherwise set the start command by hand:
  `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Add `render.yaml` only if it helps and needs no paid feature.
- Env vars on Render: `APP_ENV=production`, `SECRET_KEY`, `DATABASE_URL`, `COOKIE_SECURE=true`, storage credentials, `ADMIN_USERNAME`, `ADMIN_PASSWORD` (first boot only, then remove the password).
- Run migrations on deploy.
- Behind Render's proxy: check how the login rate limiter sees client IPs (it keys on client IP; forwarded headers may be needed).

### T7. Keep-alive ping
- Create a monitor on UptimeRobot or cron-job.org hitting `/health` every 5-10 min.
- Confirm the minimum interval their free plan allows when creating it.
- Optional: ping only 08:00-22:00 Paraguay time (~430 h/month) to leave hour headroom.

### T8. Backups
- Neon free has limited history; export regularly: `pg_dump` to a file you keep elsewhere.
- Object storage: periodically copy the bucket.
- Write a short restore procedure and test it once.

### T9. Docs
- Update README: deploy section for Render, storage env vars, ping, backups.
- Document that the free plan can sleep, be suspended, or change terms.

## Acceptance checks (do not mark done without these)
- Full test suite green on SQLite AND on Postgres.
- Storage adapter tests green for local and S3-compatible backends.
- A real deploy on the owner's Render account: login, create model, add stock, make a sale, upload a receipt and a photo, redeploy, and confirm data and files survived.
- Measure the real cold-start time and confirm the ping keeps the service awake.
- Confirm no card is attached to Render, Neon or the storage provider.

## Known gaps carried over
- Imported sheet sales are dated today and have no cost, so dashboard profit is 0 until costs are loaded.
- Orphan files are never cleaned up.
- Photos keep EXIF/GPS metadata (no Pillow).
- A reverse proxy body-size cap is not configurable on Render; the app enforces `MAX_UPLOAD_MB` itself.

## Alternatives considered
- Simafri free VPS: needs your own domain, waitlist, homepage links. No code changes needed (disk and SQLite work). Roughly 150,000 Gs/year for a `.com.py`.
- Static catalog on Netlify + admin on the owner's PC: viable if sales are only entered from one machine; needs a static export script.
- Netlify/Amplify full backend: would require rewriting the app in JS/TS. Not recommended.
- Oracle Always Free: best technically but requires a card.
