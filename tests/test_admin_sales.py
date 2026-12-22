import re
from datetime import timedelta

import pytest

from app import models
from app.services import inventory
from app.services.inventory import stock_of
from app.services.sales import to_local
from app.storage import LocalDiskStorage, get_max_upload_bytes, get_storage
from tests.conftest import page_token
from tests.helpers import seed_product, variant_of

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
PDF = b"%PDF-1.4\n" + b"0" * 40
COST = 40000


@pytest.fixture()
def storage(app, tmp_path):
    st = LocalDiskStorage(tmp_path / "receipts")
    app.dependency_overrides[get_storage] = lambda: st
    st.root_dir = tmp_path / "receipts"
    return st


def files_on_disk(st):
    return sorted(p.name for p in st.root_dir.iterdir()) if st.root_dir.exists() else []


@pytest.fixture()
def admin(client, make_user, login):
    u = make_user("boss", "admin")
    login("boss")
    return u


@pytest.fixture()
def seller(client, make_user, login):
    u = make_user("sell", "vendedor")
    login("sell")
    return u


@pytest.fixture()
def prod(db, user):
    return seed_product(db, user, colors={"NEGRO": None}, stock={("NEGRO", "M"): 5, ("NEGRO", "L"): 1, ("NEGRO", "S"): 0},
                        cost=COST)


def totals(db):
    db.expire_all()
    return (db.query(models.Sale).count(), db.query(models.SaleItem).count(), db.query(models.Receipt).count(),
            db.query(models.StockEntry).count())


def sell(client, db, prod, talle="M", qty=1, price=None, files=(), customer="Juana", pago="Efectivo", token=True,
         extra=None, path="/admin/ventas/nueva"):
    v = variant_of(db, prod, "NEGRO", talle)
    data = {"cliente": customer, "medio_pago": pago, "nota": "", "variant_id": [str(v.id)], "cantidad": [str(qty)],
            "precio": [str(prod.precio_lista if price is None else price)]}
    if token:
        data["csrf_token"] = page_token(client, path)
    data.update(extra or {})
    f = [("comprobantes", (n, c, t)) for n, c, t in files]
    return client.post("/admin/ventas", data=data, files=f or None)


def last_sale(db):
    db.expire_all()
    return db.query(models.Sale).order_by(models.Sale.id.desc()).first()


# ---------------------------------------------------------------- create
def test_pages_require_login(client):
    for path in ("/admin/ventas", "/admin/ventas/nueva", "/admin/ventas/1", "/admin/comprobantes/1"):
        r = client.get(path)
        assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")


def test_form_lists_published_variants_and_disables_out_of_stock(client, seller, db, user, prod):
    seed_product(db, user, marca="Zed", prenda="Oculta", published=False, colors={"ROJO": None}, stock={("ROJO", "M"): 3})
    body = client.get("/admin/ventas/nueva").text
    assert "Nike Remera · NEGRO · M (stock 5)" in body
    assert "Oculta" not in body
    sold_out = re.search(r'<option[^>]*>Nike Remera · NEGRO · S \(stock 0\)', body)
    assert sold_out and "disabled" in sold_out.group(0)
    assert "Efectivo" in body and "Transferencia" in body and "Tarjeta" in body and "QR" in body
    assert 'name="csrf_token"' in body and 'enctype="multipart/form-data"' in body
    assert 'data-list-price="100000"' in body
    assert "cdn" not in body.lower().replace("fonts.googleapis", "")


def test_sale_decrements_stock_and_redirects(client, seller, db, prod, storage):
    v = variant_of(db, prod, "NEGRO", "M")
    r = sell(client, db, prod, qty=2)
    assert r.status_code == 303
    sale = last_sale(db)
    assert r.headers["location"] == f"/admin/ventas/{sale.id}"
    assert stock_of(db, v.id) == 3
    assert (sale.user_id, sale.customer, sale.payment_method, sale.status) == (seller.id, "Juana", "Efectivo", "completada")
    assert client.get(r.headers["location"]).status_code == 200


