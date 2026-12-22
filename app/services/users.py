import logging
import re
from collections.abc import Mapping

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import AuditLog, User
from app.security import hash_password, revoke_sessions, validate_password

logger = logging.getLogger("malta.users")

ROLES = ("admin", "vendedor")
USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")
USERNAME_ERROR = (
    "El usuario debe tener entre 3 y 32 caracteres: letras minúsculas, números, punto, guion y guion bajo"
)


class UserRuleError(Exception):
    """A business rule rejected the operation. `status` is the HTTP status to use."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def normalize_username(raw: str) -> str:
    return (raw or "").strip().lower()


def audit(db: Session, actor: User | None, action: str, detail: str) -> None:
    db.add(AuditLog(user_id=actor.id if actor else None, action=action, detail=detail))


def create_user(db: Session, actor: User | None, username: str, role: str, password: str,
                audit_action: str = "user.create") -> User:
    username = normalize_username(username)
    if not USERNAME_RE.fullmatch(username):
        raise UserRuleError(USERNAME_ERROR)
    if role not in ROLES:
        raise UserRuleError("Rol inválido")
    try:
        validate_password(password)
    except ValueError as exc:
        raise UserRuleError(str(exc)) from exc
    if db.query(User).filter(func.lower(User.username) == username).first():
        raise UserRuleError("Ya existe un usuario con ese nombre", 409)
    user = User(username=username, password_hash=hash_password(password), role=role, active=True)
    db.add(user)
    audit(db, actor, audit_action, f"username={username} role={role}")
    db.commit()
    return user


def toggle_active(db: Session, actor: User, target: User) -> User:
    if target.active:
        other_admins = (
            db.query(User).filter(User.role == "admin", User.active.is_(True), User.id != target.id).count()
        )
        if target.role == "admin" and other_admins == 0:
            raise UserRuleError("No se puede desactivar al último admin activo", 409)
        if target.id == actor.id:
            raise UserRuleError("No podés desactivarte a vos mismo", 409)
    target.active = not target.active
    revoke_sessions(target)
    audit(db, actor, "user.deactivate" if not target.active else "user.activate", f"username={target.username}")
    db.commit()
    return target


def reset_password(db: Session, actor: User | None, target: User, password: str,
                   audit_action: str = "user.password_reset") -> User:
    try:
        validate_password(password)
    except ValueError as exc:
        raise UserRuleError(str(exc)) from exc
    target.password_hash = hash_password(password)
    revoke_sessions(target)
    audit(db, actor, audit_action, f"username={target.username}")
    db.commit()
    return target


def bootstrap_admin(db: Session, env: Mapping[str, str]) -> bool:
    """Create the first admin from ADMIN_USERNAME/ADMIN_PASSWORD, only when no admin exists yet.

    Non-admin users (e.g. the inactive `sheet-import` system user) do not block it.
    An existing user with the same name is never overwritten.
    """
    username, password = env.get("ADMIN_USERNAME"), env.get("ADMIN_PASSWORD")
    if not username or not password:
        return False
    if db.query(User).filter(User.role == "admin").count() > 0:
        return False
    if db.query(User).filter(User.username == normalize_username(username)).count() > 0:
        return False
    try:
        create_user(db, None, username, "admin", password, audit_action="user.bootstrap")
    except UserRuleError as exc:
        raise RuntimeError(f"ADMIN_USERNAME/ADMIN_PASSWORD inválidos: {exc}") from exc
    logger.info("Admin inicial %s creado desde variables de entorno", normalize_username(username))
    return True
