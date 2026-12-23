import re

import pytest
from fastapi.testclient import TestClient

from app import models, create_app
from app.security import LoginRateLimiter
from tests.conftest import PASSWORD, do_login, page_token, snapshot, token_from

FAIL_MSG = "Usuario o contraseña incorrectos"
RATE_MSG = "Demasiados intentos fallidos"
CSRF_MSG = "Token CSRF inválido o ausente"


def norm(html):
    return re.sub(r'value="[^"]*"', 'value=""', html)


def test_unauthenticated_admin_redirects_to_login_with_next(client):
    r = client.get("/admin")
    assert r.status_code == 303 and r.headers["location"] == "/admin/login?next=/admin"
    r = client.get("/admin/usuarios")
    assert r.status_code == 303 and r.headers["location"] == "/admin/login?next=/admin/usuarios"


def test_login_page_has_csrf_and_no_store(client):
    r = client.get("/admin/login")
    assert r.status_code == 200
    assert 'name="csrf_token"' in r.text
    assert r.headers["cache-control"] == "no-store"


def test_login_success_then_home_shows_name_and_role(client, make_user):
    make_user("ana", "admin")
    r = do_login(client, "ana")
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    r = client.get("/admin")
    assert r.status_code == 200
    assert "ana" in r.text and "admin" in r.text
    assert r.headers["cache-control"] == "no-store"


def test_login_is_case_insensitive_on_username(client, make_user):
    make_user("ana", "admin")
    assert do_login(client, "  ANA ").status_code == 303


@pytest.mark.parametrize("nxt,expected", [
    ("/admin/usuarios", "/admin/usuarios"),
    ("//evil.com", "/admin"),
    ("https://evil.com", "/admin"),
    ("/admin\\evil", "/admin"),
    ("/other", "/admin"),
])
def test_login_next_is_validated(client, make_user, nxt, expected):
    make_user("ana", "admin")
    token = page_token(client, "/admin/login")
    r = client.post("/admin/login", data={"username": "ana", "password": PASSWORD, "csrf_token": token, "next": nxt})
    assert r.status_code == 303 and r.headers["location"] == expected


def test_login_requires_csrf(client, make_user, db):
    make_user("ana", "admin")
    client.get("/admin/login")
    before = snapshot(db)
    r = client.post("/admin/login", data={"username": "ana", "password": PASSWORD})
    assert r.status_code == 403 and CSRF_MSG in r.text
    r = client.post("/admin/login", data={"username": "ana", "password": PASSWORD, "csrf_token": "nope"})
    assert r.status_code == 403 and CSRF_MSG in r.text
    assert client.get("/admin").status_code == 303  # not logged in
    assert snapshot(db) == before


def test_login_csrf_via_header(client, make_user):
    make_user("ana", "admin")
    token = page_token(client, "/admin/login")
    r = client.post("/admin/login", data={"username": "ana", "password": PASSWORD}, headers={"X-CSRF-Token": token})
    assert r.status_code == 303


def test_failures_share_one_generic_message(make_user, session_factory):
    make_user("ana", "admin")
    make_user("off", "vendedor", active=False)
    bodies = []
    for user, pw in [("ana", "wrong-password-1"), ("ghost", PASSWORD), ("off", PASSWORD)]:
        c = TestClient(create_app(session_factory=session_factory), follow_redirects=False)
        r = do_login(c, user, pw)
        assert r.status_code == 401
        assert FAIL_MSG in r.text
        bodies.append(norm(r.text).replace(f'value="{user}"', ""))
        assert c.get("/admin").status_code == 303
    assert len({len(b) for b in bodies}) <= 2  # only the echoed username may differ


def test_unknown_user_still_runs_a_password_verification(client, monkeypatch):
    from app.routers import admin_auth

    calls = []
    real = admin_auth.verify_password
    monkeypatch.setattr(admin_auth, "verify_password", lambda p, h: calls.append(h) or real(p, h))
    assert do_login(client, "ghost").status_code == 401
    assert len(calls) == 1


def test_rate_limit_after_5_failures_then_expires(client, app, make_user):
    make_user("ana", "admin")
    t = [0.0]
    app.state.login_limiter = LoginRateLimiter(clock=lambda: t[0])
    for _ in range(5):
        assert do_login(client, "ana", "bad-password-x").status_code == 401
    r = do_login(client, "ana", PASSWORD)  # correct password is also blocked
    assert r.status_code == 429 and RATE_MSG in r.text and "Retry-After" in r.headers
    assert client.get("/admin").status_code == 303
    t[0] += 601
    assert do_login(client, "ana", PASSWORD).status_code == 303