def test_promo_price_stored_and_list_snapshot_unchanged(client, admin, db, prod):
    assert sell(client, db, prod, price=88000).status_code == 303
    prod = db.get(models.Product, prod.id)
    prod.precio_lista = 150000
    db.commit()
    db.expire_all()
    item = db.query(models.SaleItem).one()
    assert (item.unit_price, item.list_price) == (88000, 100000)
    page = client.get(f"/admin/ventas/{item.sale_id}").text
    assert "88.000" in page and "100.000" in page and "-12%" in page


def test_blank_price_defaults_to_list_price(client, seller, db, prod):
    assert sell(client, db, prod, price="").status_code == 303
    assert db.query(models.SaleItem).one().unit_price == 100000


def test_multiple_rows(client, seller, db, prod):
    m, l = variant_of(db, prod, "NEGRO", "M"), variant_of(db, prod, "NEGRO", "L")
    r = sell(client, db, prod, extra={"variant_id": [str(m.id), str(l.id), ""], "cantidad": ["1", "1", ""],
                                      "precio": ["100000", "90000", ""]})
    assert r.status_code == 303 and db.query(models.SaleItem).count() == 2


def test_oversell_returns_409_keeps_values_and_writes_nothing(client, seller, db, prod, storage):
    before = totals(db)
    r = sell(client, db, prod, talle="L", qty=3, price=95000, customer="Pedro", files=[("a.png", PNG, "image/png")])
    assert r.status_code == 409
    assert "Solo quedan 1 unidades de Nike Remera · NEGRO · L" in r.text
    assert 'value="Pedro"' in r.text and 'value="95000"' in r.text and 'value="3"' in r.text
    assert totals(db) == before and files_on_disk(storage) == []


@pytest.mark.parametrize("over", [
    {"precio": ["-1"]}, {"precio": ["1000000001"]}, {"precio": ["abc"]}, {"precio": ["1.5"]},
    {"cantidad": ["0"]}, {"cantidad": ["1001"]}, {"cantidad": ["x"]}, {"cantidad": [""]},
    {"variant_id": ["99999"]}, {"variant_id": ["abc"]}, {"variant_id": [""], "cantidad": [""], "precio": [""]},
    {"medio_pago": "Bitcoin"}, {"medio_pago": ""}, {"cliente": "x" * 129},
])
def test_invalid_input_is_400_and_writes_nothing(client, seller, db, prod, storage, over):
    before = totals(db)
    kwargs = {}
    extra = dict(over)
    if "medio_pago" in extra:
        kwargs["pago"] = extra.pop("medio_pago")
    if "cliente" in extra:
        kwargs["customer"] = extra.pop("cliente")
    r = sell(client, db, prod, extra=extra, files=[("a.png", PNG, "image/png")], **kwargs)
    assert r.status_code == 400
    assert totals(db) == before and files_on_disk(storage) == []


def test_more_than_30_rows_rejected(client, seller, db, prod):
    v = variant_of(db, prod, "NEGRO", "M")
    r = sell(client, db, prod, extra={"variant_id": [str(v.id)] * 31, "cantidad": ["1"] * 31, "precio": ["1"] * 31})
    assert r.status_code == 400 and db.query(models.Sale).count() == 0


# ---------------------------------------------------------------- upload security
def test_png_receipt_accepted_and_served(client, seller, db, prod, storage):
    r = sell(client, db, prod, files=[("pago.png", PNG, "image/png")])
    assert r.status_code == 303
    rec = db.query(models.Receipt).one()
    assert (rec.content_type, rec.original_name, rec.size) == ("image/png", "pago.png", len(PNG))
    assert files_on_disk(storage) == [rec.stored_name]
    page = client.get(r.headers["location"]).text
    assert f'src="/admin/comprobantes/{rec.id}"' in page
    got = client.get(f"/admin/comprobantes/{rec.id}")
    assert got.status_code == 200 and got.content == PNG
    assert got.headers["content-type"] == "image/png"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["content-disposition"] == "inline; filename*=UTF-8''pago.png"
    assert got.headers["cache-control"] == "private, no-store"


def test_pdf_receipt_is_a_link(client, seller, db, prod, storage):
    r = sell(client, db, prod, files=[("pago.pdf", PDF, "application/pdf")])
    rec = db.query(models.Receipt).one()
    page = client.get(r.headers["location"]).text
    assert f'href="/admin/comprobantes/{rec.id}"' in page and f'src="/admin/comprobantes/{rec.id}"' not in page
    assert client.get(f"/admin/comprobantes/{rec.id}").headers["content-type"] == "application/pdf"


