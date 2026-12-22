"""T8 / S11: product photo upload from the admin forms, served publicly under /media/products."""
import pytest

from app import models
from app.storage import LocalDiskStorage, get_max_image_bytes, get_product_storage, get_storage
from tests.conftest import page_token
from tests.helpers import seed_product

PNG = b"\x89PNG\r\n\x1a\n" + b"1" * 40
JPG = b"\xff\xd8\xff\xe0" + b"2" * 40
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"3" * 30
GIF = b"GIF89a" + b"4" * 40
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
PDF = b"%PDF-1.4\n" + b"5" * 40
HTML = b"<html><script>alert(1)</script></html>"
EMPTY = ("", b"", "application/octet-stream")


@pytest.fixture()
def admin(client, make_user, login):
    u = make_user("boss", "admin")
    login("boss")
    return u


@pytest.fixture()
def storage(app, tmp_path):
    st = LocalDiskStorage(tmp_path / "products", exts=("png", "jpg", "webp"))
    app.dependency_overrides[get_product_storage] = lambda: st
    st.dir = tmp_path / "products"
    return st


def on_disk(st):
    return sorted(p.name for p in st.dir.iterdir()) if st.dir.exists() else []


def create(client, files, colors=("Negro", "Blanco"), urls=None, token=None, **over):
    urls = urls or [""] * len(colors)
    data = {"marca": "Nike", "prenda": "Buzo", "precio_lista": "150000", "published": "1",
            "color": list(colors), "imagen": urls,
            "csrf_token": token or page_token(client, "/admin/modelos/nuevo")}
    data.update(over)
    return client.post("/admin/modelos/nuevo", data=data, files=[("foto", f) for f in files])


def edit(client, pid, files=None, token=None, **over):
    data = {"precio_lista": "100000", "published": "1",
            "csrf_token": token or page_token(client, f"/admin/modelos/{pid}")}
    data.update(over)
    return client.post(f"/admin/modelos/{pid}", data=data, files=files or [("_", EMPTY)])


def color_row(db, pid, color):
    db.expire_all()
    return db.query(models.ProductColor).filter_by(product_id=pid, color=color).one()


def snap(db):
    db.expire_all()
    return (db.query(models.Product).count(),
            sorted((c.id, c.color, c.image_url) for c in db.query(models.ProductColor)),
            db.query(models.AuditLog).count())


@pytest.mark.parametrize("data,ext,ctype", [(PNG, "png", "image/png"), (JPG, "jpg", "image/jpeg"),
                                            (WEBP, "webp", "image/webp")])
def test_create_with_photo_and_public_serving(client, admin, db, storage, data, ext, ctype):
    r = create(client, [("a.bin", data, "application/x-whatever"), EMPTY])
    assert r.status_code == 303
    row = color_row(db, db.query(models.Product).one().id, "NEGRO")
    assert row.image_url.startswith("/media/products/") and row.image_url.endswith("." + ext)
    assert color_row(db, row.product_id, "BLANCO").image_url is None
    assert on_disk(storage) == [row.image_url.rsplit("/", 1)[1]]
    client.cookies.clear()  # public: no session
    pub = client.get(row.image_url)
    assert pub.status_code == 200 and pub.content == data
    assert pub.headers["content-type"] == ctype
    assert pub.headers["x-content-type-options"] == "nosniff"
    assert pub.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_catalog_shows_uploaded_photo(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), EMPTY])
    path = color_row(db, db.query(models.Product).one().id, "NEGRO").image_url
    client.cookies.clear()
    home = client.get("/")
    assert home.status_code == 200 and path in home.text
    assert client.get(path).content == PNG


def test_catalog_service_keeps_relative_path(db, user):
    from app.services.catalog import build_catalog
    seed_product(db, user, colors={"NEGRO": "/media/products/" + "a" * 32 + ".png"}, stock={("NEGRO", "M"): 1})
    prods, _ = build_catalog(db)
    assert prods[0]["ImagenesPorColor"]["NEGRO"]["imagen"].startswith("/media/products/")


def test_file_wins_over_url(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), EMPTY], urls=["https://x.com/a.jpg", "https://x.com/b.jpg"])
    pid = db.query(models.Product).one().id
    assert color_row(db, pid, "NEGRO").image_url.startswith("/media/products/")
    assert color_row(db, pid, "BLANCO").image_url == "https://x.com/b.jpg"


@pytest.mark.parametrize("bad,name", [(HTML, "x.png"), (GIF, "x.gif"), (SVG, "x.svg"), (PDF, "x.pdf"),
                                      (b"", "x.png"), (b"%PDF-1.4", "x.png")])
def test_invalid_files_rejected_on_create(client, admin, db, storage, bad, name):
    before = snap(db)
    r = create(client, [("ok.png", PNG, "image/png"), (name, bad or b"x", "image/png")])
    assert r.status_code == 400 and "PNG, JPG o WEBP" in r.text
    assert snap(db) == before and on_disk(storage) == []