def test_rate_limit_key_is_username_lowercase_and_ip(app, session_factory, make_user):
    make_user("ana", "admin")
    make_user("bob", "admin")
    t = [0.0]
    app.state.login_limiter = LoginRateLimiter(clock=lambda: t[0])
    c1 = TestClient(app, follow_redirects=False, client=("1.1.1.1", 1))
    for name in ["ana", "ANA", "Ana", "ana", "aNa"]:
        assert do_login(c1, name, "bad-password-x").status_code == 401
    assert do_login(c1, "ana", PASSWORD).status_code == 429
    assert do_login(c1, "bob", PASSWORD).status_code == 303  # other username
    c2 = TestClient(app, follow_redirects=False, client=("2.2.2.2", 1))
    assert do_login(c2, "ana", PASSWORD).status_code == 303  # other ip


def test_success_resets_counter(client, app, make_user):
    make_user("ana", "admin")
    app.state.login_limiter = LoginRateLimiter(clock=lambda: 0.0)
    for _ in range(4):
        do_login(client, "ana", "bad-password-x")
    assert do_login(client, "ana", PASSWORD).status_code == 303
    client.post("/admin/logout", data={"csrf_token": page_token(client)})
    for _ in range(4):
        assert do_login(client, "ana", "bad-password-x").status_code == 401
    assert do_login(client, "ana", PASSWORD).status_code == 303


def test_session_is_reset_on_login(client, make_user):
    make_user("ana", "admin")
    before = page_token(client, "/admin/login")
    do_login(client, "ana")
    after = page_token(client, "/admin")
    assert before != after


def test_logout_is_post_only_with_csrf(client, make_user, login):
    make_user("ana", "admin")
    login("ana")
    assert client.get("/admin/logout").status_code == 405
    r = client.post("/admin/logout")
    assert r.status_code == 403 and CSRF_MSG in r.text
    assert client.get("/admin").status_code == 200  # still logged in
    r = client.post("/admin/logout", data={"csrf_token": page_token(client)})
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"
    assert client.get("/admin").status_code == 303


def test_deactivated_user_is_kicked_on_next_request(client, make_user, login, db):
    u = make_user("ana", "vendedor")
    login("ana")
    assert client.get("/admin").status_code == 200
    u.active = False
    db.commit()
    r = client.get("/admin")
    assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")
    u.active = True
    db.commit()
    assert client.get("/admin").status_code == 303  # session was cleared, not merely ignored


def test_deleted_user_is_kicked(client, make_user, login, db):
    u = make_user("ana", "admin")
    login("ana")
    db.delete(u)
    db.commit()
    assert client.get("/admin").status_code == 303


def test_password_change_invalidates_existing_session(client, make_user, login, db):
    from app.services.users import reset_password

    u = make_user("ana", "admin")
    login("ana")
    reset_password(db, None, u, "another-pass-99")
    assert client.get("/admin").status_code == 303


def test_csrf_token_is_stable_per_session_and_random_across(client, app):
    t1 = page_token(client, "/admin/login")
    assert page_token(client, "/admin/login") == t1
    other = TestClient(app, follow_redirects=False)
    assert page_token(other, "/admin/login") != t1


def test_csrf_token_from_another_session_is_rejected(client, app, make_user, login, db):
    make_user("ana", "admin")
    login("ana")
    other = TestClient(app, follow_redirects=False)
    foreign = page_token(other, "/admin/login")
    before = snapshot(db)
    r = client.post("/admin/usuarios", data={"username": "zed", "role": "vendedor", "password": PASSWORD, "csrf_token": foreign})
    assert r.status_code == 403 and CSRF_MSG in r.text
    assert snapshot(db) == before


def test_home_nav_by_role(app, make_user):
    make_user("boss", "admin")
    make_user("sell", "vendedor")
    a = TestClient(app, follow_redirects=False)
    do_login(a, "boss")
    ra = a.get("/admin")
    assert 'href="/admin/usuarios"' in ra.text and 'href="/admin/panel"' in ra.text
    s = TestClient(app, follow_redirects=False)
    do_login(s, "sell")
    rs = s.get("/admin")
    assert "sell" in rs.text and "vendedor" in rs.text
    assert 'href="/admin/usuarios"' not in rs.text
    assert "Panel" not in rs.text  # admin-only entry


def test_forbidden_page_for_vendedor_is_no_store(client, make_user, login):
    make_user("sell", "vendedor")
    login("sell")
    r = client.get("/admin/usuarios")
    assert r.status_code == 403 and "administradores" in r.text
    assert r.headers["cache-control"] == "no-store"


