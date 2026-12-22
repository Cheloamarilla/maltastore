"""Public catalog built from the DB, in the exact shape templates/index.html consumes."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product
from app.services.stock import sort_talles, stock_by_variant

PLACEHOLDER_IMAGE = "https://via.placeholder.com/300x300?text=Sin+imagen"


def _published(db: Session) -> list[Product]:
    return list(db.scalars(
        select(Product).where(Product.published.is_(True)).order_by(Product.marca, Product.prenda, Product.id)))


def _colors_of(product: Product) -> list[str]:
    """Declared colors in creation order, then any color only known from variants."""
    declared = [c.color for c in sorted(product.colors, key=lambda c: c.id)]
    return declared + sorted({v.color for v in product.variants} - set(declared))


def _entry(product: Product, stock: dict[int, int]) -> dict:
    images = {c.color: c.image_url for c in product.colors}
    colors = _colors_of(product)
    por_color = {
        color: {
            "imagen": images.get(color),
            "talles": sort_talles(v.talle for v in product.variants if v.color == color and stock.get(v.id, 0) > 0),
        }
        for color in colors
    }
    first_image = next((d["imagen"] for d in por_color.values() if d["imagen"]), None)
    return {
        "Marca": product.marca,
        "Prenda": product.prenda,
        "Colores": colors,
        "Imagen": first_image or PLACEHOLDER_IMAGE,
        "ImagenesPorColor": por_color,
        "Precio": product.precio_lista,
    }


def build_catalog(db: Session) -> tuple[list[dict], list[str]]:
    """(productos, talles_disponibles). Unpublished products are hidden."""
    stock = stock_by_variant(db)
    productos = [_entry(p, stock) for p in _published(db)]
    talles = sort_talles(t for p in productos for d in p["ImagenesPorColor"].values() for t in d["talles"])
    return productos, talles


def inventory_rows(db: Session) -> list[dict]:
    """One dict per variant of a published product."""
    stock = stock_by_variant(db)
    return [
        {"marca": p.marca, "prenda": p.prenda, "color": v.color, "talle": v.talle,
         "stock": stock.get(v.id, 0), "precio_lista": p.precio_lista}
        for p in _published(db)
        for v in sorted(p.variants, key=lambda v: v.id)
    ]
