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

## Deploy en Render (gratis, sin tarjeta)

> Todo lo marcado **(verificar en el sitio oficial)** no está confirmado: los planes gratuitos cambian.
> Nada de esto se probó todavía en una cuenta real de Render hasta completar el checklist del final.

### Arquitectura

- **Render** (web service, plan free): corre la app con uvicorn.
- **Neon** (Postgres free): la base de datos, persistente. No uses el Postgres gratis de Render (vence a los ~30 días, verificar en el sitio oficial).
- **Almacenamiento S3-compatible** (por ejemplo Supabase Storage) con un bucket **PRIVADO**: fotos y comprobantes.
  El disco de Render es efímero y se borra en cada deploy. Las fotos del catálogo pasan por la app (`/media/products/...`, con cache de 1 año en el navegador), así que **sí cuentan para el ancho de banda de Render**; si el catálogo tiene mucho tráfico, medilo. Los comprobantes siguen privados y pasan por la ruta autenticada de la app.
- Sin tarjeta en ningún lado: si te pasás de un límite, el servicio se **suspende** en vez de cobrarte.

### Paso a paso

1. Creá la base en Neon y copiá la `DATABASE_URL` (`postgresql://...`; la app la adapta sola al driver psycopg 3).
2. Creá el bucket **privado** en el almacenamiento (ej. Supabase Storage) y generá las credenciales S3 (endpoint, región, access key y secret). Verificar en el sitio oficial que el plan gratis no pida tarjeta.
3. Subí el repo a GitHub. En Render: **New > Blueprint**, elegí el repo (usa `render.yaml`, plan `free`). Verificar en el sitio oficial que el Blueprint no pida tarjeta.
4. Render te pide en el formulario los valores que `render.yaml` deja con `sync: false` (base, claves S3, admin). `SECRET_KEY` la genera Render sola.
5. Esperá el deploy y abrí la URL `onrender.com`.

El comando de arranque está en `render.yaml` (`uvicorn main:app --host 0.0.0.0 --port $PORT --no-proxy-headers`).
**Render no lee el `Procfile`**. El plan free no tiene pre-deploy command, por eso las **migraciones (Alembic) corren al arrancar la app**.

### Variables de entorno

`render.yaml` ya fija `APP_ENV=production`, `STORAGE_BACKEND=s3` y `TRUSTED_PROXY_HOPS=1`. El resto se carga en el dashboard:

| Variable | Valor |
| --- | --- |
| `STORAGE_BACKEND` | `s3` en Render. El default es `local` (disco), que es lo que usás en tu máquina. |
| `S3_ENDPOINT_URL` | Endpoint S3 del proveedor. |
| `S3_BUCKET` | Nombre del bucket (privado). |
| `S3_REGION` | Región del bucket. |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | Credenciales S3. Solo en el dashboard. |
| `TRUSTED_PROXY_HOPS` | Cuántas entradas de `X-Forwarded-For` agrega el proxy de confianza (`1` por defecto, el valor más seguro). Cuántas agrega Render realmente: **sin confirmar**, se verifica en el checklist. |
| `SECRET_KEY` | Clave de firma de sesiones. Larga y aleatoria; se escribe **a mano en el dashboard, nunca en el repo**. |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | Crean el primer admin al arrancar. **Borrá `ADMIN_PASSWORD` del dashboard después del primer arranque.** |
| `DATABASE_URL` | La de Neon. |

Para correr la suite de tests sobre Postgres: `TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/malta python -m pytest -q`.

### Que no se duerma (ping)

Sin tráfico durante 15 min el servicio se duerme y el primer pedido tarda ~1 min en despertarlo.

1. En UptimeRobot o cron-job.org creá un monitor HTTP a `https://TU-APP.onrender.com/health`, cada 5 a 10 minutos.
   **Confirmá el intervalo mínimo que permite su plan gratis al crearlo** (verificar en el sitio oficial).
