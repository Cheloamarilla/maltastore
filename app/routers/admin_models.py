from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Product, User
from app.security import require_admin, verify_csrf
from app.services import products as svc
from app.web import flash, render

router = APIRouter(dependencies=[Depends(require_admin), Depends(verify_csrf)])
page_router = APIRouter(dependencies=[Depends(require_admin)])

MODELS_URL = "/admin/modelos"
NEW_COLOR_ROWS = 4


def _product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Modelo no encontrado")
    return product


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
def create_model(
    request: Request,
    marca: str = Form(""),
    prenda: str = Form(""),
    precio_lista: str = Form(""),
    published: str = Form(""),
    color: list[str] = Form([]),
    imagen: list[str] = Form([]),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rows = list(zip(color, imagen + [""] * (len(color) - len(imagen))))
    try:
        product = svc.create_product(db, user, marca, prenda, precio_lista, bool(published), rows)
    except svc.ProductRuleError as exc:
        db.rollback()
        return _new_page(request, user, exc.status, error=str(exc), marca=marca, prenda=prenda,
                         precio_lista=precio_lista, published=bool(published), rows=rows or [("", "")])
    flash(request, f"Modelo {product.marca} {product.prenda} creado")
    return RedirectResponse(f"{MODELS_URL}/{product.id}", status_code=303)


@page_router.get(MODELS_URL + "/{product_id}")
def edit_page(request: Request, product_id: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return _edit_page(request, user, _product(db, product_id))


@router.post(MODELS_URL + "/{product_id}")
async def update_model(request: Request, product_id: int, user: User = Depends(require_admin),
                       db: Session = Depends(get_db)):
    product = _product(db, product_id)
    form = await request.form()
    images = {int(k[7:]): str(v) for k, v in form.items() if k.startswith("imagen_") and k[7:].isdigit()}
    try:
        svc.update_product(db, user, product, str(form.get("precio_lista", "")), bool(form.get("published")),
                           images, str(form.get("nuevo_color", "")), str(form.get("nuevo_imagen", "")))
    except svc.ProductRuleError as exc:
        db.rollback()
        db.refresh(product)
        return _edit_page(request, user, product, exc.status, error=str(exc))
    flash(request, f"Modelo {product.marca} {product.prenda} actualizado")
    return RedirectResponse(f"{MODELS_URL}/{product.id}", status_code=303)
