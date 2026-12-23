import logging
import os
import secrets as _random
from collections.abc import Mapping

logger = logging.getLogger("malta.config")

def normalize_database_url(url: str) -> str:
    """Render/Neon hand out postgres:// or postgresql://; SQLAlchemy would then look for psycopg2,
    but this project ships psycopg 3, so pin the driver."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = normalize_database_url(os.environ.get("DATABASE_URL", "sqlite:///./malta.db"))
APP_ENV = os.environ.get("APP_ENV", "dev")
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "./uploads")
def parse_proxy_hops(env: Mapping[str, str] | None = None) -> int:
    """How many reverse proxies in front of the app append to X-Forwarded-For (0 = none, header ignored)."""
    env = os.environ if env is None else env
    raw = env.get("TRUSTED_PROXY_HOPS", "0").strip()
    if not raw.isdigit():
        raise RuntimeError(f"TRUSTED_PROXY_HOPS debe ser un entero >= 0, no {raw!r}")
    return int(raw)


TRUSTED_PROXY_HOPS = parse_proxy_hops()
STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND", "local")  # local | s3
S3_BUCKET = os.environ.get("S3_BUCKET", "")
S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL", "")
S3_REGION = os.environ.get("S3_REGION", "us-east-1")
S3_ACCESS_KEY_ID = os.environ.get("S3_ACCESS_KEY_ID", "")
S3_SECRET_ACCESS_KEY = os.environ.get("S3_SECRET_ACCESS_KEY", "")
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "8"))

SESSION_MAX_AGE = 12 * 60 * 60  # 12h


def resolve_secret_key(env: Mapping[str, str] | None = None) -> str:
    """SECRET_KEY from env. Outside dev it is mandatory; in dev a random per-process key is used."""
    env = os.environ if env is None else env
    key = env.get("SECRET_KEY", "")
    if key:
        return key
    if env.get("APP_ENV", "dev") != "dev":
        raise RuntimeError("SECRET_KEY es obligatorio cuando APP_ENV != 'dev'")
    logger.warning("SECRET_KEY no definido: usando una clave aleatoria para este proceso (las sesiones no sobreviven reinicios)")
    return _random.token_urlsafe(48)


def cookie_secure(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    default = "false" if env.get("APP_ENV", "dev") == "dev" else "true"
    return env.get("COOKIE_SECURE", default).strip().lower() in {"1", "true", "yes", "on"}


def validate_storage(env: Mapping[str, str] | None = None) -> None:
    """Fail at startup (not on the first upload) when the storage settings are unusable."""
    env = os.environ if env is None else env
    backend = env.get("STORAGE_BACKEND", "local")
    if backend == "local":
        return
    if backend != "s3":
        raise RuntimeError(f"STORAGE_BACKEND desconocido: {backend!r} (usar 'local' o 's3')")
    missing = [k for k in ("S3_BUCKET", "S3_ENDPOINT_URL", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY") if not env.get(k)]
    if missing:
        raise RuntimeError("Con STORAGE_BACKEND=s3 faltan: " + ", ".join(missing))