2. Opcional: programá el ping solo de 08:00 a 22:00 (hora de Paraguay), ~430 h/mes, para dejar margen.
3. Presupuesto: 750 horas de instancia por mes por workspace (verificar en el sitio oficial); un servicio siempre prendido usa ~744 h.
   **Nunca crees un segundo web service gratis** en el mismo workspace.

### Límites del plan gratis

- Se duerme a los 15 min sin tráfico; arranque en frío de ~1 min (sin medir con esta app).
- Disco efímero: lo que se escriba en disco se pierde al redeployar o reiniciar.
- ~5 GB/mes de salida: si te pasás y no hay tarjeta, **suspende el servicio** (verificar en el sitio oficial).
- No es para producción, y las condiciones pueden cambiar sin aviso. Revisá los límites de Render, Neon y del almacenamiento antes de depender de ellos.

### Backups

- **Base**: `DATABASE_URL='postgresql://...' ./scripts/backup.sh [carpeta]` genera `malta-AAAAMMDD-HHMMSS.dump` (`pg_dump --format=custom`)
  en `./backups` (o la carpeta que pases). Necesita `pg_dump` instalado. Guardá los archivos fuera de tu máquina y de Render. El historial de Neon free es limitado (verificar en el sitio oficial).
- **Archivos**: copiá el bucket periódicamente (por ejemplo con `rclone` o `aws s3 sync` contra el endpoint S3).

### Simulacro de restauración

Hacelo al menos una vez sobre una base **vacía o de prueba**, nunca sobre la de producción:

1. `DATABASE_URL='postgresql://...base-de-prueba' ./scripts/backup.sh --restore backups/ARCHIVO.dump`
2. El script imprime el comando exacto `pg_restore --clean --if-exists --no-owner -d "$DATABASE_URL" ARCHIVO` y pide escribir `yes`. Sobrescribe lo que haya en esa base.
3. Levantá la app apuntando a esa base y comprobá que están los modelos, el stock y las ventas.
4. Restaurá también los archivos del bucket y comprobá que se ven fotos y comprobantes.

### Checklist después del deploy

- [ ] Login con el admin creado; luego borrar `ADMIN_PASSWORD` del dashboard.
- [ ] Crear un modelo con foto (la foto se ve en el catálogo).
- [ ] Cargar stock y registrar una venta con comprobante.
- [ ] Redeployar y confirmar que los datos **y** los archivos siguen.
- [ ] Medir el arranque en frío real y confirmar que el ping mantiene el servicio despierto.
- [ ] Confirmar que no hay tarjeta cargada en Render, Neon ni el almacenamiento.
- [ ] Verificar `TRUSTED_PROXY_HOPS`: intentos de login fallidos desde dos redes distintas (por ejemplo wifi y datos del celular) **no** deben compartir el mismo límite de intentos.

## Deploy: lo que hay que saber

- **AWS Amplify Hosting no corre una app FastAPI** (está pensado para frontends estáticos o SSR de Node y
  backends serverless propios). Opciones que sí sirven: Render, Railway, Fly.io o un VPS para la app, y
  Postgres (por ejemplo el de Supabase, que tiene plan gratuito) vía `DATABASE_URL`.
- **Por defecto los archivos se guardan en disco** (`STORAGE_BACKEND=local`, en `UPLOAD_DIR`). En hosting con
  disco efímero se pierden en cada deploy: usá un volumen persistente o `STORAGE_BACKEND=s3` (ver sección de Render).
- Detrás de un proxy: arrancá uvicorn con `--proxy-headers --forwarded-allow-ips=<ip del proxy>` y limitá el
  tamaño del body en el proxy (por ejemplo nginx `client_max_body_size 30m`).
- Las migraciones son con **Alembic** y se aplican solas al arrancar la app. Un cambio de modelo necesita su migración.
- El límite de intentos de login es en memoria (por proceso): con varios workers se multiplica.
- Respaldá la base y los archivos con regularidad (`scripts/backup.sh`, ver abajo).
