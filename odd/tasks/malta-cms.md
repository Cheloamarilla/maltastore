# Malta CMS: inventory, sales, receipts and dashboard
Replace the Google Sheet with an admin web app inside the existing FastAPI project.
Branch: feat/cms. Stack: FastAPI + SQLAlchemy + Jinja (server-rendered). Money = integer Gs.

## Specs
- S1 "poder agregar unidades a un modelo que ya tenemos"
- S2 "registrar las ventas y que se descuente del inventario"
- S3 "tener un panel donde ver los numeros y el profit"
- S4 "agregar capturas de comprobantes de pago"
- S5 "dejamos atras el google sheets y lo tenemos todo en la web directamente"
- S6 "Un sitio robusto de gestion del emprendimiento."
- S7 "Hay veces que hacemos ventas con promociones o precios diferenciales, estaria bueno poder meter el modelo y el precio de venta de cada uno. El dashboard si puede tener el promedio de ganancias estimadas en cuanto a precio de lista, pero que muestre la diferencia por las promociones y demas"
- S8 "Varios usuarios con rol (admin y vendedor)" (accepted option: the seller registers sales and sees stock; only the admin sees costs, profit and settings)
- S9 "Disco del servidor" (receipts storage; behind a storage interface)
- S10 "Quiero desplegarlo con AWS amplify, creo que es una alternativa gratuita a supabase o algo asi.. y tambien hosting" (hosting undecided: DATABASE_URL and storage stay swappable)
- S11 "No puedo cargar directamente la imagen en la pagina? Para que se muestre ahi?" (upload product photos from the admin; shown on the public catalog)

## Assumptions (not in the user's words)
- Cost per unit is optional, entered per stock intake; profit = sale price - weighted average cost; units without cost are reported as "sin costo".
- Public catalog keeps its current template contract, now fed from the DB.

## Tasks
- T1 S5,S6 inline: foundation (config, db, models, deps pinned, app factory keeping `main:app`) | commit: fa392e3 (done)
- T2 S1,S2,S7 inline, test-first: inventory + sales services (stock calc, add units, sale decrement, oversell guard, void, avg cost) | commit: fa392e3 (done, 29 tests green)
- T3 S8,S6 inline: auth (scrypt, sessions, CSRF, roles), user admin, CLI bootstrap | commit: ebb63bb (done; independent verify run, 4 findings fixed, 140 tests green)
- T4 S1,S5 inline: stock/models admin UI + public catalog from DB + sheet import script | commit: 20b31db (done, 226 tests, import dry-run on live sheet: 7 models, 125 units, 85 sales)
- T5 S2,S4,S7,S9 inline: sales UI + receipt upload/serve (validated, auth-gated) | commit: 48d2d74 (done; independent verify run: no blockers; 302 tests)
- T6 S3,S7 inline: dashboard/stats (revenue, list-price delta, promo impact, profit, stock value) | commit: e95c118 (done, 326 tests; live e2e on real sheet data: panel/stock/nueva venta 200, visual check of panel and stock)
- T7 S6 inline: docs/README, final checks, review | commit: see git log (README rewritten; 328 tests green)
- T8 S11 delegated: product photo upload per color (private write, public read under /media/products), replaces URL-only flow | commit: 760c5f1 (done; independent verify run: no blockers; 371 tests) (Risk item 2: independent verify)

## Log
- L1 (user): "Podes hacer ahora un CMS, para poder controlar el stock desde una web administrativa? Asi dejamos atras el google sheets y lo tenemos todo en la web directamente. Tomando en cuenta poder agregar unidades a un modelo que ya tenemos, registrar las ventas y que se descuente del inventario, tener un panel donde ver los numeros y el profit, agregar capturas de comprobantes de pago. Un sitio robusto de gestion del emprendimiento."
- L2 (user answers): DB: "Quiero desplegarlo con AWS amplify, creo que es una alternativa gratuita a supabase o algo asi.. y tambien hosting"; receipts: "Disco del servidor"; cost: "Hay veces que hacemos ventas con promociones o precios diferenciales, estaria bueno poder meter el modelo y el precio de venta de cada uno. El dashboard si puede tener el promedio de ganancias estimadas en cuanto a precio de lista, pero que muestre la diferencia por las promociones y demas"; users: "Varios usuarios con rol (admin y vendedor)".
- L3 (evidence): T1+T2 delegated to gentle-ai-worker; pytest 29 passed. Slice boundary: redesign (e0e5fb6) and docs were separate commits; T1+T2 is one unit (~770 lines incl. tests) because model and services are inseparable. Later units are kept under ~400 lines each.
- L4 (evidence): T3 independently verified (gentle-ai-verify, live probes): S6/S8 met; fixed session revocation (session_epoch), COOKIE_SECURE default, per-IP cap, admin 404 page. Known gaps for deploy: no DB migrations tool (new columns need ALTER TABLE), rate limiter is per process and keyed on client IP (needs proxy headers when deployed).
- L5 (evidence): T4 committed 20b31db. T5 independently verified live (uploads, authz between sellers, oversell race 7/7 single-winner on SQLite). Added early 413 on oversized Content-Length. Open: Postgres row-lock path unexercised; proxy body-size cap needed at deploy; price 0 is allowed (gifts).
- L6 (evidence): e2e on a scratch DB imported from the live sheet found a bug (bootstrap admin skipped when the sheet-import system user exists); fixed test-first (bootstrap now keys on 'no admin exists'). Final suite: 328 passed. .env.example was blocked by the safety policy; env vars are documented in README. Hosting note recorded in README: Amplify cannot run FastAPI.
- L7 (user): "como hago para tener todo de cero? No puedo cargar directamente la imagen en la pagina? Para que se muestre ahi?"
- L8 (evidence): T8 photo upload verified live (upload validation, traversal on /media/products, receipts not reachable, crafted image_url cannot delete receipts). Fixed HEAD support test-first. Known: photos keep EXIF/GPS metadata (no Pillow re-encode); orphan files are not garbage-collected.