def test_html_disguised_as_png_rejected_nothing_stored(client, seller, db, prod, storage):
    before = totals(db)
    r = sell(client, db, prod, files=[("x.png", b"<html><script>alert(1)</script></html>", "image/png")])
    assert r.status_code == 400 and "comprobante" in r.text.lower()
    assert totals(db) == before and files_on_disk(storage) == []


def test_one_bad_file_rejects_whole_request(client, seller, db, prod, storage):
    before = totals(db)
    r = sell(client, db, prod, files=[("ok.png", PNG, "image/png"), ("bad.png", b"nope", "image/png")])
    assert r.status_code == 400 and totals(db) == before and files_on_disk(storage) == []
    assert stock_of(db, variant_of(db, prod, "NEGRO", "M").id) == 5


def test_oversized_file_rejected(client, app, seller, db, prod, storage):
    app.dependency_overrides[get_max_upload_bytes] = lambda: 100
    before = totals(db)
    r = sell(client, db, prod, files=[("big.png", PNG + b"0" * 200, "image/png")])
    assert r.status_code == 400 and "supera" in r.text
    assert totals(db) == before and files_on_disk(storage) == []
    assert sell(client, db, prod, files=[("small.png", PNG, "image/png")]).status_code == 303


def test_more_than_three_files_rejected(client, seller, db, prod, storage):
    before = totals(db)
    r = sell(client, db, prod, files=[(f"{i}.png", PNG, "image/png") for i in range(4)])
    assert r.status_code == 400 and totals(db) == before and files_on_disk(storage) == []


@pytest.mark.parametrize("name", ["../../etc/passwd.png", "a.php.png", "..\\..\\x.png", "\x00evil.png"])
def test_hostile_filenames_stored_under_random_safe_name(client, seller, db, prod, storage, name, tmp_path):
    assert sell(client, db, prod, files=[(name, PNG, "text/html")]).status_code == 303
    rec = db.query(models.Receipt).one()
    assert re.fullmatch(r"[0-9a-f]{32}\.png", rec.stored_name)
    assert "/" not in rec.original_name and "\\" not in rec.original_name and ".." not in rec.original_name.replace("a.php.png", "")
    assert files_on_disk(storage) == [rec.stored_name]
    assert not (tmp_path / "etc").exists()
    cd = client.get(f"/admin/comprobantes/{rec.id}").headers["content-disposition"]
    assert "/" not in cd and ".." not in cd and "\r" not in cd and "\n" not in cd


def test_storage_failure_after_commit_keeps_sale_and_cleans_up(client, app, seller, db, prod, storage):
    class Flaky(LocalDiskStorage):
        calls = 0

        def save(self, data, ext):
            Flaky.calls += 1
            if Flaky.calls == 2:
                raise OSError("disk full")
            return super().save(data, ext)

    flaky = Flaky(storage.root_dir)
    flaky.root_dir = storage.root_dir
    app.dependency_overrides[get_storage] = lambda: flaky
    r = sell(client, db, prod, files=[("a.png", PNG, "image/png"), ("b.png", PNG, "image/png")])
    assert r.status_code == 303
    assert db.query(models.Sale).count() == 1 and db.query(models.Receipt).count() == 0
    assert files_on_disk(storage) == []
    assert "no se pudieron guardar" in client.get(r.headers["location"]).text


# ---------------------------------------------------------------- csrf / roles
def test_csrf_missing_on_multipart_post_is_403_and_nothing_stored(client, seller, db, prod, storage):
    before = totals(db)
    r = sell(client, db, prod, token=False, files=[("a.png", PNG, "image/png")])
    assert r.status_code == 403 and totals(db) == before and files_on_disk(storage) == []
    r = sell(client, db, prod, token=False, extra={"csrf_token": "wrong"}, files=[("a.png", PNG, "image/png")])
    assert r.status_code == 403 and totals(db) == before and files_on_disk(storage) == []


def make_sale(db, user, prod, talle="M", qty=1, price=100000, customer="Juana"):
    return inventory.create_sale(db, user.id, customer, "Efectivo", "",
                                 [{"variant_id": variant_of(db, prod, "NEGRO", talle).id, "qty": qty, "unit_price": price}])


