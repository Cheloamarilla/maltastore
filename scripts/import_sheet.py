"""One-time import of the old Google Sheet inventory into the DB.

Run: ./venv/bin/python -m scripts.import_sheet [--file rows.json] [--dry-run]
Exit codes: 0 ok, 2 refused (models already exist) or unreadable input.
"""
import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models import Product, ProductColor, User
from app.security import hash_password
from app.services import inventory
from app.services.products import ProductRuleError, normalize_color, normalize_image_url

SHEET_URL = "https://opensheet.elk.sh/1_Yaj0231y6HAkqRRPv8LlPIfYDfxK_WbHEcPqPhkUok/Inventario%20A"
SYSTEM_USERNAME = "sheet-import"
INGRESO_NOTE = "Importado de Google Sheets"


class ImportRefused(Exception):
    pass


@dataclass
class Summary:
    products: int = 0
    variants: int = 0
    units_in: int = 0
    sales: int = 0
    skipped: int = 0


@dataclass
class Row:
    marca: str
    prenda: str
    color: str
    talle: str
    list_price: int | None
    sold: bool
    sale_price: int | None
    vendedor: str
    cliente: str
    image: str | None


def parse_price(raw) -> int | None:
    """'220.000 Gs' -> 220000; anything without digits (or zero) -> None."""
    digits = re.sub(r"\D", "", str(raw or ""))
    return int(digits) if digits and int(digits) > 0 else None


def _image(raw) -> str | None:
    try:
        return normalize_image_url(str(raw or ""))
    except ProductRuleError:
        return None


def parse_row(item: dict) -> Row | None:
    """None when the row lacks marca/prenda/color/talle (e.g. the sheet's empty 'undefined' rows)."""

    def text(key: str) -> str:
        return str(item.get(key) or "").strip()

    marca, prenda, color, talle = text("Marca"), text("Prenda"), normalize_color(text("Color")), text("Talle").upper()
    if not (marca and prenda and color and talle):
        return None
    ventas = text("Ventas")
    return Row(marca, prenda, color, talle, parse_price(item.get("Precio de Lista")),
               ventas.isdigit() and int(ventas) > 0, parse_price(item.get("Precio de Venta")),
               text("Vendedor"), text("Cliente"), _image(item.get("Imagen")))


@contextmanager
def single_transaction(db: Session):
    """The inventory services commit on their own; hold those commits as flushes until we finish."""
    real_commit = db.commit
    db.commit = db.flush
    try:
        yield
    finally:
        db.commit = real_commit


def _system_user(db: Session) -> User:
    user = db.query(User).filter_by(username=SYSTEM_USERNAME).one_or_none()
    if user is None:
        user = User(username=SYSTEM_USERNAME, role="vendedor", active=False,
                    password_hash=hash_password(os.urandom(32).hex()))
        db.add(user)
        db.flush()
    return user


def _create_products(db: Session, groups: dict[tuple, list[Row]], summary: Summary) -> dict[tuple, Product]:
    products = {}
    for (marca, prenda), rows in groups.items():
        prices = Counter(r.list_price for r in rows if r.list_price)
        if not prices:
            summary.skipped += len(rows)
            continue
        product = Product(marca=marca, prenda=prenda, precio_lista=prices.most_common(1)[0][0], published=True)
        db.add(product)
        db.flush()
        images = {}
        for r in rows:
            if r.image and r.color not in images:
                images[r.color] = r.image
        for color in dict.fromkeys(r.color for r in rows):
            db.add(ProductColor(product_id=product.id, color=color, image_url=images.get(color)))
        products[(marca, prenda)] = product
        summary.products += 1
    return products


def _import_unit(db: Session, row: Row, product: Product, bot: User, seen: set, summary: Summary) -> None:
    variant = inventory.get_or_create_variant(db, product.id, row.color, row.talle)
    seen.add(variant.id)
    inventory.add_stock(db, variant.id, 1, None, bot.id, INGRESO_NOTE)
    summary.units_in += 1
    if row.sold:
        price = row.sale_price or product.precio_lista
        inventory.create_sale(db, bot.id, row.cliente, "", f"Vendedor (sheet): {row.vendedor}",
                              [{"variant_id": variant.id, "qty": 1, "unit_price": price}])
        summary.sales += 1


def run_import(db: Session, items: list[dict], dry_run: bool = False) -> Summary:
    """Import everything in one transaction; any error or --dry-run rolls it all back."""
    if db.query(Product).first() is not None:
        raise ImportRefused("No se importa: ya hay modelos cargados en la base de datos")
    summary = Summary()
    rows = [parse_row(i) for i in items]
    summary.skipped = rows.count(None)
    groups: dict[tuple, list[Row]] = defaultdict(list)
    for row in filter(None, rows):
        groups[(row.marca, row.prenda)].append(row)
    try:
        with single_transaction(db):
            products = _create_products(db, groups, summary)
            bot, seen = _system_user(db), set()
            for key, group in groups.items():
                for row in group if key in products else []:
                    _import_unit(db, row, products[key], bot, seen, summary)
            summary.variants = len(seen)
        db.rollback() if dry_run else db.commit()
    except Exception:
        db.rollback()
        raise
    return summary


def load_rows(path: str | None) -> list[dict]:
    if path:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    else:
        import requests

        response = requests.get(SHEET_URL, timeout=20)
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, list):
        raise ValueError("Se esperaba una lista de filas")
    return [d for d in data if isinstance(d, dict)]


def main(argv: list[str] | None = None, session_factory=None) -> int:
    parser = argparse.ArgumentParser(description="Importa el inventario de Google Sheets a la base de datos")
    parser.add_argument("--file", help="JSON local con las filas (en vez de descargar la planilla)")
    parser.add_argument("--dry-run", action="store_true", help="muestra los totales sin escribir nada")
    args = parser.parse_args(argv)
    if session_factory is None:
        from app import migrate
        from app.db import SessionLocal, engine

        migrate.upgrade(engine)
        session_factory = SessionLocal
    try:
        items = load_rows(args.file)
    except Exception as exc:  # network, file or JSON problems
        print(f"No se pudieron leer las filas: {exc}", file=sys.stderr)
        return 2
    with session_factory() as db:
        try:
            s = run_import(db, items, dry_run=args.dry_run)
        except ImportRefused as exc:
            print(str(exc), file=sys.stderr)
            return 2
    print(f"Modelos: {s.products}\nVariantes: {s.variants}\nUnidades ingresadas: {s.units_in}\n"
          f"Ventas: {s.sales}\nFilas omitidas: {s.skipped}")
    if args.dry_run:
        print("(dry-run: no se escribió nada)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
