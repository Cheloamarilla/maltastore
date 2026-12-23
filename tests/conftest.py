import os
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app import models


@pytest.fixture()
def engine():
    """In-memory SQLite by default; set TEST_DATABASE_URL to run the suite on another database
    (for example Postgres). That database is wiped and recreated for every test."""
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        from app.config import normalize_database_url

        eng = create_engine(normalize_database_url(url))
        Base.metadata.drop_all(eng)
    else:
        eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    yield eng
    if url:
        eng.dispose()
        eng = create_engine(normalize_database_url(url))
        Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture()
def db(engine):
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as session:
        yield session


@pytest.fixture()
def user(db):
    u = models.User(username="ana", password_hash="x", role="vendedor", active=True)
    db.add(u)
    db.commit()
    return u


@pytest.fixture()
def product(db):
    p = models.Product(marca="Nike", prenda="Remera", precio_lista=100000)
    db.add(p)
    db.commit()
    return p


# ---- HTTP / auth fixtures (T3) ----
import re

from fastapi.testclient import TestClient

PASSWORD = "correct-horse-1"
_TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("APP_ENV", "SECRET_KEY", "COOKIE_SECURE", "ADMIN_USERNAME", "ADMIN_PASSWORD"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture()
def app(session_factory):
    from app import create_app

    return create_app(session_factory=session_factory)


@pytest.fixture()
def client(app):
    return TestClient(app, follow_redirects=False)


@pytest.fixture()
def make_user(db):
    from app.security import hash_password

    def _make(username, role="vendedor", password=PASSWORD, active=True):
        u = models.User(username=username, password_hash=hash_password(password), role=role, active=active)
        db.add(u)
        db.commit()
        return u

    return _make


def token_from(response) -> str:
    m = _TOKEN_RE.search(response.text)
    assert m, "no csrf_token field in page"
    return m.group(1)


def do_login(client, username, password=PASSWORD, next=None):
    path = "/admin/login" + (f"?next={next}" if next else "")
    token = token_from(client.get(path))
    data = {"username": username, "password": password, "csrf_token": token}
    if next:
        data["next"] = next
    return client.post("/admin/login", data=data)


def page_token(client, path="/admin"):
    return token_from(client.get(path))


@pytest.fixture()
def login(client):
    def _login(username, password=PASSWORD, next=None):
        r = do_login(client, username, password, next)
        assert r.status_code == 303, r.text
        return r

    return _login


def snapshot(db):
    db.expire_all()
    users = [(u.id, u.username, u.role, u.active, u.password_hash) for u in db.query(models.User).order_by(models.User.id)]
    audits = db.query(models.AuditLog).count()
    return users, audits
