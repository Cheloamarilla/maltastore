"""The real routes running on S3Storage (moto): receipts stay private, photos are public,
and nothing ever touches the local disk."""
import boto3
import pytest
from moto import mock_aws

from app import models
from app.storage import IMAGE_EXTS, S3Storage, get_product_storage, get_storage
from tests.test_admin_sales import PNG, admin, prod, sell, seller  # noqa: F401  (fixtures + helper)
from tests.test_product_photos import create

BUCKET = "malta-int"


@pytest.fixture()
def bucket(app):
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        app.dependency_overrides[get_storage] = lambda: S3Storage(client, BUCKET, "receipts")
        app.dependency_overrides[get_product_storage] = lambda: S3Storage(client, BUCKET, "products", IMAGE_EXTS)
        yield client


def keys(client):
    return sorted(o["Key"] for o in client.list_objects_v2(Bucket=BUCKET).get("Contents", []))


def test_receipt_is_stored_in_s3_and_served_only_to_logged_in_users(client, seller, db, prod, bucket):
    r = sell(client, db, prod, files=[("pago.png", PNG, "image/png")])
    assert r.status_code == 303
    rec = db.query(models.Receipt).one()
    assert keys(bucket) == [f"receipts/{rec.stored_name}"]
    got = client.get(f"/admin/comprobantes/{rec.id}")
    assert got.status_code == 200 and got.content == PNG
    assert got.headers["cache-control"] == "private, no-store"
    client.cookies.clear()
    assert client.get(f"/admin/comprobantes/{rec.id}").status_code in (303, 401, 403)
    assert client.get(f"/media/products/{rec.stored_name}").status_code == 404  # never public


def test_product_photo_is_stored_in_s3_and_public(client, admin, db, bucket):
    r = create(client, [("a.png", PNG, "image/png"), ("", b"", "application/octet-stream")])
    assert r.status_code in (200, 303)
    name = [k.split("/", 1)[1] for k in keys(bucket)][0]
    assert keys(bucket) == [f"products/{name}"]
    client.cookies.clear()
    got = client.get(f"/media/products/{name}")
    assert got.status_code == 200 and got.content == PNG
    assert "immutable" in got.headers["cache-control"]


def test_storage_outage_is_logged_not_mistaken_for_a_missing_file(app, client, seller, db, prod, bucket, caplog):
    sell(client, db, prod, files=[("pago.png", PNG, "image/png")])
    rec = db.query(models.Receipt).one()
    app.dependency_overrides[get_storage] = lambda: S3Storage(bucket, "no-such-bucket", "receipts")
    with caplog.at_level("ERROR"):
        assert client.get(f"/admin/comprobantes/{rec.id}").status_code == 404
    assert "could not be read from storage" in caplog.text


def test_missing_object_is_a_plain_404_without_error_log(client, seller, db, prod, bucket, caplog):
    sell(client, db, prod, files=[("pago.png", PNG, "image/png")])
    rec = db.query(models.Receipt).one()
    bucket.delete_object(Bucket=BUCKET, Key=f"receipts/{rec.stored_name}")
    with caplog.at_level("ERROR"):
        assert client.get(f"/admin/comprobantes/{rec.id}").status_code == 404
    assert "could not be read" not in caplog.text