def test_oversize_rejected_nothing_stored(client, admin, app, db, storage):
    app.dependency_overrides[get_max_image_bytes] = lambda: 100
    before = snap(db)
    r = create(client, [("ok.png", PNG, "image/png"), ("big.png", PNG + b"0" * 200, "image/png")])
    assert r.status_code == 400 and "supera" in r.text
    assert snap(db) == before and on_disk(storage) == []


def test_image_limit_capped_at_5mb(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 50)
    assert get_max_image_bytes() == 5 * 1024 * 1024
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 2)
    assert get_max_image_bytes() == 2 * 1024 * 1024


def test_max_12_files(client, admin, db, storage):
    colors = [f"C{i}" for i in range(13)]
    before = snap(db)
    r = create(client, [("a.png", PNG, "image/png")] * 13, colors=colors)
    assert r.status_code == 400 and "12" in r.text
    assert snap(db) == before and on_disk(storage) == []


def test_photo_without_color_rejected(client, admin, db, storage):
    before = snap(db)
    r = create(client, [("a.png", PNG, "image/png"), ("b.png", PNG, "image/png")], colors=("Negro", ""))
    assert r.status_code == 400 and on_disk(storage) == [] and snap(db) == before


def test_rule_error_after_upload_leaves_no_files(client, admin, db, storage):
    r = create(client, [("a.png", PNG, "image/png"), EMPTY], precio_lista="abc")
    assert r.status_code == 400 and on_disk(storage) == []


def test_files_are_private_perms(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), EMPTY])
    assert oct(storage.dir.stat().st_mode & 0o777) == "0o700"
    assert oct((storage.dir / on_disk(storage)[0]).stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize("name", ["../x", "%2e%2e", "%2e%2e%2f%2e%2e%2fetc%2fpasswd", "A" * 32 + ".png",
                                  "a" * 31 + ".png", "a" * 33 + ".png", "a" * 32 + ".gif", "a" * 32 + ".pdf",
                                  "a" * 32 + ".PNG", "..", "x.png"])
def test_odd_names_404(client, storage, name):
    assert client.get(f"/media/products/{name}").status_code == 404


def test_missing_file_404_not_500(client, storage):
    r = client.get("/media/products/" + "a" * 32 + ".png")
    assert r.status_code == 404


def test_receipts_not_served_under_media(client, app, storage, tmp_path):
    rec = LocalDiskStorage(tmp_path / "receipts")
    app.dependency_overrides[get_storage] = lambda: rec
    name = rec.save(PNG, "png")
    assert client.get(f"/media/products/{name}").status_code == 404


def test_replace_removes_old_file_keeps_others(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), ("b.jpg", JPG, "image/jpeg")])
    pid = db.query(models.Product).one().id
    neg, bla = color_row(db, pid, "NEGRO"), color_row(db, pid, "BLANCO")
    old_neg, old_bla = neg.image_url, bla.image_url
    r = edit(client, pid, files=[(f"foto_{neg.id}", ("n.webp", WEBP, "image/webp"))])
    assert r.status_code == 303
    new_neg = color_row(db, pid, "NEGRO").image_url
    assert new_neg != old_neg and new_neg.endswith(".webp")
    assert color_row(db, pid, "BLANCO").image_url == old_bla
    assert on_disk(storage) == sorted([new_neg.rsplit("/", 1)[1], old_bla.rsplit("/", 1)[1]])
    assert client.get(old_neg).status_code == 404
    log = db.query(models.AuditLog).order_by(models.AuditLog.id.desc()).first()
    assert "NEGRO" in log.detail and "foto" in log.detail


def test_edit_keeps_local_photo_when_nothing_posted(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), EMPTY])
    pid = db.query(models.Product).one().id
    neg = color_row(db, pid, "NEGRO")
    url = neg.image_url
    assert edit(client, pid, **{f"imagen_{neg.id}": ""}).status_code == 303
    assert color_row(db, pid, "NEGRO").image_url == url and len(on_disk(storage)) == 1


def test_clear_photo(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), EMPTY])
    pid = db.query(models.Product).one().id
    neg = color_row(db, pid, "NEGRO")
    assert edit(client, pid, **{f"quitar_{neg.id}": "1"}).status_code == 303
    assert color_row(db, pid, "NEGRO").image_url is None and on_disk(storage) == []


def test_url_replaces_local_photo_and_deletes_file(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), EMPTY])
    pid = db.query(models.Product).one().id
    neg = color_row(db, pid, "NEGRO")
    edit(client, pid, **{f"imagen_{neg.id}": "https://x.com/z.jpg"})
    assert color_row(db, pid, "NEGRO").image_url == "https://x.com/z.jpg" and on_disk(storage) == []


