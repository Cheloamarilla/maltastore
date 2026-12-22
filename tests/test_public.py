from app.routers import public
from tests.helpers import seed_product


def test_public_router_no_longer_uses_the_sheet():
    assert not hasattr(public, "requests")
    assert not hasattr(public, "SHEET_URL")


def test_home_and_inventario_empty_db(client):
    r = client.get("/")
    assert r.status_code == 200
    assert client.get("/inventario").json() == {"inventario": []}


def test_home_renders_db_products_without_auth(client, db, user):
    seed_product(db, user, colors={"NEGRO": None}, stock={("NEGRO", "M"): 2})
    seed_product(db, user, marca="Adidas", prenda="Campera", published=False,
                 colors={"AZUL": None}, stock={("AZUL", "M"): 2})
    r = client.get("/")
    assert r.status_code == 200
    assert "Nike" in r.text and "Remera" in r.text
    assert "Adidas" not in r.text  # unpublished stays hidden
    assert "Gs. 100.000" in r.text


def test_inventario_shape_one_dict_per_variant(client, db, user):
    seed_product(db, user, colors={"NEGRO": None}, stock={("NEGRO", "M"): 2, ("NEGRO", "L"): 0})
    r = client.get("/inventario")
    assert r.status_code == 200
    rows = sorted(r.json()["inventario"], key=lambda d: d["talle"])
    assert rows == [
        {"marca": "Nike", "prenda": "Remera", "color": "NEGRO", "talle": "L", "stock": 0, "precio_lista": 100000},
        {"marca": "Nike", "prenda": "Remera", "color": "NEGRO", "talle": "M", "stock": 2, "precio_lista": 100000},
    ]
