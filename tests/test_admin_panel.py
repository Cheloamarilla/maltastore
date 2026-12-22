"""T6: stats service + GET /admin/panel. Expected numbers are computed by hand (see the scenario comment)."""
from datetime import date, datetime, timezone

import pytest

from app import models
from app.services import inventory, stats
from tests.helpers import seed_product, variant_of

TODAY = date(2025, 6, 15)  # a Sunday


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(stats, "local_today", lambda: TODAY)


def utc(day, hour, minute=0):
    return datetime(2025, 6, day, hour, minute, tzinfo=timezone.utc)


def add_sale(db, seller, when, items, method="Efectivo", status="completada"):
    sale = models.Sale(user_id=seller.id, created_at=when, payment_method=method, status=status)
    for variant, qty, price, lst, cost in items:
        sale.items.append(models.SaleItem(variant_id=variant.id, qty=qty, unit_price=price, list_price=lst,
                                          unit_cost=cost))
    db.add(sale)
    db.commit()
    return sale


# Scenario, period 2025-06-10 .. 2025-06-12 (local UTC-3 days). A = Nike Remera (list 100.000), B = Adidas Buzo (200.000)
#  out  06-09 23:59 local: A x4 100000/100000 cost 60000 (ana)
#  S2   06-10 00:00 local: A x2 @100000 list 100000 cost 60000 (ana, Efectivo)           at list
#  S3   06-11 12:00 local: B x1 @150000/200000 cost 120000 + A x1 @80000/100000 cost 60000 (bea, Transferencia) promo
#  S4   06-12 11:00 local: A x1 @120000/100000 cost 60000 (ana, Tarjeta)                above list
#  S5   06-12 17:00 local: B x3 @200000/200000 no cost (bea, Efectivo)                 uncosted
#  S6   06-11 voided: A x5 @50000                                                       excluded
#  S7   06-12 23:59 local: A x1 @100000/100000 cost 60000 (ana, Efectivo)
#  out  06-13 00:00 local: A x10 @100000/100000 cost 60000 (ana)
@pytest.fixture()
def scenario(db, make_user):
    ana, bea = make_user("ana2", "vendedor"), make_user("bea", "admin")
    a = seed_product(db, ana, "Nike", "Remera", 100000, colors={"NEGRO": None}, stock={("NEGRO", "M"): 50}, cost=60000)
    b = seed_product(db, ana, "Adidas", "Buzo", 200000, colors={"NEGRO": None}, stock={("NEGRO", "M"): 50})
    va, vb = variant_of(db, a, "NEGRO", "M"), variant_of(db, b, "NEGRO", "M")
    add_sale(db, ana, utc(10, 2, 59), [(va, 4, 100000, 100000, 60000)])
    add_sale(db, ana, utc(10, 3, 0), [(va, 2, 100000, 100000, 60000)])
    add_sale(db, bea, utc(11, 15), [(vb, 1, 150000, 200000, 120000), (va, 1, 80000, 100000, 60000)], "Transferencia")
    add_sale(db, ana, utc(12, 14), [(va, 1, 120000, 100000, 60000)], "Tarjeta")
    add_sale(db, bea, utc(12, 20), [(vb, 3, 200000, 200000, None)])
    add_sale(db, ana, utc(11, 16), [(va, 5, 50000, 100000, 60000)], status="anulada")
    add_sale(db, ana, utc(13, 2, 59), [(va, 1, 100000, 100000, 60000)])
    add_sale(db, ana, utc(13, 3, 0), [(va, 10, 100000, 100000, 60000)])
    return ana, bea


def period():
    return stats.resolve_period("30d", "2025-06-10", "2025-06-12", TODAY)


def test_totals_exact(db, scenario):
    d = stats.dashboard(db, period())
    s = d["sales"]
    assert (s["ventas"], s["unidades"], s["ingresos"], s["ticket"]) == (5, 9, 1_250_000, 250_000)
    assert (s["lista"], s["diferencia"], s["promo_given"], s["sobreprecio"]) == (1_300_000, 50_000, 70_000, 20_000)
    assert s["descuento_pct"] == pytest.approx(50_000 / 1_300_000 * 100)
    assert (s["promo_sales"], s["promo_sales_pct"]) == (1, pytest.approx(20.0))