def test_external_url_never_deleted(client, admin, db, storage):
    create(client, [EMPTY, EMPTY], urls=["https://x.com/a.jpg", ""])
    pid = db.query(models.Product).one().id
    neg = color_row(db, pid, "NEGRO")
    keep = storage.save(PNG, "png")  # unrelated file must survive
    edit(client, pid, files=[(f"foto_{neg.id}", ("n.png", PNG, "image/png"))])
    assert color_row(db, pid, "NEGRO").image_url.startswith("/media/products/")
    assert keep in on_disk(storage) and len(on_disk(storage)) == 2
    edit(client, pid, **{f"quitar_{neg.id}": "1"})
    assert keep in on_disk(storage) and color_row(db, pid, "NEGRO").image_url is None


def test_never_deletes_foreign_paths(client, admin, db, storage):
    """image_url not under /media/products (or traversal-ish) is never touched on replace."""
    p = seed_product(db, admin, colors={"NEGRO": "/media/products/../receipts/" + "a" * 32 + ".png"})
    victim = storage.dir.parent / "receipts"
    victim.mkdir()
    (victim / ("a" * 32 + ".png")).write_bytes(PNG)
    cid = color_row(db, p.id, "NEGRO").id
    edit(client, p.id, files=[(f"foto_{cid}", ("n.png", PNG, "image/png"))])
    assert (victim / ("a" * 32 + ".png")).exists()


def test_invalid_file_in_one_row_changes_nothing(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), ("b.png", PNG, "image/png")])
    pid = db.query(models.Product).one().id
    neg, bla = color_row(db, pid, "NEGRO"), color_row(db, pid, "BLANCO")
    before, files = snap(db), on_disk(storage)
    r = edit(client, pid, files=[(f"foto_{neg.id}", ("n.jpg", JPG, "image/jpeg")),
                                 (f"foto_{bla.id}", ("evil.png", HTML, "image/png"))], precio_lista="999")
    assert r.status_code == 400 and "PNG, JPG o WEBP" in r.text
    assert snap(db) == before and on_disk(storage) == files


def test_edit_adds_new_color_with_photo(client, admin, db, storage):
    create(client, [EMPTY, EMPTY])
    pid = db.query(models.Product).one().id
    r = edit(client, pid, files=[("nuevo_foto", ("n.png", PNG, "image/png"))], nuevo_color="Rojo")
    assert r.status_code == 303 and color_row(db, pid, "ROJO").image_url.startswith("/media/products/")


def test_edit_page_shows_thumbnail_and_clear(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), EMPTY])
    pid = db.query(models.Product).one().id
    url = color_row(db, pid, "NEGRO").image_url
    body = client.get(f"/admin/modelos/{pid}").text
    assert f'src="{url}"' in body and "Quitar foto" in body and 'enctype="multipart/form-data"' in body
    assert 'accept="image/png,image/jpeg,image/webp"' in body
    assert 'accept="image/png,image/jpeg,image/webp"' in client.get("/admin/modelos/nuevo").text
    assert 'enctype="multipart/form-data"' in client.get("/admin/modelos/nuevo").text


def test_csrf_missing_on_multipart(client, admin, db, storage):
    before = snap(db)
    r = client.post("/admin/modelos/nuevo", data={"marca": "N", "prenda": "B", "precio_lista": "1",
                                                  "color": ["x"]}, files=[("foto", ("a.png", PNG, "image/png"))])
    assert r.status_code == 403 and snap(db) == before and on_disk(storage) == []


def test_vendedor_and_anonymous_cannot_upload(client, make_user, login, db, storage, user):
    p = seed_product(db, user, colors={"NEGRO": None})
    cid = color_row(db, p.id, "NEGRO").id
    r = client.post(f"/admin/modelos/{p.id}", data={"precio_lista": "1"},
                    files=[(f"foto_{cid}", ("a.png", PNG, "image/png"))])
    assert r.status_code == 303 and on_disk(storage) == []
    make_user("sell", "vendedor")
    login("sell")
    token = page_token(client)
    assert client.post(f"/admin/modelos/{p.id}", data={"precio_lista": "1", "csrf_token": token},
                       files=[(f"foto_{cid}", ("a.png", PNG, "image/png"))]).status_code == 403
    assert client.post("/admin/modelos/nuevo", data={"csrf_token": token, "marca": "a", "prenda": "b",
                                                     "precio_lista": "1", "color": ["x"]},
                       files=[("foto", ("a.png", PNG, "image/png"))]).status_code == 403
    assert on_disk(storage) == [] and color_row(db, p.id, "NEGRO").image_url is None


def test_head_on_public_photo_returns_headers_without_body(client, admin, db, storage):
    create(client, [("a.png", PNG, "image/png"), EMPTY])
    row = color_row(db, db.query(models.Product).one().id, "NEGRO")
    client.cookies.clear()
    r = client.head(row.image_url)
    assert r.status_code == 200 and r.content == b""
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
