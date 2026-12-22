import pytest

from app import security
from app.security import (
    LoginRateLimiter,
    hash_password,
    safe_next,
    validate_password,
    verify_password,
)


def test_hash_format_is_self_describing_and_salted():
    h = hash_password("a-long-password")
    parts = h.split("$")
    assert parts[0] == "scrypt" and len(parts) == 6
    assert all(p for p in parts)
    assert int(parts[1]) >= 2**14 and int(parts[2]) >= 8 and int(parts[3]) >= 1
    assert "a-long-password" not in h
    assert hash_password("a-long-password") != h  # random salt


def test_verify_password():
    h = hash_password("a-long-password")
    assert verify_password("a-long-password", h) is True
    assert verify_password("a-long-passworD", h) is False
    assert verify_password("", h) is False


@pytest.mark.parametrize("stored", ["", "x", "scrypt$1$2", "bcrypt$16384$8$1$AAAA$AAAA",
                                    "scrypt$abc$8$1$AAAA$AAAA", "scrypt$16384$8$1$!!$!!",
                                    "scrypt$1073741824$8$1$AAAA$AAAA"])
def test_verify_rejects_malformed_or_hostile_hash(stored):
    assert verify_password("whatever-long", stored) is False


def test_validate_password_min_length_10():
    with pytest.raises(ValueError, match="al menos 10 caracteres"):
        validate_password("123456789")
    assert validate_password("1234567890") is None
    with pytest.raises(ValueError):
        validate_password("x" * 1000)


@pytest.mark.parametrize("value,expected", [
    ("/admin", "/admin"),
    ("/admin/usuarios", "/admin/usuarios"),
    ("/admin?x=1", "/admin?x=1"),
    (None, "/admin"), ("", "/admin"),
    ("//evil.com", "/admin"), ("//admin", "/admin"),
    ("https://evil.com", "/admin"), ("http://evil.com/admin", "/admin"),
    ("/admin\\..\\evil", "/admin"), ("/\\evil.com", "/admin"),
    ("/adminx", "/admin"), ("/other", "/admin"), ("admin", "/admin"),
    ("/admin/\n//evil.com", "/admin"), ("/admin/../x", "/admin"),
    ("/admin?next=http://evil.com", "/admin"),
    ("javascript:alert(1)", "/admin"),
])
def test_safe_next(value, expected):
    assert safe_next(value) == expected


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_rate_limiter_blocks_after_5_failures_and_expires():
    clock = Clock()
    rl = LoginRateLimiter(clock=clock)
    key = ("ana", "1.1.1.1")
    for _ in range(4):
        rl.register_failure(key)
        assert not rl.is_blocked(key)
    rl.register_failure(key)
    assert rl.is_blocked(key)
    assert 0 < rl.retry_after(key) <= 600
    assert not rl.is_blocked(("ana", "2.2.2.2"))
    clock.t += 601
    assert not rl.is_blocked(key)


def test_rate_limiter_reset_and_sliding_window():
    clock = Clock()
    rl = LoginRateLimiter(clock=clock)
    key = ("ana", "ip")
    for _ in range(4):
        rl.register_failure(key)
    rl.reset(key)
    for _ in range(4):
        rl.register_failure(key)
    assert not rl.is_blocked(key)
    clock.t += 700  # old failures age out
    rl.register_failure(key)
    assert not rl.is_blocked(key)


def test_rate_limiter_prunes_expired_keys():
    clock = Clock()
    rl = LoginRateLimiter(clock=clock)
    for i in range(50):
        rl.register_failure((f"u{i}", "ip"))
    clock.t += 700
    rl.prune()
    assert rl.size() == 0
