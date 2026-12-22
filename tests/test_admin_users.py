import pytest

from app import models
from app.security import verify_password
from tests.conftest import PASSWORD, page_token, snapshot

CSRF_MSG = "Token CSRF inválido o ausente"
USER_MSG = "El usuario debe tener entre 3 y 32 caracteres"
PW_MSG = "La contraseña debe tener al menos 10 caracteres"


@pytest.fixture()
def admin(client, make_user, login):
    u = make_user("boss", "admin")
    login("boss")
    return u


def create(client, username="newuser", role="vendedor", password=PASSWORD, token=None):
    data = {"username": username, "role": role, "password": password,
            "csrf_token": token if token is not None else page_token(client, "/admin/usuarios")}
    return client.post("/admin/usuarios", data=data)


def audits(db):
    db.expire_all()
    return db.query(models.AuditLog).order_by(models.AuditLog.id).all()


def test_list_page_for_admin(client, admin, make_user):
    make_user("sell", "vendedor")
    r = client.get("/admin/usuarios")
    assert r.status_code == 200 and "sell" in r.text and "boss" in r.text
    assert 'name="csrf_token"' in r.text


def test_create_user_ok(client, admin, db):
    r = create(client)
    assert r.status_code == 303 and r.headers["location"] == "/admin/usuarios"
    db.expire_all()
    u = db.query(models.User).filter_by(username="newuser").one()
    assert u.role == "vendedor" and u.active is True
    assert u.password_hash != PASSWORD and verify_password(PASSWORD, u.password_hash)
    log = audits(db)
    assert len(log) == 1 and log[0].action == "user.create" and log[0].user_id == admin.id
    assert "newuser" in log[0].detail and PASSWORD not in log[0].detail and u.password_hash not in log[0].detail
    assert "Usuario newuser creado" in client.get("/admin/usuarios").text  # flash shown once
    assert "Usuario newuser creado" not in client.get("/admin/usuarios").text


def test_create_normalizes_uppercase_username(client, admin, db):
    assert create(client, "NewUser").status_code == 303
    db.expire_all()
    assert db.query(models.User).filter_by(username="newuser").one()


@pytest.mark.parametrize("name", ["ab", "a" * 33, "has space", "ñandú", "a@b", "x/y", "<b>", ""])
def test_create_rejects_bad_username(client, admin, db, name):
    before = snapshot(db)
    r = create(client, name)
    assert r.status_code == 400 and USER_MSG in r.text
    assert snapshot(db) == before


@pytest.mark.parametrize("name", ["abc", "a" * 32, "a.b-c_d9"])
def test_create_accepts_boundary_usernames(client, admin, name):
    assert create(client, name).status_code == 303


def test_create_duplicate_case_insensitive(client, admin, make_user, db):
    make_user("maria", "vendedor")
    before = snapshot(db)
    r = create(client, "MARIA")
    assert r.status_code == 409 and "Ya existe un usuario con ese nombre" in r.text
    assert snapshot(db) == before


def test_create_rejects_bad_role_and_short_password(client, admin, db):
    before = snapshot(db)
    r = create(client, role="root")
    assert r.status_code == 400 and "Rol inválido" in r.text
    r = create(client, password="123456789")
    assert r.status_code == 400 and PW_MSG in r.text
    assert snapshot(db) == before


def test_create_requires_csrf(client, admin, db):
    before = snapshot(db)
    r = create(client, token="")
    assert r.status_code == 403 and CSRF_MSG in r.text
    r = client.post("/admin/usuarios", data={"username": "newuser", "role": "vendedor", "password": PASSWORD})
    assert r.status_code == 403
    assert snapshot(db) == before


def test_unauthenticated_post_redirects_and_changes_nothing(client, make_user, db):
    make_user("boss", "admin")
    before = snapshot(db)
    for path in ["/admin/usuarios", "/admin/usuarios/1/toggle", "/admin/usuarios/1/password"]:
        r = client.post(path, data={"username": "x", "password": PASSWORD, "role": "admin"})
        assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")
    assert snapshot(db) == before


def test_vendedor_forbidden_everywhere_in_users(client, make_user, login, db):
    make_user("sell", "vendedor")
    target = make_user("other", "vendedor")
    login("sell")
    token = page_token(client)
    before = snapshot(db)
    assert client.get("/admin/usuarios").status_code == 403
    for path, data in [
        ("/admin/usuarios", {"username": "evil", "role": "admin", "password": PASSWORD}),
        (f"/admin/usuarios/{target.id}/toggle", {}),
        (f"/admin/usuarios/{target.id}/password", {"password": "hacked-pass-123"}),
    ]:
        r = client.post(path, data={**data, "csrf_token": token})
        assert r.status_code == 403 and "administradores" in r.text
    assert snapshot(db) == before


def test_toggle_deactivate_and_reactivate(client, admin, make_user, db):
    t = make_user("sell", "vendedor")
    token = page_token(client, "/admin/usuarios")
    r = client.post(f"/admin/usuarios/{t.id}/toggle", data={"csrf_token": token})
    assert r.status_code == 303 and r.headers["location"] == "/admin/usuarios"
    db.expire_all()
    assert db.get(models.User, t.id).active is False
    r = client.post(f"/admin/usuarios/{t.id}/toggle", data={"csrf_token": token})
    assert r.status_code == 303
    db.expire_all()
    assert db.get(models.User, t.id).active is True
    log = audits(db)
    assert [a.action for a in log] == ["user.deactivate", "user.activate"]
    assert all("sell" in a.detail and a.user_id == admin.id for a in log)


