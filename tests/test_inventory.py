import pytest
from sqlalchemy import func, select

from app import models
from app.services import inventory as inv


@pytest.fixture()
def variant(db, product):
    return inv.get_or_create_variant(db, product.id, "Negro", "M")


def counts(db):
    return (
        db.scalar(select(func.count()).select_from(models.Sale)),
        db.scalar(select(func.count()).select_from(models.SaleItem)),
        db.scalar(select(func.count()).select_from(models.StockEntry)),
    )


def sell(db, user, variant, qty, price=100000):
    return inv.create_sale(
        db, user.id, "Cliente", "efectivo", "",
        [{"variant_id": variant.id, "qty": qty, "unit_price": price}],
    )


def test_get_or_create_variant_is_idempotent(db, product):
    a = inv.get_or_create_variant(db, product.id, "Negro", "M")
    b = inv.get_or_create_variant(db, product.id, "Negro", "M")
    c = inv.get_or_create_variant(db, product.id, "Negro", "L")
    assert a.id == b.id
    assert c.id != a.id
    assert db.scalar(select(func.count()).select_from(models.Variant)) == 2


def test_stock_starts_at_zero(db, variant):
    assert inv.stock_of(db, variant.id) == 0


def test_add_stock_ingreso(db, variant, user):
    inv.add_stock(db, variant.id, 5, 40000, user.id, "lote 1")
    inv.add_stock(db, variant.id, 3, None, user.id, "")
    assert inv.stock_of(db, variant.id) == 8
    e = db.scalars(select(models.StockEntry).order_by(models.StockEntry.id)).first()
    assert (e.qty, e.unit_cost, e.kind, e.user_id, e.note) == (5, 40000, "ingreso", user.id, "lote 1")


@pytest.mark.parametrize("qty", [0, -1])
def test_ingreso_requires_positive_qty(db, variant, user, qty):
    with pytest.raises(ValueError):
        inv.add_stock(db, variant.id, qty, 1000, user.id, "x")
    assert inv.stock_of(db, variant.id) == 0
    assert counts(db)[2] == 0


def test_adjustment_negative_needs_note(db, variant, user):
    inv.add_stock(db, variant.id, 5, 1000, user.id, "")
    with pytest.raises(ValueError):
        inv.add_stock(db, variant.id, -2, None, user.id, "  ", kind="ajuste")
    assert inv.stock_of(db, variant.id) == 5


def test_adjustment_negative_ok(db, variant, user):
    inv.add_stock(db, variant.id, 5, 1000, user.id, "")
    inv.add_stock(db, variant.id, -2, None, user.id, "roto", kind="ajuste")
    assert inv.stock_of(db, variant.id) == 3


def test_adjustment_cannot_make_stock_negative(db, variant, user):
    inv.add_stock(db, variant.id, 2, 1000, user.id, "")
    with pytest.raises(ValueError):
        inv.add_stock(db, variant.id, -3, None, user.id, "perdido", kind="ajuste")
    assert inv.stock_of(db, variant.id) == 2
    assert counts(db)[2] == 1


def test_adjustment_cannot_exceed_stock_after_sales(db, variant, user):
    inv.add_stock(db, variant.id, 5, 1000, user.id, "")
    sell(db, user, variant, 4)
    with pytest.raises(ValueError):
        inv.add_stock(db, variant.id, -2, None, user.id, "perdido", kind="ajuste")
    assert inv.stock_of(db, variant.id) == 1


def test_adjustment_zero_rejected(db, variant, user):
    with pytest.raises(ValueError):
        inv.add_stock(db, variant.id, 0, None, user.id, "n", kind="ajuste")


def test_unknown_kind_rejected(db, variant, user):
    with pytest.raises(ValueError):
        inv.add_stock(db, variant.id, 1, None, user.id, "n", kind="otro")


def test_sale_decrements_stock_and_snapshots(db, variant, user):
    inv.add_stock(db, variant.id, 10, 40000, user.id, "")
    sale = sell(db, user, variant, 3, 100000)
    assert inv.stock_of(db, variant.id) == 7
    assert sale.status == "completada"
    assert sale.user_id == user.id
    assert (sale.customer, sale.payment_method) == ("Cliente", "efectivo")
    [item] = sale.items
    assert (item.qty, item.unit_price, item.list_price, item.unit_cost) == (3, 100000, 100000, 40000)


def test_promo_price_stored_as_given(db, variant, user):
    inv.add_stock(db, variant.id, 2, 40000, user.id, "")
    sale = sell(db, user, variant, 1, 80000)
    [item] = sale.items
    assert item.unit_price == 80000
    assert item.list_price == 100000


def test_list_price_snapshot_survives_price_change(db, product, variant, user):
    inv.add_stock(db, variant.id, 2, 40000, user.id, "")
    sale = sell(db, user, variant, 1)
    product.precio_lista = 150000
    db.commit()
    db.refresh(sale)
    assert sale.items[0].list_price == 100000


