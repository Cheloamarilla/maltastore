import pytest

from app import models
from app.services.inventory import stock_of
from tests.conftest import page_token
from tests.helpers import seed_product, variant_of

COST = 77123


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


def counts(db):
    db.expire_all()
    return db.query(models.Variant).count(), db.query(models.StockEntry).count(), db.query(models.ProductColor).count()


def add(client, prod, **over):
    data = {"product_id": prod.id, "color": "NEGRO", "color_nuevo": "", "talle": "M", "talle_otro": "",
            "cantidad": "3", "costo": "", "nota": "", "csrf_token": page_token(client, "/admin/stock")}
    data.update(over)
    return client.post("/admin/stock/add", data=data)


def adjust(client, prod, variant, **over):
    data = {"product_id": prod.id, "variant_id": variant.id, "ajuste": "-1", "nota": "rotura",
            "csrf_token": page_token(client, "/admin/stock")}
    data.update(over)
    return client.post("/admin/stock/adjust", data=data)


def test_requires_login(client):
    r = client.get("/admin/stock")
    assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")
    assert client.get("/admin/stock").headers.get("cache-control") == "no-store"


def test_grid_shows_counts_and_text_flags(client, admin, prod):
    body = client.get("/admin/stock").text
    assert "Nike" in body and "Remera" in body and "NEGRO" in body
    assert "agotado" in body and "bajo" in body
    assert "1 resultado" in body


def test_search_and_marca_filter(client, admin, db, user, prod):
    seed_product(db, user, marca="Adidas", prenda="Campera", colors={"AZUL": None}, stock={("AZUL", "M"): 2})
    body = client.get("/admin/stock?q=CAMPe").text
    assert "Campera" in body and "Remera" not in body and "1 resultado" in body
    body = client.get("/admin/stock?marca=Nike").text
    assert "Remera" in body and "Campera" not in body
    body = client.get("/admin/stock").text
    assert "2 resultados" in body
    assert "0 resultados" in client.get("/admin/stock?q=zzz").text


def test_vendedor_is_read_only_and_never_sees_costs(client, seller, prod, db):
    r = client.get("/admin/stock")
    assert r.status_code == 200 and "Nike" in r.text
    assert str(COST) not in r.text and "Agregar unidades" not in r.text and "Ajustar stock" not in r.text
    before = counts(db)
    assert add(client, prod).status_code == 403
    assert adjust(client, prod, variant_of(db, prod, "NEGRO", "M")).status_code == 403
    assert counts(db) == before


def test_add_units_existing_variant(client, admin, db, prod):
    r = add(client, prod, costo=str(COST), nota="reposicion")
    assert r.status_code == 303 and r.headers["location"] == "/admin/stock"
    v = variant_of(db, prod, "NEGRO", "M")
    assert stock_of(db, v.id) == 8
    e = db.query(models.StockEntry).filter_by(variant_id=v.id).order_by(models.StockEntry.id.desc()).first()
    assert (e.qty, e.unit_cost, e.kind, e.note, e.user_id) == (3, COST, "ingreso", "reposicion", admin.id)
    assert "ahora hay 8" in client.get("/admin/stock").text


def test_add_units_new_color_and_custom_talle(client, admin, db, prod):
    r = add(client, prod, color="", color_nuevo=" verde ", talle="otro", talle_otro="XXL", cantidad="2")
    assert r.status_code == 303
    v = variant_of(db, prod, "VERDE", "XXL")
    assert v is not None and stock_of(db, v.id) == 2
    assert db.query(models.ProductColor).filter_by(product_id=prod.id, color="VERDE").count() == 1
    assert "VERDE" in client.get("/admin/stock").text


@pytest.mark.parametrize("over,msg", [
    ({"cantidad": "0"}, "La cantidad debe ser un número entre 1 y 1000"),
    ({"cantidad": "1001"}, "La cantidad debe ser un número entre 1 y 1000"),
    ({"cantidad": "abc"}, "La cantidad debe ser un número entre 1 y 1000"),
    ({"costo": "-1"}, "El costo debe ser un número entero de Gs, 0 o más"),
    ({"costo": "1.5"}, "El costo debe ser un número entero de Gs, 0 o más"),
    ({"color": "", "color_nuevo": ""}, "Indicá el color"),
    ({"talle": "otro", "talle_otro": ""}, "Indicá el talle"),
    ({"color_nuevo": "x" * 65}, "El color es demasiado largo"),
])
def test_add_units_validation_changes_nothing(client, admin, db, prod, over, msg):
    before = counts(db)
    r = add(client, prod, **over)
    assert r.status_code == 303
    assert counts(db) == before
    assert msg in client.get("/admin/stock").text


def test_add_units_unknown_product_404_and_csrf(client, admin, db, prod):
    before = counts(db)
    assert add(client, prod, product_id=999).status_code == 404
    assert add(client, prod, csrf_token="bad").status_code == 403
    assert counts(db) == before


def test_adjust_positive_and_negative(client, admin, db, prod):
    v = variant_of(db, prod, "NEGRO", "M")
    assert adjust(client, prod, v, ajuste="-2", nota="roto").status_code == 303
    assert stock_of(db, v.id) == 3
    assert adjust(client, prod, v, ajuste="4", nota="conteo").status_code == 303
    assert stock_of(db, v.id) == 7
    last = db.query(models.StockEntry).order_by(models.StockEntry.id.desc()).first()
    assert (last.kind, last.qty, last.unit_cost, last.note, last.user_id) == ("ajuste", 4, None, "conteo", admin.id)
    assert "ahora hay 7" in client.get("/admin/stock").text


@pytest.mark.parametrize("over,msg", [
    ({"nota": "  "}, "La nota es obligatoria"),
    ({"ajuste": "0"}, "El ajuste debe ser un número entero distinto de 0"),
    ({"ajuste": "x"}, "El ajuste debe ser un número entero distinto de 0"),
    ({"ajuste": "-99"}, "El ajuste dejaría el stock en negativo"),
])
def test_adjust_validation_changes_nothing(client, admin, db, prod, over, msg):
    v = variant_of(db, prod, "NEGRO", "M")
    before = counts(db)
    assert adjust(client, prod, v, **over).status_code == 303
    assert counts(db) == before and stock_of(db, v.id) == 5
    assert msg in client.get("/admin/stock").text


def test_adjust_variant_of_other_product_rejected(client, admin, db, user, prod):
    other = seed_product(db, user, marca="B", prenda="C", colors={"A": None}, stock={("A", "M"): 3})
    v = variant_of(db, other, "A", "M")
    before = counts(db)
    assert adjust(client, prod, v).status_code == 404
    assert counts(db) == before