def test_toggle_deactivated_user_cannot_login(client, app, admin, make_user):
    from fastapi.testclient import TestClient
    from tests.conftest import do_login

    t = make_user("sell", "vendedor")
    client.post(f"/admin/usuarios/{t.id}/toggle", data={"csrf_token": page_token(client, "/admin/usuarios")})
    other = TestClient(app, follow_redirects=False)
    assert do_login(other, "sell").status_code == 401


def test_cannot_deactivate_self_when_other_admin_exists(client, admin, make_user, db):
    make_user("boss2", "admin")
    before = snapshot(db)
    r = client.post(f"/admin/usuarios/{admin.id}/toggle", data={"csrf_token": page_token(client, "/admin/usuarios")})
    assert r.status_code == 409 and "No podés desactivarte a vos mismo" in r.text
    assert snapshot(db) == before


def test_last_active_admin_cannot_be_deactivated(client, admin, db):
    before = snapshot(db)
    r = client.post(f"/admin/usuarios/{admin.id}/toggle", data={"csrf_token": page_token(client, "/admin/usuarios")})
    assert r.status_code == 409 and "último admin activo" in r.text
    assert snapshot(db) == before


def test_can_deactivate_other_admin_but_last_one_is_protected(client, admin, make_user, db):
    other = make_user("boss2", "admin")
    token = page_token(client, "/admin/usuarios")
    assert client.post(f"/admin/usuarios/{other.id}/toggle", data={"csrf_token": token}).status_code == 303
    r = client.post(f"/admin/usuarios/{admin.id}/toggle", data={"csrf_token": token})
    assert r.status_code == 409
    db.expire_all()
    assert db.get(models.User, admin.id).active is True


def test_service_refuses_last_admin_even_for_other_actor(db, make_user):
    from app.services import users as svc

    a = make_user("boss", "admin")
    v = make_user("sell", "vendedor")
    with pytest.raises(svc.UserRuleError, match="último admin activo"):
        svc.toggle_active(db, actor=v, target=a)


def test_toggle_unknown_user_404_and_requires_csrf(client, admin, make_user, db):
    t = make_user("sell", "vendedor")
    assert client.post("/admin/usuarios/9999/toggle", data={"csrf_token": page_token(client, "/admin/usuarios")}).status_code == 404
    before = snapshot(db)
    r = client.post(f"/admin/usuarios/{t.id}/toggle")
    assert r.status_code == 403 and CSRF_MSG in r.text
    assert snapshot(db) == before


def test_reset_password(client, app, admin, make_user, db):
    from fastapi.testclient import TestClient
    from tests.conftest import do_login

    t = make_user("sell", "vendedor")
    r = client.post(f"/admin/usuarios/{t.id}/password",
                    data={"password": "brand-new-pass-1", "csrf_token": page_token(client, "/admin/usuarios")})
    assert r.status_code == 303 and r.headers["location"] == "/admin/usuarios"
    db.expire_all()
    assert verify_password("brand-new-pass-1", db.get(models.User, t.id).password_hash)
    log = audits(db)
    assert [a.action for a in log] == ["user.password_reset"]
    assert "sell" in log[0].detail and "brand-new-pass-1" not in log[0].detail
    c = TestClient(app, follow_redirects=False)
    assert do_login(c, "sell", PASSWORD).status_code == 401
    c = TestClient(app, follow_redirects=False)
    assert do_login(c, "sell", "brand-new-pass-1").status_code == 303


def test_reset_own_password_keeps_own_session(client, admin):
    r = client.post(f"/admin/usuarios/{admin.id}/password",
                    data={"password": "brand-new-pass-1", "csrf_token": page_token(client, "/admin/usuarios")})
    assert r.status_code == 303
    assert client.get("/admin/usuarios").status_code == 200


def test_reset_password_rejects_short_and_unknown(client, admin, make_user, db):
    t = make_user("sell", "vendedor")
    token = page_token(client, "/admin/usuarios")
    before = snapshot(db)
    r = client.post(f"/admin/usuarios/{t.id}/password", data={"password": "short", "csrf_token": token})
    assert r.status_code == 400 and PW_MSG in r.text
    assert client.post("/admin/usuarios/9999/password", data={"password": PASSWORD, "csrf_token": token}).status_code == 404
    r = client.post(f"/admin/usuarios/{t.id}/password", data={"password": PASSWORD})
    assert r.status_code == 403
    assert snapshot(db) == before


def test_reset_password_of_other_user_kills_that_session(app, client, admin, make_user):
    from fastapi.testclient import TestClient
    from tests.conftest import do_login

    t = make_user("sell", "vendedor")
    c = TestClient(app, follow_redirects=False)
    assert do_login(c, "sell").status_code == 303
    assert c.get("/admin").status_code == 200
    client.post(f"/admin/usuarios/{t.id}/password",
                data={"password": "brand-new-pass-1", "csrf_token": page_token(client, "/admin/usuarios")})
    assert c.get("/admin").status_code == 303
