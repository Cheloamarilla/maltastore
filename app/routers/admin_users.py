from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import SESSION_EPOCH, require_admin, verify_csrf
from app.services import users as svc
from app.web import flash, render

router = APIRouter(dependencies=[Depends(require_admin), Depends(verify_csrf)])
# The GET page does not need CSRF; keep it on a separate router with admin only.
page_router = APIRouter(dependencies=[Depends(require_admin)])

USERS_URL = "/admin/usuarios"


def _page(request: Request, db: Session, user: User, status_code: int = 200, **ctx):
    users = db.query(User).order_by(User.username).all()
    return render(request, "admin/users.html", status_code=status_code, user=user, active="users",
                  users=users, roles=svc.ROLES, **ctx)


def _target(db: Session, user_id: int) -> User:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return target


@page_router.get(USERS_URL)
def users_page(request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return _page(request, db, user)


@router.post(USERS_URL)
def create_user(
    request: Request,
    username: str = Form(""),
    role: str = Form(""),
    password: str = Form(""),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        created = svc.create_user(db, user, username, role, password)
    except svc.UserRuleError as exc:
        db.rollback()
        return _page(request, db, user, status_code=exc.status, error=str(exc), form_username=username, form_role=role)
    flash(request, f"Usuario {created.username} creado")
    return RedirectResponse(USERS_URL, status_code=303)


@router.post(USERS_URL + "/{user_id}/toggle")
def toggle_user(request: Request, user_id: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    target = _target(db, user_id)
    try:
        svc.toggle_active(db, user, target)
    except svc.UserRuleError as exc:
        db.rollback()
        return _page(request, db, user, status_code=exc.status, error=str(exc))
    flash(request, f"Usuario {target.username} {'activado' if target.active else 'desactivado'}")
    return RedirectResponse(USERS_URL, status_code=303)


@router.post(USERS_URL + "/{user_id}/password")
def reset_user_password(
    request: Request,
    user_id: int,
    password: str = Form(""),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    target = _target(db, user_id)
    try:
        svc.reset_password(db, user, target, password)
    except svc.UserRuleError as exc:
        db.rollback()
        return _page(request, db, user, status_code=exc.status, error=str(exc))
    if target.id == user.id:  # keep the admin's own session valid after changing their password
        request.session[SESSION_EPOCH] = target.session_epoch
    flash(request, f"Contraseña de {target.username} actualizada")
    return RedirectResponse(USERS_URL, status_code=303)
