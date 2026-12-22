"""Seed helpers shared by the T4 tests (go through the public service functions)."""
from app import models
from app.services import inventory


def seed_product(db, user, marca="Nike", prenda="Remera", precio=100000, published=True,
                 colors=None, stock=None, cost=None):
    """colors: {color: image_url|None}; stock: {(color, talle): qty}."""
    product = models.Product(marca=marca, prenda=prenda, precio_lista=precio, published=published)
    db.add(product)
    db.flush()
    for color, image in (colors or {}).items():
        db.add(models.ProductColor(product_id=product.id, color=color, image_url=image))
    db.commit()
    for (color, talle), qty in (stock or {}).items():
        variant = inventory.get_or_create_variant(db, product.id, color, talle)
        if qty:
            inventory.add_stock(db, variant.id, qty, cost, user.id, "seed")
    return product


def variant_of(db, product, color, talle):
    return db.query(models.Variant).filter_by(product_id=product.id, color=color, talle=talle).one_or_none()
