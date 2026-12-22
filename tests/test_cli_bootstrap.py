import logging

import pytest
from fastapi.testclient import TestClient

from app import cli, create_app, models
from app.security import verify_password
from app.services import users as svc
from tests.conftest import snapshot


def passwords(*values):
    it = iter(values)
    return lambda prompt="": next(it)


def test_cli_create_user(session_factory, db, capsys):
    code = cli.main(["create-user", "Maria", "--role", "admin"], getpass_fn=passwords("long-password-1", "long-password-1"),
                    session_factory=session_factory)
    assert code == 0
    db.expire_all()
    u = db.query(models.User).filter_by(username="maria").one()
    assert u.role == "admin" and u.active and verify_password("long-password-1", u.password_hash)
    out = capsys.readouterr()
    assert "maria" in out.out and "long-password-1" not in out.out + out.err


def test_cli_create_user_mismatch_short_dup_and_bad_role(session_factory, db, make_user, capsys):
    make_user("maria", "admin")
    before = snapshot(db)
    assert cli.main(["create-user", "nuevo", "--role", "admin"], getpass_fn=passwords("long-password-1", "long-password-2"),
                    session_factory=session_factory) == 1
    assert "no coinciden" in capsys.readouterr().err
    assert cli.main(["create-user", "nuevo", "--role", "admin"], getpass_fn=passwords("short", "short"),
                    session_factory=session_factory) == 1
    assert "al menos 10 caracteres" in capsys.readouterr().err
    assert cli.main(["create-user", "MARIA", "--role", "admin"], getpass_fn=passwords("long-password-1", "long-password-1"),
                    session_factory=session_factory) == 1
    assert "Ya existe" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["create-user", "nuevo", "--role", "root"], getpass_fn=passwords("a", "a"), session_factory=session_factory)
    assert snapshot(db) == before


def test_cli_reset_password(session_factory, db, make_user, capsys):
    make_user("maria", "admin")
    assert cli.main(["reset-password", "maria"], getpass_fn=passwords("another-pass-22", "another-pass-22"),
                    session_factory=session_factory) == 0
    db.expire_all()
    assert verify_password("another-pass-22", db.query(models.User).filter_by(username="maria").one().password_hash)
    before = snapshot(db)
    assert cli.main(["reset-password", "ghost"], getpass_fn=passwords("another-pass-22", "another-pass-22"),
                    session_factory=session_factory) == 1
    assert "No existe" in capsys.readouterr().err
    assert snapshot(db) == before


def test_bootstrap_creates_admin_when_no_users(db):
    assert svc.bootstrap_admin(db, {"ADMIN_USERNAME": "Root", "ADMIN_PASSWORD": "bootstrap-pass-1"}) is True
    u = db.query(models.User).one()
    assert u.username == "root" and u.role == "admin" and u.active
    assert verify_password("bootstrap-pass-1", u.password_hash)


def test_bootstrap_never_overwrites_or_adds_when_users_exist(db, make_user):
    make_user("ana", "vendedor")
    before = snapshot(db)
    assert svc.bootstrap_admin(db, {"ADMIN_USERNAME": "ana", "ADMIN_PASSWORD": "bootstrap-pass-1"}) is False
    assert snapshot(db) == before


def test_bootstrap_noop_without_env(db):
    assert svc.bootstrap_admin(db, {}) is False
    assert svc.bootstrap_admin(db, {"ADMIN_USERNAME": "root"}) is False
    assert db.query(models.User).count() == 0


def test_bootstrap_rejects_weak_password_loudly(db):
    with pytest.raises(RuntimeError, match="al menos 10 caracteres"):
        svc.bootstrap_admin(db, {"ADMIN_USERNAME": "root", "ADMIN_PASSWORD": "short"})
    assert db.query(models.User).count() == 0


def test_bootstrap_runs_at_startup(monkeypatch, session_factory, db):
    monkeypatch.setenv("ADMIN_USERNAME", "root")
    monkeypatch.setenv("ADMIN_PASSWORD", "bootstrap-pass-1")
    with TestClient(create_app(session_factory=session_factory)):
        pass
    db.expire_all()
    assert db.query(models.User).filter_by(username="root", role="admin").count() == 1


def test_bootstrap_creates_admin_when_only_non_admin_users_exist(db, make_user):
    # e.g. after the sheet import created its inactive system user
    make_user("sheet-import", "vendedor")
    assert svc.bootstrap_admin(db, {"ADMIN_USERNAME": "boss", "ADMIN_PASSWORD": "bootstrap-pass-1"}) is True
    assert db.query(models.User).filter_by(username="boss", role="admin").count() == 1


def test_bootstrap_noop_when_an_admin_already_exists(db, make_user):
    make_user("root", "admin")
    before = snapshot(db)
    assert svc.bootstrap_admin(db, {"ADMIN_USERNAME": "boss", "ADMIN_PASSWORD": "bootstrap-pass-1"}) is False
    assert snapshot(db) == before
