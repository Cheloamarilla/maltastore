"""Read-side helpers and form validation for the sales pages. Writes go through services.inventory."""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Product, Receipt, Sale, SaleItem, User, Variant
from app.services import stock as stock_svc

PAYMENT_METHODS = ["Efectivo", "Transferencia", "Tarjeta", "QR", "Otro"]
PAGE_SIZE = 25
MAX_ROWS = 30
MAX_PRICE = 1_000_000_000
MAX_QTY = 1000
MAX_CUSTOMER = 128
MAX_NOTE = 1000
MAX_RECEIPTS_PER_SALE = 10
MAX_RECEIPTS_PER_UPLOAD = 3
# Paraguay is on permanent UTC-3 (no DST since Oct 2024); dates are stored in UTC.
LOCAL_TZ = timezone(timedelta(hours=-3))


class SaleFormError(Exception):
    pass


def to_local(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(LOCAL_TZ)


def gs(value: int | None) -> str:
    return "{:,.0f}".format(value or 0).replace(",", ".")


def variant_label(variant: Variant, product: Product) -> str:
    return f"{product.marca} {product.prenda} · {variant.color} · {variant.talle}"


@dataclass
class Row:
    variant_id: str = ""
    qty: str = "1"
    price: str = ""


@dataclass
class SaleInput:
    customer: str = ""
    payment_method: str = ""
    note: str = ""
    rows: list[Row] = field(default_factory=lambda: [Row()])
    items: list[dict] = field(default_factory=list)  # validated, ready for create_sale
    error: str = ""  # first validation problem (Spanish), empty when valid


def _int(text: str, what: str) -> int:
    text = (text or "").strip()
    if not text.isascii() or not text.isdigit():
        raise SaleFormError(f"{what}: usá un número entero")
    return int(text)


def parse_sale_form(db: Session, customer: str, payment_method: str, note: str, variant_ids: list[str],
                    qtys: list[str], prices: list[str]) -> SaleInput:
    """Validate the raw form. Always returns the input (to re-render); `.error` is set when invalid."""
    data = SaleInput(customer=(customer or "").strip(), payment_method=(payment_method or "").strip(),
                     note=(note or "").strip())
    n = max(len(variant_ids), len(qtys), len(prices))
    pad = lambda xs: list(xs) + [""] * (n - len(xs))  # noqa: E731
    rows = [Row(v.strip(), q.strip(), p.strip()) for v, q, p in zip(pad(variant_ids), pad(qtys), pad(prices))]
    # fully blank trailing/extra rows are ignored
    rows = [r for r in rows if r.variant_id or r.price or (r.qty not in ("", "1"))] or rows[:1]
    data.rows = rows or [Row()]
    if len(data.customer) > MAX_CUSTOMER:
        return _fail(data, f"El cliente no puede superar {MAX_CUSTOMER} caracteres")
    if data.payment_method not in PAYMENT_METHODS:
        return _fail(data, "Elegí un medio de pago válido")
    if len(data.note) > MAX_NOTE:
        return _fail(data, f"La nota no puede superar {MAX_NOTE} caracteres")
    if len(rows) > MAX_ROWS:
        return _fail(data, f"Una venta admite hasta {MAX_ROWS} prendas")
    if not rows or not rows[0].variant_id:
        return _fail(data, "Elegí al menos una prenda")
    for i, row in enumerate(rows, 1):
        try:
            if not row.variant_id:
                raise SaleFormError("Elegí la prenda")
            vid = _int(row.variant_id, "Prenda")
            variant = db.get(Variant, vid) if vid < 2**62 else None
            if variant is None:
                raise SaleFormError("La prenda elegida no existe")
            qty = _int(row.qty, "Cantidad")
            if not 1 <= qty <= MAX_QTY:
                raise SaleFormError(f"La cantidad debe estar entre 1 y {MAX_QTY}")
            if row.price == "":
                price = db.get(Product, variant.product_id).precio_lista
            else:
                price = _int(row.price, "Precio")
            if price > MAX_PRICE:
                raise SaleFormError(f"El precio no puede superar Gs. {gs(MAX_PRICE)}")
        except SaleFormError as exc:
            return _fail(data, f"Fila {i}: {exc}")
        data.items.append({"variant_id": variant.id, "qty": qty, "unit_price": price})
    return data


def _fail(data: SaleInput, message: str) -> SaleInput:
    data.error = message
    return data


def sellable_variants(db: Session) -> list[dict]:
    """Variants of published products with their current stock, for the sale form select."""
    stock = stock_svc.stock_by_variant(db)
    rows = db.execute(
        select(Variant, Product).join(Product, Product.id == Variant.product_id)
        .where(Product.published.is_(True)).order_by(Product.marca, Product.prenda, Variant.color, Variant.talle)
    ).all()
    return [{"id": v.id, "label": variant_label(v, p), "stock": stock.get(v.id, 0), "list_price": p.precio_lista}
            for v, p in rows]


# ---------------------------------------------------------------- list / detail
def parse_date(text: str) -> date | None:
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def _day_start_utc(db: Session, day: date) -> datetime:
    """Local midnight as a UTC bound (naive on SQLite, which drops tzinfo on storage)."""
    bound = datetime.combine(day, time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
    return bound.replace(tzinfo=None) if db.get_bind().dialect.name == "sqlite" else bound


def list_sales(db: Session, user: User, desde: str, hasta: str, estado: str, q: str, vendedor: str,
               page: int) -> dict:
    stmt = select(Sale)
    start, end = parse_date(desde), parse_date(hasta)
    if start:
        stmt = stmt.where(Sale.created_at >= _day_start_utc(db, start))
    if end:
        stmt = stmt.where(Sale.created_at < _day_start_utc(db, end + timedelta(days=1)))
    if estado in ("completada", "anulada"):
        stmt = stmt.where(Sale.status == estado)
    else:
        estado = ""
    q = (q or "").strip()
    if q:
        stmt = stmt.where(func.lower(Sale.customer).contains(q.lower(), autoescape=True))
    if user.role != "admin":
        stmt = stmt.where(Sale.user_id == user.id)
        vendedor = ""
    elif vendedor.isascii() and vendedor.isdigit() and int(vendedor) < 2**62:
        stmt = stmt.where(Sale.user_id == int(vendedor))
    else:
        vendedor = ""
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(page, 1), pages)
    sales = db.scalars(stmt.order_by(Sale.id.desc()).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()
    ids = [s.id for s in sales]
    receipts = dict(db.execute(select(Receipt.sale_id, func.count()).where(Receipt.sale_id.in_(ids))
                               .group_by(Receipt.sale_id)).all()) if ids else {}
    names = {u.id: u.username for u in db.scalars(select(User))}
    labels = _variant_labels(db, {i.variant_id for s in sales for i in s.items})
    rows = [summarize(s, names, labels, receipts.get(s.id, 0), user.role == "admin") for s in sales]
    return {"rows": rows, "total": total, "page": page, "pages": pages, "estado": estado, "vendedor": vendedor,
            "sellers": list(names.items()) if user.role == "admin" else []}


def _variant_labels(db: Session, variant_ids: set[int]) -> dict[int, str]:
    if not variant_ids:
        return {}
    rows = db.execute(select(Variant, Product).join(Product, Product.id == Variant.product_id)
                      .where(Variant.id.in_(variant_ids))).all()
    return {v.id: variant_label(v, p) for v, p in rows}


def discount_text(items) -> str:
    listed = sum(i.list_price * i.qty for i in items)
    paid = sum(i.unit_price * i.qty for i in items)
    if listed > 0 and paid < listed:
        return f"Promo -{max(1, round((listed - paid) * 100 / listed))}%"
    return "A precio de lista"


def item_discount_pct(item: SaleItem) -> int:
    if item.list_price > 0 and item.unit_price < item.list_price:
        return max(1, round((item.list_price - item.unit_price) * 100 / item.list_price))
    return 0


def profit_of(items) -> int | None:
    """None ('sin costo') when any item lacks a cost."""
    if any(i.unit_cost is None for i in items):
        return None
    return sum((i.unit_price - i.unit_cost) * i.qty for i in items)


def summarize(sale: Sale, names: dict[int, str], labels: dict[int, str], receipts: int, is_admin: bool) -> dict:
    parts = [f"{i.qty}× {labels.get(i.variant_id, 'Prenda eliminada')}" for i in sale.items]
    summary = ", ".join(parts[:3]) + (f" y {len(parts) - 3} más" if len(parts) > 3 else "")
    return {
        "sale": sale, "seller": names.get(sale.user_id, "—"), "when": to_local(sale.created_at),
        "summary": summary, "total": sum(i.unit_price * i.qty for i in sale.items),
        "discount": discount_text(sale.items), "receipts": receipts,
        "profit": profit_of(sale.items) if is_admin else None, "uncosted": is_admin and profit_of(sale.items) is None,
    }


def sale_detail(db: Session, sale: Sale, is_admin: bool) -> dict:
    labels = _variant_labels(db, {i.variant_id for i in sale.items})
    items = []
    for i in sale.items:
        items.append({"item": i, "label": labels.get(i.variant_id, "Prenda eliminada"),
                      "subtotal": i.unit_price * i.qty, "discount_pct": item_discount_pct(i),
                      "profit": (i.unit_price - i.unit_cost) * i.qty if i.unit_cost is not None else None})
    receipts = db.scalars(select(Receipt).where(Receipt.sale_id == sale.id).order_by(Receipt.id)).all()
    seller = db.get(User, sale.user_id)
    return {"items": items, "receipts": receipts, "seller": seller.username if seller else "—",
            "when": to_local(sale.created_at), "voided_at": to_local(sale.voided_at),
            "total": sum(r["subtotal"] for r in items),
            "list_total": sum(r["item"].list_price * r["item"].qty for r in items),
            "discount": discount_text(sale.items), "profit": profit_of(sale.items) if is_admin else None,
            "uncosted": is_admin and profit_of(sale.items) is None}
