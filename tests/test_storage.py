import os
import re
import stat

import pytest

from app.storage import InvalidReceipt, LocalDiskStorage, validate_receipt

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
JPG = b"\xff\xd8\xff\xe0" + b"0" * 40
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"0" * 40
PDF = b"%PDF-1.4\n" + b"0" * 40
LIMIT = 1024


@pytest.mark.parametrize("data,ext,ctype", [(PNG, "png", "image/png"), (JPG, "jpg", "image/jpeg"),
                                            (WEBP, "webp", "image/webp"), (PDF, "pdf", "application/pdf")])
def test_detects_type_by_magic_bytes_ignoring_client(data, ext, ctype):
    r = validate_receipt("whatever.exe", data, "text/html", LIMIT)
    assert (r.ext, r.content_type, r.size, r.data) == (ext, ctype, len(data), data)


@pytest.mark.parametrize("data", [b"<html><script>alert(1)</script></html>", b"GIF89a" + b"0" * 20, b"",
                                  b"RIFF\x00\x00\x00\x00WAVE" + b"0" * 20, b" %PDF-1.4"])
def test_rejects_other_types_and_empty(data):
    with pytest.raises(InvalidReceipt) as exc:
        validate_receipt("x.png", data, "image/png", LIMIT)
    assert str(exc.value)


def test_rejects_over_limit_with_spanish_message():
    with pytest.raises(InvalidReceipt, match="supera"):
        validate_receipt("x.png", PNG + b"0" * LIMIT, "image/png", LIMIT)
    assert validate_receipt("x.png", PNG, "image/png", len(PNG)).size == len(PNG)


@pytest.mark.parametrize("raw,expected", [
    ("../../etc/passwd.png", "passwd.png"), ("..\\..\\win\\a.png", "a.png"), ("a\x00b\x07c.png", "abc.png"),
    ("", "comprobante"), ("   ", "comprobante"), ("/", "comprobante"), (None, "comprobante"),
    ("é" * 200, "é" * 120),
])
def test_sanitizes_original_name(raw, expected):
    assert validate_receipt(raw, PNG, "image/png", LIMIT).original_name == expected


def test_local_storage_random_names_and_private_dir(tmp_path):
    st = LocalDiskStorage(tmp_path / "up" / "receipts")
    a, b = st.save(PNG, "png"), st.save(PNG, "png")
    assert a != b and re.fullmatch(r"[0-9a-f]{32}\.png", a)
    assert st.read(a) == PNG
    assert stat.S_IMODE(os.stat(tmp_path / "up" / "receipts").st_mode) == 0o700
    st.delete(a)
    with pytest.raises(FileNotFoundError):
        st.read(a)
    st.delete(a)  # idempotent


@pytest.mark.parametrize("bad", ["../x.png", "/etc/passwd", "a/b.png", "x.png", "..", ""])
def test_local_storage_refuses_unsafe_names(tmp_path, bad):
    st = LocalDiskStorage(tmp_path / "r")
    with pytest.raises(FileNotFoundError):
        st.read(bad)
    st.delete(bad)  # never raises, never touches anything outside


def test_local_storage_rejects_static_dir():
    from pathlib import Path
    import app

    with pytest.raises(ValueError):
        LocalDiskStorage(Path(app.__file__).resolve().parent.parent / "static" / "receipts")