def test_profit_exact(db, scenario):
    p = stats.dashboard(db, period())["profit"]
    assert (p["costed_units"], p["costed_revenue"]) == (6, 650_000)
    assert (p["real"], p["estimated"], p["impact"]) == (230_000, 280_000, 50_000)
    assert p["margin_pct"] == pytest.approx(230_000 / 650_000 * 100)
    assert (p["avg_real"], p["avg_list"], p["avg_diff"]) == (38_333, 46_667, 8_334)
    assert (p["uncosted_units"], p["uncosted_revenue"]) == (3, 600_000)


def test_rankings_exact(db, scenario):
    d = stats.dashboard(db, period())
    assert [(m["name"], m["unidades"], m["ingresos"], m["ganancia"]) for m in d["models"]] == [
        ("Nike Remera", 5, 500_000, 200_000), ("Adidas Buzo", 4, 750_000, 30_000)]
    assert [(r["name"], r["ventas"], r["unidades"], r["ingresos"]) for r in d["sellers"]] == [
        ("bea", 2, 5, 830_000), ("ana2", 3, 4, 420_000)]
    assert d["sellers"][0]["descuento_pct"] == pytest.approx(70_000 / 900_000 * 100)
    assert d["sellers"][1]["descuento_pct"] == pytest.approx(-20_000 / 400_000 * 100)
    assert [(r["name"], r["ventas"], r["ingresos"]) for r in d["payments"]] == [
        ("Efectivo", 3, 900_000), ("Transferencia", 1, 230_000), ("Tarjeta", 1, 120_000)]


def test_daily_series_boundaries(db, scenario):
    d = stats.dashboard(db, period())
    assert [(r["day"], r["ingresos"]) for r in d["daily"]] == [
        (date(2025, 6, 10), 200_000), (date(2025, 6, 11), 230_000), (date(2025, 6, 12), 820_000)]
    wide = stats.dashboard(db, stats.resolve_period("30d", "2025-06-09", "2025-06-14", TODAY))["daily"]
    assert [(r["day"].day, r["ingresos"]) for r in wide] == [
        (9, 400_000), (10, 200_000), (11, 230_000), (12, 820_000), (13, 1_000_000), (14, 0)]


def test_daily_series_zero_days_and_cap(db, scenario):
    d = stats.dashboard(db, stats.resolve_period("todo", "", "", TODAY))
    assert d["daily"][-1]["day"] == TODAY and d["daily"][-1]["ingresos"] == 0
    assert d["daily"][0]["day"] == date(2025, 6, 9)
    long = stats.dashboard(db, stats.resolve_period("30d", "2024-01-01", "2025-06-15", TODAY))["daily"]
    assert len(long) == 62 and long[-1]["day"] == TODAY and long[0]["day"] == date(2025, 4, 15)


def test_voided_excluded_everywhere(db, scenario):
    d = stats.dashboard(db, stats.resolve_period("todo", "", "", TODAY))
    assert d["sales"]["ventas"] == 7 and d["sales"]["unidades"] == 23  # 9 + 4 + 10, the 5 voided units are out
    assert d["sales"]["ingresos"] == 2_650_000


def test_weighted_average_cost_snapshot(db, make_user):
    u = make_user("w", "admin")
    p = seed_product(db, u, "Puma", "Short", 100000, colors={"X": None})
    v = inventory.get_or_create_variant(db, p.id, "X", "M")
    inventory.add_stock(db, v.id, 2, 50000, u.id, "")
    inventory.add_stock(db, v.id, 2, 70000, u.id, "")
    inventory.add_stock(db, v.id, 4, None, u.id, "")
    inventory.create_sale(db, u.id, "", "Efectivo", "", [{"variant_id": v.id, "qty": 1, "unit_price": 90000}])
    d = stats.dashboard(db, stats.resolve_period("todo", "", "", date.today()))
    assert d["profit"]["real"] == 30_000 and d["profit"]["estimated"] == 40_000 and d["profit"]["impact"] == 10_000