def add_receipt(db, storage, sale, data=PNG, name="r.png"):
    stored = storage.save(data, "png")
    rec = models.Receipt(sale_id=sale.id, stored_name=stored, original_name=name, content_type="image/png", size=len(data))
    db.add(rec)
    db.commit()
    return rec


def test_anonymous_and_cross_seller_cannot_read_receipts(client, make_user, login, db, user, prod, storage):
    sale = make_sale(db, user, prod)
    rec = add_receipt(db, storage, sale)
    r = client.get(f"/admin/comprobantes/{rec.id}")
    assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")
    make_user("other", "vendedor")
    login("other")
    denied = client.get(f"/admin/comprobantes/{rec.id}")
    missing = client.get("/admin/comprobantes/99999")
    assert denied.status_code == 404 and denied.text == missing.text and PNG not in denied.content
    assert client.get(f"/admin/ventas/{sale.id}").status_code == 404


def test_seller_reads_own_and_admin_reads_any(client, make_user, login, db, prod, storage):
    seller = make_user("sell", "vendedor")
    make_user("boss", "admin")
    sale = make_sale(db, seller, prod)
    rec = add_receipt(db, storage, sale)
    login("sell")
    assert client.get(f"/admin/comprobantes/{rec.id}").content == PNG
    client.post("/admin/logout", data={"csrf_token": page_token(client, "/admin")})
    login("boss")
    assert client.get(f"/admin/comprobantes/{rec.id}").content == PNG


def test_missing_file_on_disk_is_404_page(client, admin, db, user, prod, storage):
    rec = add_receipt(db, storage, make_sale(db, user, prod))
    (storage.root_dir / rec.stored_name).unlink()
    r = client.get(f"/admin/comprobantes/{rec.id}")
    assert r.status_code == 404 and "<html" in r.text


def test_add_receipts_to_existing_sale(client, make_user, login, db, prod, storage):
    seller = make_user("sell", "vendedor")
    make_user("other", "vendedor")
    sale = make_sale(db, seller, prod)
    login("other")
    tok = page_token(client, "/admin")
    r = client.post(f"/admin/ventas/{sale.id}/comprobantes", data={"csrf_token": tok},
                    files=[("comprobantes", ("a.png", PNG, "image/png"))])
    assert r.status_code == 404 and files_on_disk(storage) == []
    client.post("/admin/logout", data={"csrf_token": tok})
    login("sell")
    tok = page_token(client, f"/admin/ventas/{sale.id}")
    assert client.post(f"/admin/ventas/{sale.id}/comprobantes",
                       files=[("comprobantes", ("a.png", PNG, "image/png"))]).status_code == 403
    r = client.post(f"/admin/ventas/{sale.id}/comprobantes", data={"csrf_token": tok},
                    files=[("comprobantes", ("a.png", PNG, "image/png"))])
    assert r.status_code == 303 and db.query(models.Receipt).count() == 1
    bad = client.post(f"/admin/ventas/{sale.id}/comprobantes", data={"csrf_token": tok},
                      files=[("comprobantes", ("a.png", b"<html>", "image/png"))])
    assert bad.status_code == 303 and db.query(models.Receipt).count() == 1 and len(files_on_disk(storage)) == 1


def test_max_ten_receipts_per_sale(client, admin, db, user, prod, storage):
    sale = make_sale(db, user, prod)
    for _ in range(10):
        add_receipt(db, storage, sale)
    tok = page_token(client, f"/admin/ventas/{sale.id}")
    r = client.post(f"/admin/ventas/{sale.id}/comprobantes", data={"csrf_token": tok},
                    files=[("comprobantes", ("a.png", PNG, "image/png"))])
    assert r.status_code == 303 and db.query(models.Receipt).count() == 10 and len(files_on_disk(storage)) == 10


def test_vendedor_cannot_void_or_delete_receipts(client, make_user, login, db, prod, storage):
    seller = make_user("sell", "vendedor")
    sale = make_sale(db, seller, prod)
    rec = add_receipt(db, storage, sale)
    login("sell")
    tok = page_token(client, f"/admin/ventas/{sale.id}")
    r = client.post(f"/admin/ventas/{sale.id}/anular", data={"csrf_token": tok, "confirmar": "on"})
    assert r.status_code == 403
    r = client.post(f"/admin/ventas/{sale.id}/comprobantes/{rec.id}/eliminar", data={"csrf_token": tok})
    assert r.status_code == 403
    db.expire_all()
    assert db.get(models.Sale, sale.id).status == "completada" and db.query(models.Receipt).count() == 1
    assert files_on_disk(storage) == [rec.stored_name]


