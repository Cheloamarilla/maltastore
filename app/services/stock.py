"""Stock views and admin stock operations. Reuses services.inventory for all writes."""
from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Product, Sale, SaleItem, StockEntry, User, Variant
from app.services import inventory
from app.services.products import MAX_COLOR, ensure_color, normalize_color

TALLE_ORDER = ["S", "M", "L", "XL"]
MAX_TALLE = 32
MAX_QTY = 1000
MAX_COST = 1_000_000_000
LOW_STOCK = 1


class StockRuleError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def sort_talles(talles) -> list[str]:
    """S, M, L, XL first, then the rest alphabetically."""
    return sorted(set(talles), key=lambda t: (TALLE_ORDER.index(t) if t in TALLE_ORDER else len(TALLE_ORDER), t))


def stock_by_variant(db: Session) -> dict[int, int]:
    """stock = entries - non-voided sale items, for every variant, in two queries."""
    stock: dict[int, int] = defaultdict(int)
    for vid, qty in db.execute(select(StockEntry.variant_id, func.sum(StockEntry.qty)).group_by(StockEntry.variant_id)):
        stock[vid] += int(qty)
    sold = (select(SaleItem.variant_id, func.sum(SaleItem.qty)).join(Sale, Sale.id == SaleItem.sale_id)
            .where(Sale.status != "anulada").group_by(SaleItem.variant_id))
    for vid, qty in db.execute(sold):
        stock[vid] -= int(qty)
    return stock


def stock_overview(db: Session, q: str = "", marca: str = "") -> tuple[list[dict], list[str]]:
    """Cards (one per product with a color x talle grid) matching the filters, and all marcas."""
    products = db.scalars(select(Product).order_by(Product.marca, Product.prenda, Product.id)).all()
    marcas = sorted({p.marca for p in products})
    needle = (q or "").strip().lower()
    stock = stock_by_variant(db)
    cards = []
    for p in products:
        if marca and p.marca != marca:
            continue
        if needle and needle not in f"{p.marca} {p.prenda}".lower():
            continue
        cards.append(_card(p, stock))
    return cards, marcas


def _card(product: Product, stock: dict[int, int]) -> dict:
    cells = {(v.color, v.talle): (v.id, stock.get(v.id, 0)) for v in product.variants}
    colors = [c.color for c in product.colors]
    colors += sorted({color for color, _ in cells} - set(colors))
    talles = sort_talles(t for _, t in cells)
    grid = [{"color": c, "cells": [cells.get((c, t)) for t in talles]} for c in colors]
    variants = sorted(((v.id, v.color, v.talle, stock.get(v.id, 0)) for v in product.variants), key=lambda x: x[1:3])
    return {"product": product, "talles": talles, "grid": grid, "variants": variants, "colors": colors,
            "total": sum(n for _, n in cells.values())}


def _int(raw: str | None, error: str) -> int:
    text = (raw or "").strip()
    if not text.isascii() or not text.lstrip("-").isdigit():
        raise StockRuleError(error)
    return int(text)


def _name(choice: str, custom: str, normalize, max_len: int, missing: str, too_long: str) -> str:
    value = normalize(custom) if (custom or "").strip() else normalize(choice)
    if not value or value == "OTRO":
        raise StockRuleError(missing)
    if len(value) > max_len:
        raise StockRuleError(too_long)
    return value


def add_units(db: Session, actor: User, product: Product, color: str, color_nuevo: str, talle: str,
              talle_otro: str, cantidad: str, costo: str, nota: str) -> tuple[Variant, int]:
    """Validate everything first so a rejected request writes nothing."""
    color_name = _name(color, color_nuevo, normalize_color, MAX_COLOR, "Indicá el color", "El color es demasiado largo")
    talle_name = _name(talle, talle_otro, lambda s: s.strip().upper(), MAX_TALLE, "Indicá el talle",
                       "El talle es demasiado largo")
    qty_error = f"La cantidad debe ser un número entre 1 y {MAX_QTY}"
    qty = _int(cantidad, qty_error)
    if not 1 <= qty <= MAX_QTY:
        raise StockRuleError(qty_error)
    cost = None
    if (costo or "").strip():
        cost_error = "El costo debe ser un número entero de Gs, 0 o más"
        cost = _int(costo, cost_error)
        if not 0 <= cost <= MAX_COST:
            raise StockRuleError(cost_error)
    ensure_color(db, product, color_name)
    variant = inventory.get_or_create_variant(db, product.id, color_name, talle_name)  # commits
    inventory.add_stock(db, variant.id, qty, cost, actor.id, (nota or "").strip()[:500])
    return variant, inventory.stock_of(db, variant.id)


def adjust(db: Session, actor: User, product: Product, variant_id: str, ajuste: str, nota: str) -> tuple[Variant, int]:
    variant = db.get(Variant, _int(variant_id, "Variante inválida"))
    if variant is None or variant.product_id != product.id:
        raise StockRuleError("Variante no encontrada", 404)
    delta_error = "El ajuste debe ser un número entero distinto de 0"
    delta = _int(ajuste, delta_error)
    if delta == 0 or abs(delta) > MAX_QTY:
        raise StockRuleError(delta_error)
    note = (nota or "").strip()
    if not note:
        raise StockRuleError("La nota es obligatoria")
    if delta < 0 and inventory.stock_of(db, variant.id) + delta < 0:
        raise StockRuleError("El ajuste dejaría el stock en negativo")
    inventory.add_stock(db, variant.id, delta, None, actor.id, note[:500], kind="ajuste")
    return variant, inventory.stock_of(db, variant.id)
