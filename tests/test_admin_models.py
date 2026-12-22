import pytest

from app import models
from app.services import inventory
from app.services.catalog import build_catalog
from tests.conftest import page_token
from tests.helpers import seed_product, variant_of


@pytest.fixture()
def admin(client, make_user, login):
    u = make_user("boss", "admin")
    login("boss")
    return u


def counts(db):
    db.expire_all()
    return (db.query(models.Product).count(), db.query(models.ProductColor).count(),
            db.query(models.AuditLog).count())


def create(client, **over):
    data = {"marca": "Nike", "prenda": "Buzo", "precio_lista": "150000", "published": "1",
            "color": ["Negro", "Blanco"], "imagen": ["https://drive.google.com/file/d/ID1/view", ""],
            "csrf_token": page_token(client, "/admin/modelos/nuevo")}
    data.update(over)
    return client.post("/admin/modelos/nuevo", data=data)


def edit(client, product_id, **over):
    data = {"precio_lista": "100000", "published": "1", "csrf_token": page_token(client, f"/admin/modelos/{product_id}")}
    data.update(over)
    return client.post(f"/admin/modelos/{product_id}", data=data)


def test_vendedor_and_anonymous_blocked(client, make_user, login, db, user):
    p = seed_product(db, user)
    assert client.get("/admin/modelos").status_code == 303
    make_user("sell", "vendedor")
    login("sell")
    for path in ("/admin/modelos", "/admin/modelos/nuevo", f"/admin/modelos/{p.id}"):
        assert client.get(path).status_code == 403
    token = page_token(client)
    assert client.post("/admin/modelos/nuevo", data={"csrf_token": token, "marca": "a", "prenda": "b",
                                                     "precio_lista": "1", "color": ["x"]}).status_code == 403
    assert client.post(f"/admin/modelos/{p.id}", data={"csrf_token": token, "precio_lista": "1"}).status_code == 403
    assert counts(db)[0] == 1


def test_list_page(client, admin, db, user):
    seed_product(db, user, published=False, prenda="Oculta")
    body = client.get("/admin/modelos").text
    assert "Oculta" in body and "Nuevo modelo" in body and "no publicado" in body


def test_create_model(client, admin, db):
    r = create(client)
    assert r.status_code == 303
    p = db.query(models.Product).one()
    assert (p.marca, p.prenda, p.precio_lista, p.published) == ("Nike", "Buzo", 150000, True)
    assert r.headers["location"] == f"/admin/modelos/{p.id}"
    colors = {c.color: c.image_url for c in p.colors}
    assert colors == {"NEGRO": "https://drive.google.com/uc?id=ID1", "BLANCO": None}
    log = db.query(models.AuditLog).one()
    assert log.action == "product.create" and log.user_id == admin.id and "Buzo" in log.detail
    assert "Modelo Nike Buzo creado" in client.get("/admin/modelos").text


def test_create_unpublished_when_checkbox_absent(client, admin, db):
    data = {"marca": "Nike", "prenda": "Buzo", "precio_lista": "5", "color": ["Negro"], "imagen": [""],
            "csrf_token": page_token(client, "/admin/modelos/nuevo")}
    assert client.post("/admin/modelos/nuevo", data=data).status_code == 303
    assert db.query(models.Product).one().published is False


@pytest.mark.parametrize("over,msg", [
    ({"precio_lista": "0"}, "El precio de lista debe ser un número entero de Gs mayor a 0"),
    ({"precio_lista": "-5"}, "El precio de lista debe ser un número entero de Gs mayor a 0"),
    ({"precio_lista": "1,5"}, "El precio de lista debe ser un número entero de Gs mayor a 0"),
    ({"marca": " "}, "Marca y prenda son obligatorias"),
    ({"prenda": ""}, "Marca y prenda son obligatorias"),
    ({"color": ["", " "], "imagen": ["", ""]}, "Agregá al menos un color"),
    ({"color": ["Negro", "negro"], "imagen": ["", ""]}, "Hay colores repetidos"),
    ({"imagen": ["javascript:alert(1)", ""]}, "La imagen debe ser una URL http(s) de hasta 500 caracteres"),
    ({"imagen": ["https://x.com/" + "a" * 500, ""]}, "La imagen debe ser una URL http(s) de hasta 500 caracteres"),
])
def test_create_validation(client, admin, db, over, msg):
    r = create(client, **over)
    assert r.status_code == 400 and msg in r.text
    assert counts(db) == (0, 0, 0)


