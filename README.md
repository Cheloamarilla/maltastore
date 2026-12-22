# Malta Store

Catálogo público + panel de gestión (stock, ventas, comprobantes y ganancias) de Malta.
Una sola app **FastAPI** con base de datos SQL (SQLite por defecto, Postgres en producción).

- **Público** (`/`): catálogo con filtros por marca y talle, leído de la base. Pedido por WhatsApp.
- **Panel** (`/admin`): login con roles.
  - **Admin**: modelos, stock (con costo), ajustes, ventas, anulaciones, usuarios y **Panel** de números y ganancia.
  - **Vendedor**: ve el stock y registra ventas (con comprobantes). Nunca ve costos ni ganancias.

## Levantar en local

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
export ADMIN_USERNAME=admin ADMIN_PASSWORD='una-clave-larga-123'   # solo crea el primer admin
uvicorn main:app --reload --port 8000
```

Abrí http://127.0.0.1:8000/ (catálogo) y http://127.0.0.1:8000/admin (panel).
También podés crear usuarios por consola: `python -m app.cli create-user NOMBRE --role admin|vendedor`
y `python -m app.cli reset-password NOMBRE`.

## Migrar los datos del Google Sheet (una sola vez)

```bash
python -m scripts.import_sheet --dry-run   # muestra cuántos modelos/unidades/ventas importaría
python -m scripts.import_sheet             # importa (se niega si ya hay modelos cargados)
```

Cada fila del sheet es una unidad. Las filas con `Ventas = 1` se importan como ventas con el
precio de venta del sheet. **El sheet no tiene costos ni fechas**: esas ventas quedan con fecha de hoy
y "sin costo" (no cuentan para la ganancia). Desde ahí, cargá el costo al ingresar unidades nuevas.

## Cómo funciona el stock y la ganancia

- Stock = unidades ingresadas − unidades vendidas (las ventas anuladas devuelven el stock).
- Al **agregar unidades** a un modelo existente podés indicar el costo por unidad (opcional).
- Al **vender**, cada prenda lleva su propio precio de venta (promos, precios diferenciales). Se guarda
  el precio de lista del momento y el costo promedio ponderado de esa variante.
- Las **fotos de los modelos** se suben desde el panel (Modelos, por cada color; PNG, JPG o WEBP, hasta 5 MB).
  Se guardan en `UPLOAD_DIR/products` y se muestran públicamente en el catálogo (`/media/products/...`).
  Rige la misma advertencia que con los comprobantes: `UPLOAD_DIR` debe ser un disco persistente.
- El **Panel** compara la ganancia a precio de lista contra la real y muestra el impacto de las promociones.

## Variables de entorno

| Variable | Default | Uso |
| --- | --- | --- |
| `APP_ENV` | `dev` | Con cualquier otro valor (ej. `prod`) `SECRET_KEY` es obligatoria y las cookies son `Secure`. |
| `SECRET_KEY` | aleatoria en dev | Firma de sesiones. Larga y secreta en producción. |
| `DATABASE_URL` | `sqlite:///./malta.db` | Ej. `postgresql+psycopg://user:pass@host:5432/malta`. |
| `UPLOAD_DIR` | `./uploads` | Los comprobantes se guardan en `UPLOAD_DIR/receipts` (privado, no se sirve como estático). |
| `MAX_UPLOAD_MB` | `8` | Tamaño máximo por comprobante (png, jpg, webp o pdf). |
| `COOKIE_SECURE` | `true` fuera de dev | Forzar cookie `Secure` on/off. |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | vacío | Crea el primer admin al arrancar si todavía no existe ninguno. |

## Tests

```bash
python -m pytest -q
```

## Deploy: lo que hay que saber

- **AWS Amplify Hosting no corre una app FastAPI** (está pensado para frontends estáticos o SSR de Node y
  backends serverless propios). Opciones que sí sirven: Render, Railway, Fly.io o un VPS para la app, y
  Postgres (por ejemplo el de Supabase, que tiene plan gratuito) vía `DATABASE_URL`.
- **Los comprobantes se guardan en disco** (`UPLOAD_DIR`). En hosting con disco efímero se pierden en cada
  deploy: usá un volumen persistente o implementá otro `ReceiptStorage` (S3 o Supabase Storage) en `app/storage.py`.
- Detrás de un proxy: arrancá uvicorn con `--proxy-headers --forwarded-allow-ips=<ip del proxy>` y limitá el
  tamaño del body en el proxy (por ejemplo nginx `client_max_body_size 30m`).
- No hay herramienta de migraciones: las tablas se crean al arrancar, pero **agregar columnas a una base
  existente requiere `ALTER TABLE` manual** (o sumar Alembic antes de cambiar el modelo).
- El límite de intentos de login es en memoria (por proceso): con varios workers se multiplica.
- Respaldá la base y `UPLOAD_DIR` con regularidad.
