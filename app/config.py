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
