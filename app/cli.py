"""Usage: python -m app.cli create-user USERNAME --role admin|vendedor | reset-password USERNAME"""
import argparse
import getpass
import sys

from app.services import users as svc


def _ask_password(getpass_fn) -> str | None:
    first = getpass_fn("Contraseña: ")
    second = getpass_fn("Repetir contraseña: ")
    if first != second:
        print("Error: las contraseñas no coinciden", file=sys.stderr)
        return None
    return first


def main(argv=None, getpass_fn=getpass.getpass, session_factory=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-user", help="crear un usuario")
    create.add_argument("username")
    create.add_argument("--role", choices=svc.ROLES, required=True)
    reset = sub.add_parser("reset-password", help="cambiar la contraseña de un usuario")
    reset.add_argument("username")
    args = parser.parse_args(argv)

    if session_factory is None:
        from app import models  # noqa: F401
        from app import migrate
        from app.db import SessionLocal, engine

        migrate.upgrade(engine)
        session_factory = SessionLocal

    password = _ask_password(getpass_fn)
    if password is None:
        return 1
    with session_factory() as db:
        try:
            if args.command == "create-user":
                user = svc.create_user(db, None, args.username, args.role, password, audit_action="cli.user_create")
                print(f"Usuario {user.username} ({user.role}) creado")
            else:
                from app.security import lookup_user

                target = lookup_user(db, args.username)
                if target is None:
                    print(f"Error: No existe el usuario {args.username}", file=sys.stderr)
                    return 1
                svc.reset_password(db, None, target, password, audit_action="cli.password_reset")
                print(f"Contraseña de {target.username} actualizada")
        except svc.UserRuleError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