def test_create_duplicate_and_csrf(client, admin, db):
    assert create(client).status_code == 303
    before = counts(db)
    r = create(client, marca="NIKE", prenda="buzo")
    assert r.status_code == 409 and "Ya existe un modelo con esa marca y prenda" in r.text
    assert create(client, csrf_token="bad").status_code == 403
    assert counts(db) == before


def test_form_pages_render_with_csrf(client, admin, db, user):
    p = seed_product(db, user, colors={"NEGRO": "https://x.com/a.jpg"})
    for path in ("/admin/modelos/nuevo", f"/admin/modelos/{p.id}"):
        r = client.get(path)
        assert r.status_code == 200 and 'name="csrf_token"' in r.text
    assert "https://x.com/a.jpg" in client.get(f"/admin/modelos/{p.id}").text
    assert client.get("/admin/modelos/999").status_code == 404


def test_edit_price_does_not_change_past_sales(client, admin, db, user):
    p = seed_product(db, user, colors={"A": None}, stock={("A", "M"): 3})
    sale = inventory.create_sale(db, user.id, "", "", "", [
        {"variant_id": variant_of(db, p, "A", "M").id, "qty": 1, "unit_price": 90000}])
    assert edit(client, p.id, precio_lista="120000").status_code == 303
    db.expire_all()
    assert db.get(models.Product, p.id).precio_lista == 120000
    assert db.get(models.Sale, sale.id).items[0].list_price == 100000
    log = db.query(models.AuditLog).one()
    assert log.action == "product.update" and "100000" in log.detail and "120000" in log.detail


def test_edit_publish_toggle_and_images_and_add_color(client, admin, db, user):
    p = seed_product(db, user, colors={"A": None}, stock={("A", "M"): 3})
    color = p.colors[0]
    r = edit(client, p.id, **{f"imagen_{color.id}": "https://drive.google.com/open?id=Q1",
                              "nuevo_color": "rojo", "nuevo_imagen": "https://x.com/r.png"})
    assert r.status_code == 303
    db.expire_all()
    prod = db.get(models.Product, p.id)
    assert {c.color: c.image_url for c in prod.colors} == {
        "A": "https://drive.google.com/uc?id=Q1", "ROJO": "https://x.com/r.png"}
    assert build_catalog(db)[0][0]["Imagen"] == "https://drive.google.com/uc?id=Q1"
    # unpublish: checkbox absent
    data = {"precio_lista": "100000", "csrf_token": page_token(client, f"/admin/modelos/{p.id}")}
    assert client.post(f"/admin/modelos/{p.id}", data=data).status_code == 303
    db.expire_all()
    assert db.get(models.Product, p.id).published is False
    assert build_catalog(db) == ([], [])


@pytest.mark.parametrize("over,msg", [
    ({"precio_lista": "0"}, "El precio de lista debe ser un número entero de Gs mayor a 0"),
    ({"nuevo_color": "A"}, "Ese color ya existe"),
    ({"nuevo_color": "Rojo", "nuevo_imagen": "ftp://x"}, "La imagen debe ser una URL http(s) de hasta 500 caracteres"),
    ({"nuevo_color": "", "nuevo_imagen": "https://x.com/a.png"}, "Indicá el color para la imagen nueva"),
])
def test_edit_validation_changes_nothing(client, admin, db, user, over, msg):
    p = seed_product(db, user, colors={"A": None})
    before = counts(db)
    r = edit(client, p.id, **({"precio_lista": "999"} | over))
    assert r.status_code == 400 and msg in r.text
    assert counts(db) == before
    db.expire_all()
    assert db.get(models.Product, p.id).precio_lista == 100000


def test_edit_bad_image_for_existing_color_rejected(client, admin, db, user):
    p = seed_product(db, user, colors={"A": None})
    r = edit(client, p.id, **{f"imagen_{p.colors[0].id}": "javascript:1"})
    assert r.status_code == 400


def test_no_delete_route(client, admin, db, user):
    p = seed_product(db, user)
    token = page_token(client)
    for path in (f"/admin/modelos/{p.id}/delete", f"/admin/modelos/{p.id}/eliminar"):
        assert client.post(path, data={"csrf_token": token}).status_code in (404, 405)
    assert client.delete(f"/admin/modelos/{p.id}").status_code in (404, 405)
    assert counts(db)[0] == 1


def test_nav_links(client, admin):
    body = client.get("/admin").text
    assert 'href="/admin/stock"' in body and 'href="/admin/modelos"' in body
    assert "Ventas <small>próximamente" in body and "Panel <small>próximamente" in body


def test_nav_for_vendedor(client, make_user, login):
    make_user("sell", "vendedor")
    login("sell")
    body = client.get("/admin").text
    assert 'href="/admin/stock"' in body and 'href="/admin/modelos"' not in body
