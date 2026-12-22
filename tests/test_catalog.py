from app import models
from app.services import inventory
from app.services.catalog import PLACEHOLDER_IMAGE, build_catalog, inventory_rows
from app.services.stock import sort_talles
from tests.helpers import seed_product, variant_of


def test_empty_db(db):
    assert build_catalog(db) == ([], [])
    assert inventory_rows(db) == []


def test_template_contract(db, user):
    seed_product(
        db, user, colors={"NEGRO": None, "BLANCO": "https://img/b.jpg", "ROJO": "https://img/r.jpg"},
        stock={("NEGRO", "M"): 1, ("NEGRO", "S"): 2, ("BLANCO", "L"): 3, ("ROJO", "M"): 0},
    )
    productos, talles = build_catalog(db)
    assert talles == ["S", "M", "L"]
    (p,) = productos
    assert set(p) == {"Marca", "Prenda", "Colores", "Imagen", "ImagenesPorColor", "Precio"}
    assert (p["Marca"], p["Prenda"], p["Precio"]) == ("Nike", "Remera", 100000)
    assert p["Colores"] == ["NEGRO", "BLANCO", "ROJO"]  # creation order, stable
    assert p["Imagen"] == "https://img/b.jpg"  # first color that has an image
    assert p["ImagenesPorColor"] == {
        "NEGRO": {"imagen": None, "talles": ["S", "M"]},
        "BLANCO": {"imagen": "https://img/b.jpg", "talles": ["L"]},
        "ROJO": {"imagen": "https://img/r.jpg", "talles": []},  # sold out still listed
    }


def test_placeholder_when_no_images(db, user):
    seed_product(db, user, colors={"NEGRO": None}, stock={("NEGRO", "M"): 1})
    assert build_catalog(db)[0][0]["Imagen"] == PLACEHOLDER_IMAGE


def test_unpublished_hidden_and_voided_sale_restores_stock(db, user):
    seed_product(db, user, marca="X", prenda="Oculto", published=False, colors={"A": None}, stock={("A", "M"): 1})
    p = seed_product(db, user, colors={"A": None}, stock={("A", "M"): 1})
    sale = inventory.create_sale(db, user.id, "", "", "", [
        {"variant_id": variant_of(db, p, "A", "M").id, "qty": 1, "unit_price": 1}])
    productos, talles = build_catalog(db)
    assert [x["Prenda"] for x in productos] == ["Remera"]
    assert productos[0]["ImagenesPorColor"]["A"]["talles"] == [] and talles == []
    inventory.void_sale(db, sale.id, user.id)
    assert build_catalog(db)[0][0]["ImagenesPorColor"]["A"]["talles"] == ["M"]


def test_variant_color_without_product_color_row_still_listed(db, user):
    p = seed_product(db, user, colors={"A": None}, stock={("A", "M"): 1, ("Z", "M"): 1})
    assert build_catalog(db)[0][0]["Colores"] == ["A", "Z"]


def test_sort_talles():
    assert sort_talles({"XL", "42", "M", "S", "L", "38", "XS"}) == ["S", "M", "L", "XL", "38", "42", "XS"]


def test_inventory_rows_fields(db, user):
    seed_product(db, user, colors={"A": None}, stock={("A", "M"): 4})
    assert inventory_rows(db) == [
        {"marca": "Nike", "prenda": "Remera", "color": "A", "talle": "M", "stock": 4, "precio_lista": 100000}]
    assert db.query(models.Variant).count() == 1
