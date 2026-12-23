import logging

import pytest

from app import config, create_app


def test_dev_generates_random_key_and_warns(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        k1 = config.resolve_secret_key({})
        k2 = config.resolve_secret_key({"APP_ENV": "dev"})
    assert len(k1) >= 32 and k1 != k2
    assert "SECRET_KEY" in caplog.text


def test_non_dev_without_secret_key_raises():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        config.resolve_secret_key({"APP_ENV": "prod"})
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        config.resolve_secret_key({"APP_ENV": "prod", "SECRET_KEY": ""})


def test_explicit_secret_key_is_used():
    assert config.resolve_secret_key({"APP_ENV": "prod", "SECRET_KEY": "s" * 40}) == "s" * 40


def test_create_app_fails_at_startup_in_prod_without_key(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app()


def test_cookie_secure_flag(monkeypatch, session_factory):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("COOKIE_SECURE", "true")
    c = TestClient(create_app(session_factory=session_factory), base_url="https://testserver")
    r = c.get("/admin/login")
    assert "secure" in r.headers["set-cookie"].lower()


def test_cookie_attributes_default(client):
    r = client.get("/admin/login")
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert "secure" not in cookie
    assert "max-age=43200" in cookie


def test_cookie_secure_defaults_by_env():
    assert config.cookie_secure({}) is False
    assert config.cookie_secure({"APP_ENV": "dev"}) is False
    assert config.cookie_secure({"APP_ENV": "prod"}) is True
    assert config.cookie_secure({"APP_ENV": "prod", "COOKIE_SECURE": "false"}) is False
    assert config.cookie_secure({"APP_ENV": "dev", "COOKIE_SECURE": "true"}) is True


@pytest.mark.parametrize("raw,expected", [
    ("postgres://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
    ("postgresql://u:p@h/db?sslmode=require", "postgresql+psycopg://u:p@h/db?sslmode=require"),
    ("postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
    ("sqlite:///./malta.db", "sqlite:///./malta.db"),
])
def test_normalize_database_url(raw, expected):
    assert config.normalize_database_url(raw) == expected