def test_weighted_average_cost_mixed_entries(db, variant, user):
    inv.add_stock(db, variant.id, 2, 10000, user.id, "")
    inv.add_stock(db, variant.id, 3, 20000, user.id, "")
    inv.add_stock(db, variant.id, 5, None, user.id, "sin costo")
    # adjustment (negative) must not influence the average
    inv.add_stock(db, variant.id, -1, None, user.id, "roto", kind="ajuste")
    sale = sell(db, user, variant, 1)
    # (2*10000 + 3*20000) / 5 = 16000
    assert sale.items[0].unit_cost == 16000


def test_weighted_average_cost_rounds_to_int(db, variant, user):
    inv.add_stock(db, variant.id, 1, 10000, user.id, "")
    inv.add_stock(db, variant.id, 2, 10001, user.id, "")
    sale = sell(db, user, variant, 1)
    assert sale.items[0].unit_cost == 10001
    assert isinstance(sale.items[0].unit_cost, int)


def test_cost_none_when_no_costed_entries(db, variant, user):
    inv.add_stock(db, variant.id, 2, None, user.id, "")
    sale = sell(db, user, variant, 1)
    assert sale.items[0].unit_cost is None


def test_oversell_rejected_and_nothing_written(db, variant, user):
    inv.add_stock(db, variant.id, 2, 40000, user.id, "")
    before = counts(db)
    with pytest.raises(inv.InsufficientStock) as ei:
        sell(db, user, variant, 3)
    assert ei.value.variant_id == variant.id
    assert ei.value.requested == 3
    assert ei.value.available == 2
    assert counts(db) == before
    assert inv.stock_of(db, variant.id) == 2


def test_oversell_in_second_item_writes_nothing(db, product, user):
    v1 = inv.get_or_create_variant(db, product.id, "Negro", "M")
    v2 = inv.get_or_create_variant(db, product.id, "Negro", "L")
    inv.add_stock(db, v1.id, 5, 1000, user.id, "")
    inv.add_stock(db, v2.id, 1, 1000, user.id, "")
    before = counts(db)
    with pytest.raises(inv.InsufficientStock):
        inv.create_sale(db, user.id, "C", "efectivo", "", [
            {"variant_id": v1.id, "qty": 2, "unit_price": 1000},
            {"variant_id": v2.id, "qty": 2, "unit_price": 1000},
        ])
    assert counts(db) == before
    assert inv.stock_of(db, v1.id) == 5
    assert inv.stock_of(db, v2.id) == 1


def test_same_variant_twice_counts_combined(db, variant, user):
    inv.add_stock(db, variant.id, 3, 1000, user.id, "")
    before = counts(db)
    with pytest.raises(inv.InsufficientStock):
        inv.create_sale(db, user.id, "C", "efectivo", "", [
            {"variant_id": variant.id, "qty": 2, "unit_price": 1000},
            {"variant_id": variant.id, "qty": 2, "unit_price": 1000},
        ])
    assert counts(db) == before


@pytest.mark.parametrize("qty,price", [(0, 1000), (-1, 1000), (1, -5)])
def test_invalid_item_rejected(db, variant, user, qty, price):
    inv.add_stock(db, variant.id, 5, 1000, user.id, "")
    before = counts(db)
    with pytest.raises(ValueError):
        sell(db, user, variant, qty, price)
    assert counts(db) == before
    assert inv.stock_of(db, variant.id) == 5


def test_empty_sale_rejected(db, user):
    with pytest.raises(ValueError):
        inv.create_sale(db, user.id, "C", "efectivo", "", [])
    assert counts(db) == (0, 0, 0)


def test_zero_price_allowed(db, variant, user):
    inv.add_stock(db, variant.id, 1, 1000, user.id, "")
    sale = sell(db, user, variant, 1, 0)
    assert sale.items[0].unit_price == 0


def test_void_restores_stock_and_audits(db, variant, user):
    inv.add_stock(db, variant.id, 5, 1000, user.id, "")
    sale = sell(db, user, variant, 3)
    assert inv.stock_of(db, variant.id) == 2
    voided = inv.void_sale(db, sale.id, user.id)
    assert voided.status == "anulada"
    assert voided.voided_by == user.id
    assert voided.voided_at is not None
    assert inv.stock_of(db, variant.id) == 5
    logs = db.scalars(select(models.AuditLog)).all()
    assert len(logs) == 1
    assert logs[0].user_id == user.id
    assert logs[0].action == "void_sale"
    assert str(sale.id) in logs[0].detail


def test_double_void_raises_and_does_not_audit_again(db, variant, user):
    inv.add_stock(db, variant.id, 5, 1000, user.id, "")
    sale = sell(db, user, variant, 3)
    inv.void_sale(db, sale.id, user.id)
    with pytest.raises(inv.SaleAlreadyVoided):
        inv.void_sale(db, sale.id, user.id)
    assert inv.stock_of(db, variant.id) == 5
    assert len(db.scalars(select(models.AuditLog)).all()) == 1


def test_void_unknown_sale(db, user):
    with pytest.raises(LookupError):
        inv.void_sale(db, 999, user.id)