def test_stock_exact(db, make_user):
    u = make_user("s", "admin")
    p1 = seed_product(db, u, "Nike", "Remera", 100000, colors={"X": None})
    vm = inventory.get_or_create_variant(db, p1.id, "X", "M")
    inventory.add_stock(db, vm.id, 2, 50000, u.id, "")
    inventory.add_stock(db, vm.id, 1, None, u.id, "")  # M: 3 units, avg cost 50000 (costed entries only)
    vl = inventory.get_or_create_variant(db, p1.id, "X", "L")
    inventory.add_stock(db, vl.id, 1, 70000, u.id, "")  # L: 1 unit
    vs = inventory.get_or_create_variant(db, p1.id, "X", "S")
    inventory.add_stock(db, vs.id, 2, 10000, u.id, "")
    inventory.create_sale(db, u.id, "", "Efectivo", "", [{"variant_id": vs.id, "qty": 2, "unit_price": 1}])  # S: 0
    vt = inventory.get_or_create_variant(db, p1.id, "X", "XL")
    inventory.add_stock(db, vt.id, 2, None, u.id, "")  # XL: 2 units, no cost
    sale = inventory.create_sale(db, u.id, "", "Efectivo", "", [{"variant_id": vm.id, "qty": 1, "unit_price": 1}])
    inventory.void_sale(db, sale.id, u.id)  # voided: M keeps 3
    p3 = seed_product(db, u, "Puma", "Short", 80000, colors={"X": None})
    vu = inventory.get_or_create_variant(db, p3.id, "X", "M")
    inventory.add_stock(db, vu.id, 1, 1, u.id, "")
    inventory.create_sale(db, u.id, "", "Efectivo", "", [{"variant_id": vu.id, "qty": 1, "unit_price": 1}])  # sold out
    p2 = seed_product(db, u, "Hidden", "Gorra", 999999, published=False, colors={"X": None}, stock={("X", "M"): 5},
                      cost=1)
    st = stats.dashboard(db, stats.resolve_period("todo", "", "", date.today()))["stock"]
    assert st["unidades"] == 6 and st["valor_lista"] == 600_000
    assert st["valor_costo"] == 3 * 50_000 + 70_000 and st["sin_costo_unidades"] == 2
    assert st["variantes_agotadas"] == 2 and st["modelos_agotados"] == 1
    assert [(r["label"], r["stock"]) for r in st["bajo"]] == [("Nike Remera · X · L", 1)]
    assert p2 is not None


def test_low_stock_limited_to_ten(db, make_user):
    u = make_user("s", "admin")
    seed_product(db, u, "Nike", "Remera", 1000, colors={"X": None}, stock={("X", str(i)): 1 for i in range(12)})
    st = stats.dashboard(db, stats.resolve_period("todo", "", "", date.today()))["stock"]
    assert len(st["bajo"]) == 10


def test_empty_database(db):
    d = stats.dashboard(db, stats.resolve_period("30d", "", "", TODAY))
    assert d["sales"]["ventas"] == 0 and d["sales"]["ticket"] == 0 and d["sales"]["descuento_pct"] is None
    assert d["profit"]["margin_pct"] is None and d["profit"]["avg_real"] == 0
    assert d["models"] == d["sellers"] == d["payments"] == [] and d["stock"]["unidades"] == 0


@pytest.mark.parametrize("key,start,end", [
    ("7d", date(2025, 6, 9), TODAY), ("30d", date(2025, 5, 17), TODAY), ("mes", date(2025, 6, 1), TODAY),
    ("todo", None, None), ("raro", date(2025, 5, 17), TODAY)])
def test_period_resolution(key, start, end):
    pr = stats.resolve_period(key, "", "", TODAY)
    assert (pr.start, pr.end) == (start, end)


