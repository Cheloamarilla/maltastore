import json
from pathlib import Path

import pytest

from app import models
from app.services.inventory import stock_of
from scripts import import_sheet

FIXTURE = Path(__file__).parent / "fixtures" / "sheet_rows.json"


@pytest.fixture()
def rows():
    return json.loads(FIXTURE.read_text())


def totals(db):
    db.expire_all()
    return tuple(db.query(m).count() for m in (
        models.Product, models.ProductColor, models.Variant, models.StockEntry, models.Sale, models.User,
        models.AuditLog))


def test_import_counts_and_stock(db, rows):
    summary = import_sheet.run_import(db, rows)
    # 7 valid rows: Nike Remera (4) + Adidas Campera (3); the empty row is skipped
    assert (summary.products, summary.variants, summary.units_in, summary.sales, summary.skipped) == (2, 5, 7, 2, 1)
    db.expire_all()
    nike = db.query(models.Product).filter_by(marca="Nike").one()
    adidas = db.query(models.Product).filter_by(marca="Adidas").one()
    assert nike.precio_lista == 220000 and adidas.precio_lista == 350000  # most frequent / valid
    assert {c.color: c.image_url for c in nike.colors} == {"BEIGE": "https://drive.google.com/uc?id=IMG1", "#ffffff": None}
    assert {c.color for c in adidas.colors} == {"NEGRO"}
    stock = {(v.product.marca, v.color, v.talle): stock_of(db, v.id) for v in db.query(models.Variant)}
    assert stock == {("Nike", "BEIGE", "M"): 1, ("Nike", "#ffffff", "L"): 1, ("Nike", "BEIGE", "L"): 1,
                     ("Adidas", "NEGRO", "S"): 1, ("Adidas", "NEGRO", "XL"): 1}
    assert sum(stock.values()) == 7 - 2


def test_import_entries_sales_and_system_user(db, rows):
    import_sheet.run_import(db, rows)
    db.expire_all()
    bot = db.query(models.User).filter_by(username="sheet-import").one()
    assert bot.role == "vendedor" and bot.active is False and len(bot.password_hash) > 20
    entries = db.query(models.StockEntry).all()
    assert len(entries) == 7 and all(
        (e.qty, e.unit_cost, e.kind, e.note, e.user_id) == (1, None, "ingreso", "Importado de Google Sheets", bot.id)
        for e in entries)
    sales = {s.customer: s for s in db.query(models.Sale)}
    juan = sales["Juan"]
    assert juan.user_id == bot.id and juan.note == "Vendedor (sheet): Ana" and juan.status == "completada"
    (item,) = juan.items
    assert (item.qty, item.unit_price, item.list_price) == (1, 200000, 220000)
    luis = sales[""]
    assert luis.items[0].unit_price == 350000  # malformed 'Precio de Venta' falls back to list price
    assert luis.note == "Vendedor (sheet): Luis"


def test_refuses_when_products_exist_and_writes_nothing(db, rows, product):
    before = totals(db)
    with pytest.raises(import_sheet.ImportRefused, match="ya hay modelos"):
        import_sheet.run_import(db, rows)
    assert totals(db) == before


def test_dry_run_writes_nothing_but_reports(db, rows):
    summary = import_sheet.run_import(db, rows, dry_run=True)
    assert (summary.products, summary.units_in, summary.sales) == (2, 7, 2)
    assert totals(db) == (0, 0, 0, 0, 0, 0, 0)


def test_error_rolls_back_everything(db, rows, monkeypatch):
    calls = {"n": 0}
    real = import_sheet.inventory.create_sale

    def boom(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return real(*a, **k)

    monkeypatch.setattr(import_sheet.inventory, "create_sale", boom)
    with pytest.raises(RuntimeError):
        import_sheet.run_import(db, rows)
    assert totals(db) == (0, 0, 0, 0, 0, 0, 0)


def test_main_refuses_with_exit_2(engine, session_factory, rows, product, capsys):
    code = import_sheet.main(["--file", str(FIXTURE)], session_factory=session_factory)
    assert code == 2
    assert "ya hay modelos" in capsys.readouterr().err


def test_main_file_and_dry_run(engine, session_factory, capsys, db):
    assert import_sheet.main(["--file", str(FIXTURE), "--dry-run"], session_factory=session_factory) == 0
    out = capsys.readouterr().out
    assert "Modelos: 2" in out and "Unidades ingresadas: 7" in out and "Ventas: 2" in out and "dry-run" in out
    assert totals(db) == (0, 0, 0, 0, 0, 0, 0)
    assert import_sheet.main(["--file", str(FIXTURE)], session_factory=session_factory) == 0
    assert totals(db)[0] == 2


def test_color_normalization_in_import(db):
    import_sheet.run_import(db, [
        {"Prenda": "P", "Marca": "M", "Color": "Beige", "Talle": "m", "Precio de Lista": "10.000 Gs", "Ventas": "0"},
        {"Prenda": "P", "Marca": "M", "Color": "BEIGE", "Talle": "M", "Precio de Lista": "10.000 Gs", "Ventas": "0"}])
    db.expire_all()
    (v,) = db.query(models.Variant).all()
    assert (v.color, v.talle) == ("BEIGE", "M") and stock_of(db, v.id) == 2