def test_admin_deletes_receipt_with_audit(client, admin, db, user, prod, storage):
    sale = make_sale(db, user, prod)
    rec = add_receipt(db, storage, sale)
    tok = page_token(client, f"/admin/ventas/{sale.id}")
    assert client.post(f"/admin/ventas/{sale.id}/comprobantes/{rec.id}/eliminar", data={}).status_code == 403
    assert db.query(models.Receipt).count() == 1
    r = client.post(f"/admin/ventas/{sale.id}/comprobantes/{rec.id}/eliminar", data={"csrf_token": tok})
    assert r.status_code == 303 and db.query(models.Receipt).count() == 0 and files_on_disk(storage) == []
    assert db.query(models.AuditLog).filter_by(action="receipt_delete").count() == 1
    assert client.post(f"/admin/ventas/{sale.id}/comprobantes/{rec.id}/eliminar", data={"csrf_token": tok}).status_code == 404


def test_receipt_of_other_sale_not_deletable_via_wrong_sale(client, admin, db, user, prod, storage):
    s1, s2 = make_sale(db, user, prod), make_sale(db, user, prod)
    rec = add_receipt(db, storage, s1)
    tok = page_token(client, f"/admin/ventas/{s2.id}")
    r = client.post(f"/admin/ventas/{s2.id}/comprobantes/{rec.id}/eliminar", data={"csrf_token": tok})
    assert r.status_code == 404 and db.query(models.Receipt).count() == 1


# ---------------------------------------------------------------- void
def test_admin_void_restores_stock_and_stays_visible(client, admin, db, user, prod):
    v = variant_of(db, prod, "NEGRO", "M")
    sale = make_sale(db, user, prod, qty=2)
    assert stock_of(db, v.id) == 3
    tok = page_token(client, f"/admin/ventas/{sale.id}")
    r = client.post(f"/admin/ventas/{sale.id}/anular", data={"csrf_token": tok})
    assert r.status_code == 303 and stock_of(db, v.id) == 3  # no confirmation: nothing happens
    assert client.post(f"/admin/ventas/{sale.id}/anular", data={"confirmar": "on"}).status_code == 403
    r = client.post(f"/admin/ventas/{sale.id}/anular", data={"csrf_token": tok, "confirmar": "on"})
    assert r.status_code == 303 and stock_of(db, v.id) == 5
    assert "ANULADA" in client.get(f"/admin/ventas/{sale.id}").text.upper()
    lst = client.get("/admin/ventas").text
    assert "anulada" in lst
    again = client.post(f"/admin/ventas/{sale.id}/anular", data={"csrf_token": tok, "confirmar": "on"})
    assert again.status_code == 303 and stock_of(db, v.id) == 5
    assert client.post("/admin/ventas/9999/anular", data={"csrf_token": tok, "confirmar": "on"}).status_code == 404


# ---------------------------------------------------------------- list
def test_vendedor_sees_only_own_sales_and_no_costs(client, make_user, login, db, user, prod):
    mine = make_user("sell", "vendedor")
    make_sale(db, mine, prod, customer="ClienteMio", price=80000)
    make_sale(db, user, prod, customer="ClienteAjeno")
    login("sell")
    body = client.get("/admin/ventas").text
    assert "ClienteMio" in body and "ClienteAjeno" not in body and "1 venta" in body
    assert "Promo -20%" in body
    assert str(COST) not in body and "40.000" not in body and "Ganancia" not in body and "sin costo" not in body
    assert "ClienteAjeno" not in client.get("/admin/ventas?vendedor=" + str(user.id)).text
    detail = client.get(f"/admin/ventas/{last_sale(db).id - 1}").text
    assert "40.000" not in detail and "Costo" not in detail and "Ganancia" not in detail
    assert client.get(f"/admin/ventas/{last_sale(db).id}").status_code == 404


