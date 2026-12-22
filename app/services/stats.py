"""Dashboard statistics (admin only). Pure functions over a Session; everything is aggregated in SQL.

Voided sales ('anulada') never count. Money is int Gs. Days use the fixed UTC-3 offset of services.sales.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import case, distinct, func, select
from sqlalchemy.orm import Session

from app.models import Product, Sale, SaleItem, StockEntry, User, Variant
from app.services.sales import LOCAL_TZ, _day_start_utc, gs, parse_date, to_local, variant_label

TOP_N = 5
LOW_STOCK_LIMIT = 10
MAX_CHART_DAYS = 62
PERIODS = {"7d": "Últimos 7 días", "30d": "Últimos 30 días", "mes": "Este mes", "todo": "Todo el historial"}
DEFAULT_PERIOD = "30d"


class PeriodError(ValueError):
    """Invalid desde/hasta; the message is user-facing Spanish."""


@dataclass(frozen=True)
class Period:
    key: str  # one of PERIODS, or "rango" when desde/hasta override it
    start: date | None  # inclusive local day, None = unbounded
    end: date | None  # inclusive local day, None = unbounded
    label: str


def local_today() -> date:
    return datetime.now(timezone.utc).astimezone(LOCAL_TZ).date()


def fmt_gs(value: int | None) -> str:
    return f"Gs. {gs(value)}"


def fmt_pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}".replace(".", ",") + "%"


def resolve_period(periodo: str, desde: str, hasta: str, today: date) -> Period:
    desde, hasta = (desde or "").strip(), (hasta or "").strip()
    start = end = None
    if desde:
        start = parse_date(desde)
        if start is None:
            raise PeriodError("La fecha «desde» no es válida: usá el formato AAAA-MM-DD")
    if hasta:
        end = parse_date(hasta)
        if end is None:
            raise PeriodError("La fecha «hasta» no es válida: usá el formato AAAA-MM-DD")
    if start and end and start > end:
        raise PeriodError("La fecha «desde» no puede ser posterior a «hasta»")
    if start or end:
        end = end or today  # start given alone: up to today (hasta alone stays unbounded below)
        label = f"{start.strftime('%d/%m/%Y') if start else 'el inicio'} al {end.strftime('%d/%m/%Y') if end else 'hoy'}"
        return Period("rango", start, end, label)
    key = periodo if periodo in PERIODS else DEFAULT_PERIOD
    if key == "todo":
        return Period(key, None, None, PERIODS[key])
    first = {"7d": today - timedelta(days=6), "30d": today - timedelta(days=29), "mes": today.replace(day=1)}[key]
    return Period(key, first, today, PERIODS[key])


def _div(num: int, den: int) -> float | None:
    return num / den * 100 if den else None


def _avg(num: int, den: int) -> int:
    return round(num / den) if den else 0


def _sales_filter(db: Session, period: Period) -> list:
    conds = [Sale.status != "anulada"]
    if period.start:
        conds.append(Sale.created_at >= _day_start_utc(db, period.start))
    if period.end:
        conds.append(Sale.created_at < _day_start_utc(db, period.end + timedelta(days=1)))
    return conds


def _sum(expr):
    return func.coalesce(func.sum(expr), 0)


def _revenue():
    return SaleItem.unit_price * SaleItem.qty


def _totals(db: Session, conds: list) -> dict:
    price, lst, cost, qty = SaleItem.unit_price, SaleItem.list_price, SaleItem.unit_cost, SaleItem.qty
    costed = cost.is_not(None)
    row = db.execute(
        select(
            func.count(distinct(SaleItem.sale_id)), _sum(qty), _sum(price * qty), _sum(lst * qty),
            _sum(case((lst > price, (lst - price) * qty), else_=0)),
            _sum(case((price > lst, (price - lst) * qty), else_=0)),
            func.count(distinct(case((price < lst, SaleItem.sale_id)))),
            _sum(case((costed, qty), else_=0)), _sum(case((costed, price * qty), else_=0)),
            _sum(case((costed, (price - cost) * qty), else_=0)), _sum(case((costed, (lst - cost) * qty), else_=0)),
        ).join(Sale, Sale.id == SaleItem.sale_id).where(*conds)
    ).one()
    ventas, unidades, ingresos, lista, promo, sobre, promo_sales, c_units, c_rev, real, estimated = map(int, row)
    avg_real, avg_list = _avg(real, c_units), _avg(estimated, c_units)
    return {
        "sales": {
            "ventas": ventas, "unidades": unidades, "ingresos": ingresos, "ticket": _avg(ingresos, ventas),
            "lista": lista, "diferencia": lista - ingresos, "descuento_pct": _div(lista - ingresos, lista),
            "promo_given": promo, "sobreprecio": sobre, "promo_sales": promo_sales,
            "promo_sales_pct": _div(promo_sales, ventas),
        },
        "profit": {
            "costed_units": c_units, "costed_revenue": c_rev, "real": real, "margin_pct": _div(real, c_rev),
            "estimated": estimated, "impact": estimated - real, "avg_real": avg_real, "avg_list": avg_list,
            "avg_diff": avg_list - avg_real, "uncosted_units": unidades - c_units,
            "uncosted_revenue": ingresos - c_rev,
        },
    }


def _models(db: Session, conds: list) -> list[dict]:
    costed = SaleItem.unit_cost.is_not(None)
    profit = _sum(case((costed, (SaleItem.unit_price - SaleItem.unit_cost) * SaleItem.qty), else_=0))
    units, revenue = _sum(SaleItem.qty), _sum(_revenue())
    rows = db.execute(
        select(Product.marca, Product.prenda, units, revenue, profit)
        .select_from(SaleItem).join(Sale, Sale.id == SaleItem.sale_id)
        .join(Variant, Variant.id == SaleItem.variant_id).join(Product, Product.id == Variant.product_id)
        .where(*conds).group_by(Product.id, Product.marca, Product.prenda)
        .order_by(units.desc(), revenue.desc(), Product.marca, Product.prenda).limit(TOP_N)
    ).all()
    return [{"name": f"{m} {p}", "unidades": int(u), "ingresos": int(r), "ganancia": int(g)} for m, p, u, r, g in rows]


def _sellers(db: Session, conds: list) -> list[dict]:
    revenue, listed = _sum(_revenue()), _sum(SaleItem.list_price * SaleItem.qty)
    rows = db.execute(
        select(User.username, func.count(distinct(Sale.id)), _sum(SaleItem.qty), revenue, listed)
        .select_from(SaleItem).join(Sale, Sale.id == SaleItem.sale_id).join(User, User.id == Sale.user_id)
        .where(*conds).group_by(User.id, User.username).order_by(revenue.desc(), User.username).limit(TOP_N)
    ).all()
    return [{"name": n, "ventas": int(v), "unidades": int(u), "ingresos": int(r), "descuento_pct": _div(int(li) - int(r), int(li))}
            for n, v, u, r, li in rows]


def _payments(db: Session, conds: list) -> list[dict]:
    revenue = _sum(_revenue())
    rows = db.execute(
        select(Sale.payment_method, func.count(distinct(Sale.id)), revenue)
        .select_from(SaleItem).join(Sale, Sale.id == SaleItem.sale_id)
        .where(*conds).group_by(Sale.payment_method).order_by(revenue.desc(), Sale.payment_method).limit(TOP_N)
    ).all()
    return [{"name": n or "Sin especificar", "ventas": int(v), "ingresos": int(r)} for n, v, r in rows]


def _local_day_expr(db: Session):
    if db.get_bind().dialect.name == "sqlite":
        return func.strftime("%Y-%m-%d", Sale.created_at, "-3 hours")
    return func.date(func.timezone("Etc/GMT+3", Sale.created_at))  # Etc/GMT+3 is UTC-3


def _daily(db: Session, period: Period, conds: list) -> list[dict]:
    end = period.end or local_today()
    start = period.start
    if start is None:
        first = db.scalar(select(func.min(Sale.created_at)).where(Sale.status != "anulada"))
        if first is None:
            return []
        start = to_local(first).date()
    end = max(end, start)
    start = max(start, end - timedelta(days=MAX_CHART_DAYS - 1))
    window = [Sale.status != "anulada", Sale.created_at >= _day_start_utc(db, start),
              Sale.created_at < _day_start_utc(db, end + timedelta(days=1))]
    day = _local_day_expr(db)
    totals = {date.fromisoformat(str(d)): int(r) for d, r in db.execute(
        select(day, _sum(_revenue())).select_from(SaleItem).join(Sale, Sale.id == SaleItem.sale_id)
        .where(*window).group_by(day))}
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    top = max(totals.values(), default=0)
    return [{"day": d, "ingresos": totals.get(d, 0),
             "h": (max(2, round(totals[d] * 100 / top)) if totals.get(d, 0) > 0 else 0)} for d in days]


def _stock(db: Session) -> dict:
    qty_in = (select(func.coalesce(func.sum(StockEntry.qty), 0)).where(StockEntry.variant_id == Variant.id)
              .correlate(Variant).scalar_subquery())
    sold = (select(func.coalesce(func.sum(SaleItem.qty), 0)).join(Sale, Sale.id == SaleItem.sale_id)
            .where(SaleItem.variant_id == Variant.id, Sale.status != "anulada").correlate(Variant).scalar_subquery())
    costed = [StockEntry.unit_cost.is_not(None), StockEntry.qty > 0]
    cost_qty = (select(func.sum(StockEntry.qty)).where(StockEntry.variant_id == Variant.id, *costed)
                .correlate(Variant).scalar_subquery())
    cost_total = (select(func.sum(StockEntry.qty * StockEntry.unit_cost))
                  .where(StockEntry.variant_id == Variant.id, *costed).correlate(Variant).scalar_subquery())
    rows = db.execute(
        select(Variant, Product, (qty_in - sold).label("stock"), cost_qty, cost_total)
        .join(Product, Product.id == Variant.product_id).where(Product.published.is_(True))
    ).all()
    out = {"unidades": 0, "valor_lista": 0, "valor_costo": 0, "sin_costo_unidades": 0, "variantes_agotadas": 0}
    per_product: dict[int, int] = {}
    low = []
    for variant, product, stock, c_qty, c_total in rows:
        stock = int(stock)
        per_product[product.id] = per_product.get(product.id, 0) + max(stock, 0)
        if stock <= 0:
            out["variantes_agotadas"] += 1
            continue
        out["unidades"] += stock
        out["valor_lista"] += stock * product.precio_lista
        if c_qty:
            out["valor_costo"] += stock * round(int(c_total) / int(c_qty))
        else:
            out["sin_costo_unidades"] += stock
        if stock == 1:
            low.append({"label": variant_label(variant, product), "stock": stock})
    out["modelos_agotados"] = sum(1 for total in per_product.values() if total == 0)
    out["bajo"] = sorted(low, key=lambda r: r["label"])[:LOW_STOCK_LIMIT]
    out["bajo_total"] = len(low)
    return out


def dashboard(db: Session, period: Period) -> dict:
    conds = _sales_filter(db, period)
    data = _totals(db, conds)
    data.update(period=period, models=_models(db, conds), sellers=_sellers(db, conds),
                payments=_payments(db, conds), daily=_daily(db, period, conds), stock=_stock(db))
    return data
