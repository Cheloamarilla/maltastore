from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import (
    LoginRateLimiter,
    current_user,
    dummy_hash,
    lookup_user,
    require_user,
    revoke_sessions,
    safe_next,
    start_session,
    verify_csrf,
    verify_password,
)
from app.web import flash, render

router = APIRouter()

LOGIN_FAILED = "Usuario o contraseña incorrectos"
LOGIN_BLOCKED = "Demasiados intentos fallidos. Probá de nuevo en unos minutos."


def _limiter(request: Request) -> LoginRateLimiter:
    return request.app.state.login_limiter


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/admin/login")
def login_form(request: Request, next: str = "/admin", user: User | None = Depends(current_user)):
    if user is not None:
        return RedirectResponse(safe_next(next), status_code=303)
    return render(request, "admin/login.html", next=safe_next(next), username="")


@router.post("/admin/login", dependencies=[Depends(verify_csrf)])
def login(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    next: str = Form("/admin"),
    db: Session = Depends(get_db),
):
    next_url = safe_next(next)
    ip = _client_ip(request)
    key = (username.strip().lower(), ip)
    ip_key = ("ip", ip)
    limiter = _limiter(request)
    ip_limiter = request.app.state.ip_limiter
    for lim, k in ((limiter, key), (ip_limiter, ip_key)):
        if lim.is_blocked(k):
            return render(
                request, "admin/login.html", status_code=429, next=next_url, username=username,
                error=LOGIN_BLOCKED, headers={"Retry-After": str(lim.retry_after(k))},
            )

    user = lookup_user(db, username)
    # Always run exactly one scrypt verification so unknown users cost the same.
    password_ok = verify_password(password, user.password_hash if user else dummy_hash())
    if user is None or not password_ok or not user.active:
        limiter.register_failure(key)
        ip_limiter.register_failure(ip_key)
        return render(request, "admin/login.html", status_code=401, next=next_url, username=username, error=LOGIN_FAILED)

    limiter.reset(key)
    start_session(request, user)
    return RedirectResponse(next_url, status_code=303)


@router.post("/admin/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    if user is not None:
        revoke_sessions(user)
        db.commit()
    request.session.clear()
    flash(request, "Cerraste sesión")
    return RedirectResponse("/admin/login", status_code=303)


@router.get("/admin")
def home(request: Request, user: User = Depends(require_user)):
    return render(request, "admin/home.html", user=user, active="home")
