from types import SimpleNamespace

import pytest

from app import config
from app.security import client_ip


def req(host="10.0.0.1", xff=None):
    headers = {"x-forwarded-for": xff} if xff is not None else {}
    return SimpleNamespace(client=SimpleNamespace(host=host) if host else None, headers=headers)


def test_default_ignores_forwarded_header(monkeypatch):
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 0)
    assert client_ip(req(xff="6.6.6.6")) == "10.0.0.1"


@pytest.mark.parametrize("hops,xff,expected", [
    (1, "1.1.1.1", "1.1.1.1"),
    (1, "9.9.9.9, 1.1.1.1", "1.1.1.1"),            # client-supplied leftmost entry is never trusted
    (2, "9.9.9.9, 1.1.1.1, 172.16.0.1", "1.1.1.1"),
    (2, "1.1.1.1", "1.1.1.1"),                      # fewer entries than hops: fall back to the leftmost we have
    (1, "", "10.0.0.1"),
    (1, " , ", "10.0.0.1"),
])
def test_takes_the_entry_added_by_the_nth_trusted_proxy(monkeypatch, hops, xff, expected):
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", hops)
    assert client_ip(req(xff=xff)) == expected


def test_missing_header_and_missing_client(monkeypatch):
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 1)
    assert client_ip(req()) == "10.0.0.1"
    assert client_ip(req(host=None)) == "unknown"


def test_hops_env_parsing():
    assert config.parse_proxy_hops({}) == 0
    assert config.parse_proxy_hops({"TRUSTED_PROXY_HOPS": "2"}) == 2
    for bad in ("-1", "x", "1.5"):
        with pytest.raises(RuntimeError, match="TRUSTED_PROXY_HOPS"):
            config.parse_proxy_hops({"TRUSTED_PROXY_HOPS": bad})
