# Malta Render deploy: free hosting without a card
Make the CMS deployable on Render (free) + Neon Postgres + external object storage. Plan: docs/deploy-render-plan.md.
Branch: feat/cms (continuing). Nothing here is verified on a real Render account until T9.

## Specs
- S1 "Confirmas que funciona bien con render?" (must be proven: Postgres, storage, deploy)
- S2 "se puede configurar el ping para evitar ese minuto de espera?" (/health for an external pinger)
- S3 "Lo que tengo miedo es que me venga un recargo de la nada a la tarjeta" (no card anywhere; nothing that needs a paid feature)
- S4 "dale, vamos con esa" (implement docs/deploy-render-plan.md)

## Tasks
- T1 S2 inline, test-first: GET /health | commit: 40f9881 (done, 374 tests)
- T2 S1 inline, test-first: normalize DATABASE_URL for psycopg3 | commit: 40f9881 (done, 378 tests)
- T3 S1 inline: run full suite against Postgres in Docker, fix differences | commit: see git log (done: 378 passed on postgres:16 via TEST_DATABASE_URL, dialect confirmed; NOT covered: concurrent oversell/row-lock race)
- T4 S1 inline: Alembic baseline migration, run on deploy | commit: see git log (done: baseline 0001; app start/CLI/import now call migrate.upgrade; legacy create_all DBs are stamped; 382 pass on sqlite and postgres; real boot on empty pg16 created tables + admin)
- T5 S1,S3 inline: storage adapters (S3-compatible), receipts private, photos public | commit: see git log (impl done: S3Storage + STORAGE_BACKEND/S3_* env + startup validation; 401 pass on sqlite and pg16; real HTTP probe against moto_server OK; NOT tested against Supabase itself; independent verify run: no blockers; follow-up commit logs storage outages on read and fixes the 'disco' flash; KNOWN GAP: S3 failure on model create/edit returns 500 (no data written)) (Risk item 2: independent verify)
- T6 S1 inline: Render start command, env, proxy/IP handling | commit: see git log (done: render.yaml (free plan), .python-version 3.14, Procfile+start cmd use --no-proxy-headers, TRUSTED_PROXY_HOPS client-IP parsing for the rate limiter, 413 pass; boot verified locally with APP_ENV=production on pg16 + s3(moto server). Render facts from explore: Procfile NOT read, no pre-deploy on free -> migrations at app start, Python 3.14 supported, card not required. UNCONFIRMED: how many XFF entries Render adds (hops=1 is the fail-safe default; verify in T9), Blueprint without card)
- T7 S2 user: external ping monitor | pending (user action)
- T8 S1,S3 inline: backups + restore procedure, README | commit: see git log (done: scripts/backup.sh tested dump/restore roundtrip on pg16; README Render section; 413 pass; nothing tested on Neon/Supabase/Render)
- T9 S1 user: real deploy checks on the owner's Render account | pending (user action)

## Log
L1 "dale, vamos con esa" (after: "Guarda el plan para render en un .md para implementarlo cuando tenga tokens")

Slice note: the T1-T2 commit sits on top of the already large feat/cms branch (7.5k lines since main); deliver the Render work as its own PR slice(s) starting after 40f9881.