def test_admin_sees_profit_and_sin_costo(client, admin, db, user, prod):
    make_sale(db, user, prod, price=100000)
    uncosted = seed_product(db, user, prenda="Short", colors={"AZUL": None}, stock={("AZUL", "M"): 2})
    inventory.create_sale(db, user.id, "SC", "Efectivo", "", [
        {"variant_id": variant_of(db, uncosted, "AZUL", "M").id, "qty": 1, "unit_price": 50000}])
    body = client.get("/admin/ventas").text
    assert "60.000" in body and "sin costo" in body and "A precio de lista" in body
    detail = client.get(f"/admin/ventas/{last_sale(db).id - 1}").text
    assert "40.000" in detail and "60.000" in detail


def test_filters(client, admin, db, user, prod):
    s1 = make_sale(db, user, prod, customer="Ana Gómez")
    s2 = make_sale(db, user, prod, customer="Beto")
    s3 = make_sale(db, user, prod, customer="Cata")
    other = models.User(username="v2", password_hash="x", role="vendedor", active=True)
    db.add(other)
    db.commit()
    s4 = make_sale(db, other, prod, customer="Dani")
    s1.created_at = s1.created_at - timedelta(days=10)
    s2.created_at = s2.created_at - timedelta(days=5)
    inventory.void_sale(db, s3.id, user.id)
    db.commit()
    day = lambda s: to_local(s.created_at).date().isoformat()  # noqa: E731
    r = client.get(f"/admin/ventas?desde={day(s2)}&hasta={day(s2)}").text
    assert "Beto" in r and "Ana" not in r and "Cata" not in r
    assert "Ana" not in client.get(f"/admin/ventas?desde={day(s2)}").text
    assert "Cata" not in client.get(f"/admin/ventas?hasta={day(s2)}").text
    r = client.get("/admin/ventas?estado=anulada").text
    assert "Cata" in r and "Beto" not in r
    r = client.get("/admin/ventas?estado=completada").text
    assert "Cata" not in r and "Beto" in r
    r = client.get("/admin/ventas?q=GÓMEZ").text
    assert "Ana" in r and "Beto" not in r
    r = client.get(f"/admin/ventas?vendedor={other.id}").text
    assert "Dani" in r and "Beto" not in r
    assert client.get("/admin/ventas?desde=basura&estado=zzz&vendedor=x&page=abc").status_code == 200


def test_pagination(client, admin, db, user, prod):
    seed = seed_product(db, user, prenda="Bulk", colors={"X": None}, stock={("X", "M"): 100})
    vid = variant_of(db, seed, "X", "M").id
    for i in range(27):
        inventory.create_sale(db, user.id, f"Cli{i:02d}", "Efectivo", "", [{"variant_id": vid, "qty": 1, "unit_price": 1}])
    p1 = client.get("/admin/ventas").text
    assert "27 ventas" in p1 and "Cli26" in p1 and "Cli02" in p1 and "Cli01" not in p1
    p2 = client.get("/admin/ventas?page=2").text
    assert "Cli01" in p2 and "Cli00" in p2 and "Cli02" not in p2
    assert client.get("/admin/ventas?page=99").status_code == 200
    assert client.get("/admin/ventas?page=-3").status_code == 200


def test_xss_in_customer_name_is_escaped(client, seller, db, prod):
    evil = "<script>alert(1)</script>"
    r = sell(client, db, prod, customer=evil)
    assert r.status_code == 303
    for path in ("/admin/ventas", r.headers["location"]):
        body = client.get(path).text
        assert evil not in body and "&lt;script&gt;" in body
    assert evil not in sell(client, db, prod, qty=99, customer=evil).text  # re-rendered form too


def test_nav_has_ventas_link_and_nueva_venta_action(client, seller):
    home = client.get("/admin").text
    assert 'href="/admin/ventas"' in home and 'href="/admin/ventas/nueva"' in home and "Nueva venta" in home


def test_oversized_declared_body_is_rejected_early_with_413(client, db, admin, prod, storage):
    before = totals(db)
    too_big = str((8 * 4 + 2) * 1024 * 1024)
    r = client.post("/admin/ventas", content=b"x", headers={"content-length": too_big,
                                                            "content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 413
    assert totals(db) == before and files_on_disk(storage) == []