def test_username_is_escaped_in_html(client, make_user, login):
    make_user("boss", "admin")
    make_user("<script>alert(1)</script>", "vendedor")
    login("boss")
    r = client.get("/admin/usuarios")
    assert "<script>alert(1)</script>" not in r.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text


def test_login_form_echo_is_escaped(client):
    token = page_token(client, "/admin/login")
    r = client.post("/admin/login", data={"username": '"><script>x</script>', "password": "p", "csrf_token": token})
    assert r.status_code == 401
    assert "<script>x</script>" not in r.text


def test_public_routes_are_not_no_store(client, monkeypatch):
    r = client.get("/static/favicon.ico")
    assert "no-store" not in r.headers.get("cache-control", "")


def _logout(client):
    return client.post("/admin/logout", data={"csrf_token": page_token(client)})


def test_old_cookie_is_rejected_after_logout(client, make_user, login):
    make_user("ana", "admin")
    login("ana")
    old = client.cookies.get("malta_session")
    assert _logout(client).status_code == 303
    client.cookies.set("malta_session", old)
    r = client.get("/admin")
    assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")


def test_old_cookie_is_rejected_after_deactivate_and_reactivate(client, make_user, login, db):
    u = make_user("ana", "vendedor")
    login("ana")
    old = client.cookies.get("malta_session")
    from app.services.users import toggle_active

    admin = make_user("boss", "admin")
    toggle_active(db, admin, u)
    toggle_active(db, admin, u)
    assert u.active
    client.cookies.set("malta_session", old)
    assert client.get("/admin").status_code == 303


def test_password_reset_kills_other_session_and_session_has_no_pwv(app, client, make_user, login, db):
    from app.services.users import reset_password

    u = make_user("ana", "vendedor")
    login("ana")
    from itsdangerous import TimestampSigner
    import base64, json

    raw = client.cookies.get("malta_session").split(".")[0]
    data = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)))
    assert "pwv" not in data
    reset_password(db, None, u, "another-pass-99")
    assert client.get("/admin").status_code == 303


def test_unauthenticated_redirect_has_empty_body(client):
    r = client.get("/admin")
    assert r.status_code == 303 and r.content == b""


def test_per_ip_cap_of_30_failures_returns_429(app, make_user):
    t = [0.0]
    app.state.ip_limiter = LoginRateLimiter(max_attempts=30, clock=lambda: t[0])
    c1 = TestClient(app, follow_redirects=False, client=("1.1.1.1", 1))
    for i in range(30):
        assert do_login(c1, f"ghost{i}", "bad-password-x").status_code == 401
    r = do_login(c1, "ghost-new", "bad-password-x")
    assert r.status_code == 429 and RATE_MSG in r.text and "Retry-After" in r.headers
    make_user("ana", "admin")
    assert do_login(c1, "ana", PASSWORD).status_code == 429
    c2 = TestClient(app, follow_redirects=False, client=("2.2.2.2", 1))
    assert do_login(c2, "ana", PASSWORD).status_code == 303
    t[0] += 601
    assert do_login(c1, "ana", PASSWORD).status_code == 303


def test_non_integer_admin_id_gets_html_404(client, make_user, login):
    make_user("boss", "admin")
    login("boss")
    r = client.post("/admin/usuarios/abc/toggle", data={"csrf_token": page_token(client)})
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("text/html")
    assert "Volver al inicio" in r.text


def test_non_admin_validation_errors_stay_json_422(app, client):
    @app.get("/probe/{n}")
    def probe(n: int):
        return {"n": n}

    r = client.get("/probe/abc")
    assert r.status_code == 422 and r.headers["content-type"].startswith("application/json")


def test_behind_one_proxy_spoofed_forwarded_for_cannot_dodge_the_limit(app, make_user, monkeypatch):
    from app import config

    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 1)
    make_user("ana", "admin")
    c = TestClient(app, follow_redirects=False, client=("10.0.0.1", 1))
    for i in range(5):  # attacker rotates the leftmost (client-controlled) entry; the proxy appended the real one
        c.headers["X-Forwarded-For"] = f"9.9.9.{i}, 7.7.7.7"
        assert do_login(c, "ana", "bad-password-x").status_code == 401
    c.headers["X-Forwarded-For"] = "9.9.9.99, 7.7.7.7"
    assert do_login(c, "ana", PASSWORD).status_code == 429
    c.headers["X-Forwarded-For"] = "8.8.8.8"  # a different real client
    assert do_login(c, "ana", PASSWORD).status_code == 303
