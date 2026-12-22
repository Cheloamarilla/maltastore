from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Product, User
from app.security import require_admin, require_user, verify_csrf
from app.services import stock as svc
from app.web import flash, render

# Read-only page: any logged-in role. Writes: admin only, CSRF on every POST.
page_router = APIRouter(dependencies=[Depends(require_user)])
router = APIRouter(dependencies=[Depends(require_admin), Depends(verify_csrf)])

STOCK_URL = "/admin/stock"
SIZES = svc.TALLE_ORDER


def _product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Modelo no encontrado")
    return product


@page_router.get(STOCK_URL)
def stock_page(request: Request, q: str = "", marca: str = "", user: User = Depends(require_user),
               db: Session = Depends(get_db)):
    cards, marcas = svc.stock_overview(db, q, marca)
    return render(request, "admin/stock.html", user=user, active="stock", cards=cards, marcas=marcas,
                  q=q, marca=marca, sizes=SIZES)


@router.post(STOCK_URL + "/add")
def add_units(
    request: Request,
    product_id: int = Form(...),
    color: str = Form(""),
    color_nuevo: str = Form(""),
    talle: str = Form(""),
    talle_otro: str = Form(""),
    cantidad: str = Form(""),
    costo: str = Form(""),
    nota: str = Form(""),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    product = _product(db, product_id)
    try:
        variant, now = svc.add_units(db, user, product, color, color_nuevo, talle, talle_otro, cantidad, costo, nota)
    except svc.StockRuleError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(STOCK_URL, status_code=303)
    flash(request, f"Stock actualizado: {product.marca} {product.prenda} {variant.color} {variant.talle}, "
                   f"ahora hay {now}")
    return RedirectResponse(STOCK_URL, status_code=303)


@router.post(STOCK_URL + "/adjust")
def adjust_stock(
    request: Request,
    product_id: int = Form(...),
    variant_id: str = Form(""),
    ajuste: str = Form(""),
    nota: str = Form(""),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    product = _product(db, product_id)
    try:
        variant, now = svc.adjust(db, user, product, variant_id, ajuste, nota)
    except svc.StockRuleError as exc:
        db.rollback()
        if exc.status == 404:
            raise HTTPException(status_code=404, detail=str(exc))
        flash(request, str(exc), "error")
        return RedirectResponse(STOCK_URL, status_code=303)
    flash(request, f"Stock ajustado: {product.marca} {product.prenda} {variant.color} {variant.talle}, "
                   f"ahora hay {now}")
    return RedirectResponse(STOCK_URL, status_code=303)
