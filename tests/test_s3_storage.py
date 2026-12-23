import boto3
import pytest
from moto import mock_aws

from app import config, storage
from app.storage import IMAGE_EXTS, LocalDiskStorage, S3Storage

BUCKET = "malta-test"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


@pytest.fixture()
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


def make(s3, prefix="receipts", exts=("png", "jpg", "webp", "pdf")):
    return S3Storage(s3, BUCKET, prefix, exts)


def test_roundtrip_under_prefix_with_random_name(s3):
    st = make(s3)
    name = st.save(PNG, "png")
    assert name.endswith(".png") and len(name) == 36
    assert st.read(name) == PNG
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET)["Contents"]]
    assert keys == [f"receipts/{name}"]
    assert st.save(PNG, "png") != name


def test_prefixes_are_isolated(s3):
    receipts, photos = make(s3), make(s3, "products", IMAGE_EXTS)
    name = receipts.save(PNG, "png")
    with pytest.raises(FileNotFoundError):
        photos.read(name)


def test_missing_object_is_file_not_found(s3):
    with pytest.raises(FileNotFoundError):
        make(s3).read("0" * 32 + ".png")


@pytest.mark.parametrize("bad", ["../x.png", "a/b.png", "x.png", "0" * 32 + ".exe", "", None, "0" * 32 + ".pdf/../a"])
def test_refuses_unsafe_names(s3, bad):
    st = make(s3, exts=("png",))
    with pytest.raises(FileNotFoundError):
        st.read(bad)
    with pytest.raises(FileNotFoundError):
        st.delete(bad)


def test_extension_not_allowed(s3):
    with pytest.raises(ValueError):
        make(s3, "products", IMAGE_EXTS).save(b"%PDF-1", "pdf")


def test_delete_is_idempotent(s3):
    st = make(s3)
    name = st.save(PNG, "png")
    st.delete(name)
    st.delete(name)
    with pytest.raises(FileNotFoundError):
        st.read(name)


def test_backend_error_becomes_oserror(s3):
    st = S3Storage(s3, "bucket-that-does-not-exist", "receipts", ("png",))
    with pytest.raises(OSError):
        st.read("0" * 32 + ".png")
    with pytest.raises(OSError):
        st.save(PNG, "png")


def test_factory_defaults_to_local(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path))
    assert isinstance(storage.get_storage(), LocalDiskStorage)
    assert isinstance(storage.get_product_storage(), LocalDiskStorage)


def test_factory_s3(monkeypatch, s3):
    monkeypatch.setattr(config, "STORAGE_BACKEND", "s3")
    monkeypatch.setattr(config, "S3_BUCKET", BUCKET)
    monkeypatch.setattr(storage, "_s3_client", lambda: s3)
    r, p = storage.get_storage(), storage.get_product_storage()
    assert isinstance(r, S3Storage) and isinstance(p, S3Storage)
    assert (r.prefix, p.prefix) == ("receipts", "products")
    assert p.exts == IMAGE_EXTS


def test_unknown_backend_fails_fast(monkeypatch):
    monkeypatch.setattr(config, "STORAGE_BACKEND", "dropbox")
    with pytest.raises(RuntimeError, match="STORAGE_BACKEND"):
        storage.get_storage()


def test_s3_backend_requires_settings():
    env = {"STORAGE_BACKEND": "s3"}
    with pytest.raises(RuntimeError, match="S3_BUCKET"):
        config.validate_storage(env)
    config.validate_storage({"STORAGE_BACKEND": "local"})
    config.validate_storage({"STORAGE_BACKEND": "s3", "S3_BUCKET": "b", "S3_ENDPOINT_URL": "https://x",
                             "S3_ACCESS_KEY_ID": "a", "S3_SECRET_ACCESS_KEY": "s"})