def test_period_override_and_errors():
    pr = stats.resolve_period("7d", "2025-01-02", "", TODAY)
    assert (pr.start, pr.end) == (date(2025, 1, 2), TODAY)
    pr = stats.resolve_period("7d", "", "2025-02-03", TODAY)
    assert (pr.start, pr.end) == (None, date(2025, 2, 3))
    for bad in [("31/12/2025", ""), ("", "nope"), ("2025-13-01", ""), ("2025-06-12", "2025-06-01")]:
        with pytest.raises(stats.PeriodError):
            stats.resolve_period("7d", *bad, TODAY)


def test_formatters():
    assert stats.fmt_pct(12.5) == "12,5%" and stats.fmt_pct(None) == "—" and stats.fmt_pct(-5) == "-5,0%"
    assert stats.fmt_pct(3.846) == "3,8%"
    assert stats.fmt_gs(1234000) == "Gs. 1.234.000" and stats.fmt_gs(0) == "Gs. 0"


# ------------------------------------------------------------------ HTTP
def test_panel_access(client, make_user, login):
    assert client.get("/admin/panel").headers["location"] == "/admin/login?next=/admin/panel"
    make_user("sell", "vendedor")
    login("sell")
    r = client.get("/admin/panel")
    assert r.status_code == 403
    assert "Ganancia" not in r.text and "Margen" not in r.text


def test_panel_renders_numbers(client, scenario, login):
    login("bea")
    r = client.get("/admin/panel?desde=2025-06-10&hasta=2025-06-12")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    for text in ("Gs. 1.250.000", "Gs. 250.000", "Gs. 1.300.000", "Gs. 230.000", "Gs. 280.000", "Gs. 70.000",
                 "Gs. 20.000", "Gs. 50.000", "35,4%", "3,8%", "20,0%", "Gs. 38.333", "Gs. 46.667", "Gs. 8.334",
                 "sin costo", "Cómo se calcula", "Precio de lista vs. realidad", "Nike Remera", "Efectivo"):
        assert text in r.text, text
    assert 'role="img"' in r.text and "<table" in r.text and "<svg" in r.text
    assert 'href="/admin/panel"' in r.text and "próximamente" not in r.text


def test_panel_period_default_and_selected(client, scenario, login):
    login("bea")
    r = client.get("/admin/panel")
    assert r.status_code == 200 and 'aria-current="true"' in r.text
    for key in ("7d", "30d", "mes", "todo"):
        assert client.get(f"/admin/panel?periodo={key}").status_code == 200
    assert "Gs. 2.650.000" in client.get("/admin/panel?periodo=todo").text


def test_panel_invalid_dates_400(client, make_user, login):
    make_user("boss", "admin")
    login("boss")
    for q in ("desde=2025-99-01", "hasta=ayer", "desde=2025-06-12&hasta=2025-06-01"):
        r = client.get(f"/admin/panel?{q}")
        assert r.status_code == 400 and "fecha" in r.text.lower()


def test_panel_empty_state(client, make_user, login):
    make_user("boss", "admin")
    login("boss")
    r = client.get("/admin/panel")
    assert r.status_code == 200 and "Todavía no hay ventas en este período" in r.text
    assert "Gs. 0" in r.text


def test_panel_escapes_names(client, db, make_user, login):
    evil = '<script>alert(1)</script>'
    seller = make_user("x<b>y", "vendedor")
    admin = make_user("boss", "admin")
    p = seed_product(db, admin, evil, "Remera", 100000, colors={"X": None}, stock={("X", "M"): 5}, cost=1000)
    inventory.create_sale(db, seller.id, "", "Efectivo", "", [{"variant_id": variant_of(db, p, "X", "M").id,
                                                             "qty": 1, "unit_price": 100000}])
    login("boss")
    r = client.get("/admin/panel?periodo=todo")
    assert evil not in r.text and "&lt;script&gt;" in r.text and "x<b>y" not in r.text and "x&lt;b&gt;y" in r.text


def test_home_links_to_panel_for_admin_only(client, make_user, login):
    make_user("boss", "admin")
    login("boss")
    assert 'href="/admin/panel"' in client.get("/admin").text
