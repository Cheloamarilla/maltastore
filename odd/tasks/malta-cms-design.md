# Malta CMS design notes (companion to malta-cms.md)

## Layout (all under maltastore/)
- `main.py`: `from app import create_app; app = create_app()` (Procfile `uvicorn main:app` keeps working).
- `app/config.py` (env: DATABASE_URL default `sqlite:///./malta.db`, SECRET_KEY, UPLOAD_DIR default `./uploads`, MAX_UPLOAD_MB=8),
  `app/db.py` (engine, SessionLocal, `get_db` dependency, `Base`), `app/models.py`, `app/security.py`,
  `app/storage.py`, `app/services/inventory.py`, `app/services/stats.py`, `app/routers/*.py`, `app/cli.py`,
  `templates/admin/*.html`, `static/admin.css`, `scripts/import_sheet.py`, `tests/`.
- Dependencies pinned in requirements.txt (sqlalchemy, itsdangerous, python-multipart, psycopg[binary], pytest). Never leave unpinned.

## Data model (SQLAlchemy 2.0 typed ORM; money = int Gs, never float)
- User(id, username unique, password_hash, role 'admin'|'vendedor', active bool, created_at)
- Product(id, marca, prenda, precio_lista int, published bool default True, created_at)
- ProductColor(id, product_id, color str, image_url str|None); unique(product_id,color)
- Variant(id, product_id, color, talle); unique(product_id,color,talle)
- StockEntry(id, variant_id, qty int (may be negative only when kind='ajuste'), unit_cost int|None, kind 'ingreso'|'ajuste', note, user_id, created_at)
- Sale(id, created_at, user_id (seller), customer str, payment_method str, note, status 'completada'|'anulada', voided_at, voided_by)
- SaleItem(id, sale_id, variant_id, qty>0, unit_price int (actual sale price), list_price int (snapshot), unit_cost int|None (weighted average cost snapshot at sale time))
- Receipt(id, sale_id, stored_name, original_name, content_type, size, created_at)
- AuditLog(id, user_id, action, detail, created_at)

## Rules
- stock(variant) = sum(StockEntry.qty) - sum(SaleItem.qty of non-voided sales). Never stored as a column.
- Create sale in one transaction: lock variant rows (`with_for_update`, no-op on SQLite), reject if qty > stock (error, nothing written), snapshot list_price and weighted-average cost (only entries with cost and qty>0; None if none).
- Void sale: admin only, sets status 'anulada' (stock returns automatically), audit logged; voided sales excluded from all stats.
- Profit per item = (unit_price - unit_cost) * qty when unit_cost known; otherwise counted as "sin costo" and excluded from profit totals.
- Dashboard (admin only): revenue, units, avg ticket, list-price value of sold units, discount total and avg %, number of promo sales, profit and margin (costed items), estimated profit at list price (list - cost) vs real profit, difference attributable to promotions, stock units and stock value at list price, low stock (<=1), top models, by seller, daily bars. Period filter: 7d, 30d, month, all.
- Roles: vendedor can view stock, create sales (incl. receipts), see own sales. admin additionally: models CRUD, add stock with cost, adjustments, void, users, dashboard, costs.
- Security: scrypt (hashlib) passwords, Starlette SessionMiddleware (httponly, samesite=lax, secure when HTTPS), per-session CSRF token required on every POST, login rate limit (in-memory, 5 fails/10 min per username+ip), receipts served only to authenticated users via `/admin/comprobantes/{id}`, uploads validated by size and magic bytes (png/jpg/webp/pdf), stored under random names, never served from /static.
- Public catalog `/` keeps the current template contract (productos with Marca, Prenda, Colores, Imagen, ImagenesPorColor{color:{imagen,talles}}, Precio) built from DB; talles = sizes with stock > 0; unpublished products hidden. `/inventario` JSON from DB.
