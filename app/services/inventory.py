"""Inventory and sales services. Pure functions over a SQLAlchemy Session.

Stock is never stored: stock(variant) = sum(StockEntry.qty) - sum(SaleItem.qty
of non-voided sales).
"""
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Product, Sale, SaleItem, StockEntry, Variant


class InsufficientStock(Exception):
    def __init__(self, variant_id: int, requested: int, available: int):
        self.variant_id = variant_id
        self.requested = requested
        self.available = available
        super().__init__(
            f"Insufficient stock for variant {variant_id}: requested {requested}, available {available}"
        )


class SaleAlreadyVoided(Exception):
    pass


def get_or_create_variant(db: Session, product_id: int, color: str, talle: str) -> Variant:
    variant = db.scalar(
        select(Variant).where(
            Variant.product_id == product_id, Variant.color == color, Variant.talle == talle
        )
    )
    if variant is None:
        variant = Variant(product_id=product_id, color=color, talle=talle)
        db.add(variant)
        db.commit()
    return variant


def stock_of(db: Session, variant_id: int) -> int:
    entered = db.scalar(
        select(func.coalesce(func.sum(StockEntry.qty), 0)).where(StockEntry.variant_id == variant_id)
    )
    sold = db.scalar(
        select(func.coalesce(func.sum(SaleItem.qty), 0))
        .join(Sale, Sale.id == SaleItem.sale_id)
        .where(SaleItem.variant_id == variant_id, Sale.status != "anulada")
    )
    return int(entered) - int(sold)


def _lock_variants(db: Session, variant_ids: list[int]) -> dict[int, Variant]:
    # Ordered by id to avoid deadlocks; FOR UPDATE is a no-op on SQLite.
    rows = db.scalars(
        select(Variant).where(Variant.id.in_(variant_ids)).order_by(Variant.id).with_for_update()
    ).all()
    return {v.id: v for v in rows}


def add_stock(
    db: Session,
    variant_id: int,
    qty: int,
    unit_cost: int | None,
    user_id: int,
    note: str,
    kind: str = "ingreso",
) -> StockEntry:
    if kind not in ("ingreso", "ajuste"):
        raise ValueError(f"Unknown stock entry kind: {kind}")
    if unit_cost is not None and unit_cost < 0:
        raise ValueError("unit_cost cannot be negative")
    if kind == "ingreso":
        if qty <= 0:
            raise ValueError("qty must be greater than 0 for an ingreso")
    elif qty == 0:
        raise ValueError("qty cannot be 0")
    try:
        if not _lock_variants(db, [variant_id]):
            raise LookupError(f"Variant {variant_id} not found")
        if kind == "ajuste" and qty < 0:
            if not (note or "").strip():
                raise ValueError("A note is required for a negative adjustment")
            if stock_of(db, variant_id) + qty < 0:
                raise ValueError("Adjustment would leave negative stock")
        entry = StockEntry(
            variant_id=variant_id, qty=qty, unit_cost=unit_cost,
            kind=kind, note=note or "", user_id=user_id,
        )
        db.add(entry)
        db.commit()
        return entry
    except Exception:
        db.rollback()
        raise


def _weighted_avg_cost(db: Session, variant_id: int) -> int | None:
    total_qty, total_cost = db.execute(
        select(func.sum(StockEntry.qty), func.sum(StockEntry.qty * StockEntry.unit_cost)).where(
            StockEntry.variant_id == variant_id,
            StockEntry.unit_cost.is_not(None),
            StockEntry.qty > 0,
        )
    ).one()
    if not total_qty:
        return None
    return int(round(total_cost / total_qty))


def create_sale(
    db: Session,
    user_id: int,
    customer: str,
    payment_method: str,
    note: str,
    items: list[dict],
) -> Sale:
    if not items:
        raise ValueError("A sale needs at least one item")
    for it in items:
        if it["qty"] <= 0:
            raise ValueError("qty must be greater than 0")
        if it["unit_price"] < 0:
            raise ValueError("unit_price cannot be negative")

    requested: dict[int, int] = defaultdict(int)
    for it in items:
        requested[it["variant_id"]] += it["qty"]

    try:
        variants = _lock_variants(db, list(requested))
        for vid in sorted(requested):
            if vid not in variants:
                raise LookupError(f"Variant {vid} not found")
            available = stock_of(db, vid)
            if requested[vid] > available:
                raise InsufficientStock(vid, requested[vid], available)

        sale = Sale(
            user_id=user_id, customer=customer or "", payment_method=payment_method or "",
            note=note or "", status="completada",
        )
        db.add(sale)
        for it in items:
            variant = variants[it["variant_id"]]
            product = db.get(Product, variant.product_id)
            sale.items.append(
                SaleItem(
                    variant_id=variant.id,
                    qty=it["qty"],
                    unit_price=it["unit_price"],
                    list_price=product.precio_lista,
                    unit_cost=_weighted_avg_cost(db, variant.id),
                )
            )
        db.commit()
        return sale
    except Exception:
        db.rollback()
        raise


def void_sale(db: Session, sale_id: int, user_id: int) -> Sale:
    try:
        sale = db.scalar(select(Sale).where(Sale.id == sale_id).with_for_update())
        if sale is None:
            raise LookupError(f"Sale {sale_id} not found")
        if sale.status == "anulada":
            raise SaleAlreadyVoided(f"Sale {sale_id} is already voided")
        sale.status = "anulada"
        sale.voided_at = datetime.now(timezone.utc)
        sale.voided_by = user_id
        db.add(AuditLog(user_id=user_id, action="void_sale", detail=f"sale_id={sale_id}"))
        db.commit()
        return sale
    except Exception:
        db.rollback()
        raise
