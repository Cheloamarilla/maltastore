"""Passwords (scrypt), CSRF, session-based auth dependencies and login rate limiting."""
import base64
import binascii
import hashlib
import hmac
import math
import secrets as _random
import time
from collections import defaultdict, deque
from collections.abc import Callable
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User

# ---------------------------------------------------------------- passwords
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SALT_BYTES = 16
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 128
_MAX_N = 2**15  # hostile/corrupt stored params must not exhaust memory
_MAX_R = 16
_MAX_P = 4
_MAXMEM = 128 * 1024 * 1024


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen, maxmem=_MAXMEM)


def hash_password(password: str) -> str:
    salt = _random.token_bytes(SALT_BYTES)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, SCRYPT_DKLEN)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split("$")
        n, r, p = int(n), int(r), int(p)
        salt = base64.b64decode(salt_b64, validate=True)
        expected = base64.b64decode(hash_b64, validate=True)
        if scheme != "scrypt" or not expected or not salt:
            return False
        if not (2 <= n <= _MAX_N and n & (n - 1) == 0 and 1 <= r <= _MAX_R and 1 <= p <= _MAX_P):
            return False
        actual = _scrypt(password, salt, n, r, p, len(expected))
    except (ValueError, binascii.Error, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


def validate_password(password: str) -> None:
    """Raise ValueError with a user-facing (Spanish) message if the password is not acceptable."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"La contraseña no puede superar los {MAX_PASSWORD_LENGTH} caracteres")


_DUMMY_HASH: str | None = None


def dummy_hash() -> str:
    """A valid hash used to equalise timing when the username does not exist."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(_random.token_urlsafe(16))
    return _DUMMY_HASH


# ---------------------------------------------------------------- redirects
def safe_next(value: str | None) -> str:
    """Only same-site paths under /admin are accepted; everything else becomes /admin."""
    default = "/admin"
    if not value or not isinstance(value, str):
        return default
    if any(ord(c) < 32 or ord(c) == 127 for c in value) or "\\" in value or "://" in value or ".." in value:
        return default
    if value.startswith("//"):
        return default
    if value == "/admin" or value.startswith(("/admin/", "/admin?")):
        return value
    return default


# ---------------------------------------------------------------- CSRF
CSRF_SESSION_KEY = "csrf"
CSRF_ERROR = "Token CSRF inválido o ausente"


def csrf_token(request: Request) -> str:
    token = request.session.get(CSRF_SESSION_KEY)
    if not token:
        token = _random.token_urlsafe(32)
        request.session[CSRF_SESSION_KEY] = token
    return token


async def verify_csrf(request: Request) -> None:
    expected = request.session.get(CSRF_SESSION_KEY)
    supplied = request.headers.get("X-CSRF-Token")
    if not supplied:
        form = await request.form()
        value = form.get("csrf_token")
        supplied = value if isinstance(value, str) else None
    if (
        not expected
        or not supplied
        or not hmac.compare_digest(str(expected).encode("utf-8"), supplied.encode("utf-8"))
    ):
        raise HTTPException(status_code=403, detail=CSRF_ERROR)


# ---------------------------------------------------------------- auth deps
SESSION_UID = "uid"
SESSION_EPOCH = "ep"
ADMIN_ONLY_ERROR = "Acceso restringido a administradores"


def start_session(request: Request, user: User) -> None:
    """Anti-fixation: drop whatever the session held, then bind it to the user."""
    request.session.clear()
    request.session[SESSION_UID] = user.id
    request.session[SESSION_EPOCH] = user.session_epoch or 0


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """Loads the user from the DB on every request; inactive/deleted/revoked sessions are cleared."""
    uid = request.session.get(SESSION_UID)
    if uid is None:
        return None
    user = db.get(User, uid) if isinstance(uid, int) else None
    epoch = request.session.get(SESSION_EPOCH)
    if (
        user is None
        or not user.active
        or not isinstance(epoch, int)
        or isinstance(epoch, bool)
        or epoch != (user.session_epoch or 0)
    ):
        request.session.clear()
        return None
    return user


def revoke_sessions(user: User) -> None:
    """Invalidate every session issued to `user` (caller commits)."""
    user.session_epoch = (user.session_epoch or 0) + 1


def require_user(request: Request, user: User | None = Depends(current_user)) -> User:
    if user is None:
        target = request.url.path if request.method == "GET" else "/admin"
        raise HTTPException(
            status_code=303,
            detail="Iniciá sesión",
            headers={"Location": f"/admin/login?next={quote(safe_next(target), safe='/')}"},
        )
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail=ADMIN_ONLY_ERROR)
    return user


# ---------------------------------------------------------------- rate limit
class LoginRateLimiter:
    """In-memory: `max_attempts` failures per key within `window` seconds block the key."""

    def __init__(self, max_attempts: int = 5, window: float = 600.0, clock: Callable[[], float] = time.monotonic):
        self.max_attempts = max_attempts
        self.window = window
        self.clock = clock
        self._failures: dict[tuple, deque] = defaultdict(deque)
        self._ops = 0

    def _recent(self, key: tuple) -> deque:
        dq = self._failures.get(key)
        if dq is None:
            return deque()
        cutoff = self.clock() - self.window
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if not dq:
            del self._failures[key]
            return deque()
        return dq

    def is_blocked(self, key: tuple) -> bool:
        return len(self._recent(key)) >= self.max_attempts

    def retry_after(self, key: tuple) -> int:
        dq = self._recent(key)
        if len(dq) < self.max_attempts:
            return 0
        return max(1, math.ceil(dq[0] + self.window - self.clock()))

    def register_failure(self, key: tuple) -> None:
        self._ops += 1
        if self._ops % 256 == 0:
            self.prune()
        self._recent(key)
        self._failures[key].append(self.clock())

    def reset(self, key: tuple) -> None:
        self._failures.pop(key, None)

    def prune(self) -> None:
        for key in list(self._failures):
            self._recent(key)

    def size(self) -> int:
        return len(self._failures)


def lookup_user(db: Session, username: str) -> User | None:
    return db.query(User).filter(func.lower(User.username) == username.strip().lower()).first()


def client_ip(request) -> str:
    """Client address for rate limiting. Behind N trusted proxies, each appends the address it saw to
    X-Forwarded-For, so the Nth entry from the right is the real client; anything further left is
    client-controlled and ignored. With 0 trusted proxies the header is never read."""
    from app import config

    direct = request.client.host if request.client else "unknown"
    hops = config.TRUSTED_PROXY_HOPS
    if hops <= 0:
        return direct
    parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if not parts:
        return direct
    return parts[max(len(parts) - hops, 0)]
