import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Product, User
from app.security import require_admin, verify_csrf
from app.services import products as svc
from app.storage import (InvalidReceipt, ReceiptStorage, ValidReceipt, get_max_image_bytes, get_product_storage,
                         read_limited, validate_product_image)
from app.web import flash, render

logger = logging.getLogger("malta.models")
MAX_PHOTOS = 12

router = APIRouter(dependencies=[Depends(require_admin), Depends(verify_csrf)])
page_router = APIRouter(dependencies=[Depends(require_admin)])

MODELS_URL = "/admin/modelos"
NEW_COLOR_ROWS = 4


def _product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Modelo no encontrado")
    return product


async def _read_photos(uploads: list, max_bytes: int) -> list[ValidReceipt | None]:
    """Validate every upload (None for untouched file inputs) before anything is written."""
    valid: list[ValidReceipt | None] = []
    for up in uploads:
        if not hasattr(up, "read"):
            valid.append(None)
            continue
        data = await read_limited(up, max_bytes)
        valid.append(None if (not up.filename and not data) else validate_product_image(up.filename, data, max_bytes))
    if sum(v is not None for v in valid) > MAX_PHOTOS:
        raise InvalidReceipt(f"Se pueden subir hasta {MAX_PHOTOS} fotos por vez")
    return valid


def _save_all(storage: ReceiptStorage, valid: list[ValidReceipt | None]) -> list[str | None]:
    saved: list[str | None] = []
    try:
        for v in valid:
            saved.append(storage.save(v.data, v.ext) if v else None)
    except Exception:
        _discard(storage, saved)
        raise
    return saved


def _discard(storage: ReceiptStorage, names) -> None:
    for name in names:
        if not name:
            continue
        try:
            storage.delete(name)
        except Exception:  # noqa: BLE001  (best effort)
            logger.exception("could not remove product photo %s", name)


def _new_page(request: Request, user: User, status_code: int = 200, **ctx):
    ctx.setdefault("rows", [("", "")] * NEW_COLOR_ROWS)
    return render(request, "admin/model_new.html", status_code=status_code, user=user, active="models", **ctx)


def _edit_page(request: Request, user: User, product: Product, status_code: int = 200, **ctx):
    colors = sorted(product.colors, key=lambda c: c.id)
    return render(request, "admin/model_edit.html", status_code=status_code, user=user, active="models",
                  product=product, colors=colors, **ctx)


@page_router.get(MODELS_URL)
def models_page(request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    products = db.query(Product).order_by(Product.marca, Product.prenda, Product.id).all()
    return render(request, "admin/models.html", user=user, active="models", products=products)


@page_router.get(MODELS_URL + "/nuevo")
def new_page(request: Request, user: User = Depends(require_admin)):
    return _new_page(request, user, published=True)


@router.post(MODELS_URL + "/nuevo")
async def create_model(
    request: Request,
    marca: str = Form(""),
    prenda: str = Form(""),
    precio_lista: str = Form(""),
    published: str = Form(""),
    color: list[str] = Form([]),
    imagen: list[str] = Form([]),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
    storage: ReceiptStorage = Depends(get_product_storage),
    max_bytes: int = Depends(get_max_image_bytes),
):
    rows = list(zip(color, imagen + [""] * (len(color) - len(imagen))))

    def fail(status: int, message: str):
        return _new_page(request, user, status, error=message, marca=marca, prenda=prenda,
                         precio_lista=precio_lista, published=bool(published), rows=rows or [("", "")])

    form = await request.form()  # cached; raw access keeps empty file inputs aligned with their color row
    try:  # validate ALL files before touching storage or the database
        valid = await _read_photos([v for k, v in form.multi_items() if k == "foto"], max_bytes)
    except InvalidReceipt as exc:
        return fail(400, str(exc))
    if any(valid[len(rows):]):
        return fail(400, "Indicá el color para cada foto")
    saved = _save_all(storage, valid)
    try:
        product = svc.create_product(db, user, marca, prenda, precio_lista, bool(published), rows, saved)
    except svc.ProductRuleError as exc:
        db.rollback()
        _discard(storage, saved)
        return fail(exc.status, str(exc))
    except Exception:
        db.rollback()
        _discard(storage, saved)
        raise
    flash(request, f"Modelo {product.marca} {product.prenda} creado")
    return RedirectResponse(f"{MODELS_URL}/{product.id}", status_code=303)


@page_router.get(MODELS_URL + "/{product_id}")
def edit_page(request: Request, product_id: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return _edit_page(request, user, _product(db, product_id))


@router.post(MODELS_URL + "/{product_id}")
async def update_model(request: Request, product_id: int, user: User = Depends(require_admin),
                       db: Session = Depends(get_db), storage: ReceiptStorage = Depends(get_product_storage),
                       max_bytes: int = Depends(get_max_image_bytes)):
    product = _product(db, product_id)
    form = await request.form()
    images = {int(k[7:]): str(v) for k, v in form.items() if k.startswith("imagen_") and k[7:].isdigit()}
    clear = {int(k[7:]) for k in form.keys() if k.startswith("quitar_") and k[7:].isdigit()}
    known = {c.id for c in product.colors}
    keys, uploads = [], []
    for k, v in form.multi_items():
        if hasattr(v, "read") and (k == "nuevo_foto" or (k.startswith("foto_") and k[5:].isdigit()
                                                         and int(k[5:]) in known)):
            keys.append(k)
            uploads.append(v)
    try:  # validate ALL files before touching storage or the database
        valid = await _read_photos(uploads, max_bytes)
    except InvalidReceipt as exc:
        return _edit_page(request, user, product, 400, error=str(exc))
    saved = _save_all(storage, valid)
    photos = {int(k[5:]): n for k, n in zip(keys, saved) if n and k != "nuevo_foto"}
    new_photo = next((n for k, n in zip(keys, saved) if n and k == "nuevo_foto"), None)
    released: list[str] = []
    try:
        svc.update_product(db, user, product, str(form.get("precio_lista", "")), bool(form.get("published")),
                           images, str(form.get("nuevo_color", "")), str(form.get("nuevo_imagen", "")),
                           photos=photos, clear=clear, new_photo=new_photo, released=released)
    except svc.ProductRuleError as exc:
        db.rollback()
        db.refresh(product)
        _discard(storage, saved)
        return _edit_page(request, user, product, exc.status, error=str(exc))
    except Exception:
        db.rollback()
        _discard(storage, saved)
        raise
    _discard(storage, released)  # old photos, only ever our own /media/products files
    flash(request, f"Modelo {product.marca} {product.prenda} actualizado")
    return RedirectResponse(f"{MODELS_URL}/{product.id}", status_code=303)
