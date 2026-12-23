import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AuditLog, Receipt, Sale, User, Variant
from app.security import require_admin, require_user, verify_csrf
from app.services import inventory
from app.services import sales as svc
from app.storage import (InvalidReceipt, ReceiptStorage, get_max_upload_bytes, get_storage, read_limited,
                         validate_receipt)
from app.web import flash, render

logger = logging.getLogger("malta.sales")

# Reads: any logged-in role. Writes: CSRF on every POST; void/delete are admin only.
page_router = APIRouter(dependencies=[Depends(require_user)])
router = APIRouter(dependencies=[Depends(require_user), Depends(verify_csrf)])
admin_router = APIRouter(dependencies=[Depends(require_admin), Depends(verify_csrf)])

SALES_URL = "/admin/ventas"
NOT_FOUND = "No encontrado"


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=NOT_FOUND)


def _visible_sale(db: Session, user: User, sale_id: int) -> Sale:
    """Admin: any sale. Vendedor: only their own; anything else is indistinguishable from missing."""
    sale = db.get(Sale, sale_id) if 0 < sale_id < 2**62 else None
    if sale is None or (user.role != "admin" and sale.user_id != user.id):
        raise _not_found()
    return sale


async def _read_valid_files(uploads: list[UploadFile], max_bytes: int, limit: int) -> list:
    """Validate every upload before anything is written; raises InvalidReceipt on the first bad one."""
    valid = []
    for up in uploads:
        data = await read_limited(up, max_bytes)
        if not up.filename and not data:
            continue  # empty file input left untouched by the browser
        valid.append(validate_receipt(up.filename, data, up.content_type, max_bytes))
    if len(valid) > limit:
        raise InvalidReceipt(f"Se pueden adjuntar hasta {limit} comprobantes por vez")
    return valid


def _store(db: Session, storage: ReceiptStorage, sale_id: int, valid: list, actor: User) -> list[Receipt]:
    """Save files then insert rows. On any failure the stored files are removed and nothing is kept."""
    saved: list[str] = []
    try:
        rows = []
        for v in valid:
            name = storage.save(v.data, v.ext)
            saved.append(name)
            rows.append(Receipt(sale_id=sale_id, stored_name=name, original_name=v.original_name,
                                content_type=v.content_type, size=v.size))
        db.add_all(rows)
        db.add(AuditLog(user_id=actor.id, action="receipt_add", detail=f"sale_id={sale_id} count={len(rows)}"))
        db.commit()
        return rows
    except Exception:
        db.rollback()
        for name in saved:
            try:
                storage.delete(name)
            except Exception:  # noqa: BLE001  (best effort cleanup)
                logger.exception("could not remove partially stored receipt")
        raise


STORE_WARNING = ("La venta se registró, pero no se pudieron guardar los comprobantes. "
                 "Volvé a adjuntarlos desde el detalle de la venta.")


def _form(request: Request, db: Session, user: User, data: svc.SaleInput, status_code: int = 200, error: str = ""):
    return render(request, "admin/sale_new.html", status_code=status_code, user=user, active="sales",
                  data=data, error=error or data.error, variants=svc.sellable_variants(db),
                  methods=svc.PAYMENT_METHODS, max_rows=svc.MAX_ROWS, max_files=svc.MAX_RECEIPTS_PER_UPLOAD)


# ---------------------------------------------------------------- list / new / detail
@page_router.get(SALES_URL)
def sales_list(request: Request, desde: str = "", hasta: str = "", estado: str = "", q: str = "",
               vendedor: str = "", page: str = "1", user: User = Depends(require_user),
               db: Session = Depends(get_db)):
    page_no = int(page) if page.strip().isascii() and page.strip().isdigit() and len(page.strip()) < 9 else 1
    result = svc.list_sales(db, user, desde, hasta, estado, q, vendedor, page_no)
    query = {"desde": desde if svc.parse_date(desde) else "", "hasta": hasta if svc.parse_date(hasta) else "",
             "estado": result["estado"], "q": q.strip(), "vendedor": result["vendedor"]}
    qs = "&".join(f"{k}={quote(v)}" for k, v in query.items() if v)
    return render(request, "admin/sales.html", user=user, active="sales", f=query, qs=qs, gs=svc.gs, **result)


@page_router.get(SALES_URL + "/nueva")
def sale_new(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    return _form(request, db, user, svc.SaleInput())


@page_router.get(SALES_URL + "/{sale_id}")
def sale_detail(request: Request, sale_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    sale = _visible_sale(db, user, sale_id)
    detail = svc.sale_detail(db, sale, user.role == "admin")
    return render(request, "admin/sale_detail.html", user=user, active="sales", sale=sale, gs=svc.gs,
                  max_receipts=svc.MAX_RECEIPTS_PER_SALE, **detail)


@page_router.get("/admin/comprobantes/{receipt_id}")
def serve_receipt(receipt_id: int, user: User = Depends(require_user), db: Session = Depends(get_db),
                  storage: ReceiptStorage = Depends(get_storage)):
    receipt = db.get(Receipt, receipt_id) if 0 < receipt_id < 2**62 else None
    if receipt is None:
        raise _not_found()
    _visible_sale(db, user, receipt.sale_id)
    try:
        data = storage.read(receipt.stored_name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="El archivo del comprobante no está disponible")
    except OSError:
        logger.exception("receipt %s could not be read from storage", receipt_id)  # outage, not a missing file
        raise HTTPException(status_code=404, detail="El archivo del comprobante no está disponible")
    return Response(
        content=data,
        media_type=receipt.content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(receipt.original_name, safe='')}",
            "Cache-Control": "private, no-store",
        },
    )


# ---------------------------------------------------------------- writes
@router.post(SALES_URL)
async def create_sale(
    request: Request,
    cliente: str = Form(""),
    medio_pago: str = Form(""),
    nota: str = Form(""),
    variant_id: list[str] = Form(default=[]),
    cantidad: list[str] = Form(default=[]),
    precio: list[str] = Form(default=[]),
    comprobantes: list[UploadFile] = File(default=[]),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
    storage: ReceiptStorage = Depends(get_storage),
    max_bytes: int = Depends(get_max_upload_bytes),
):
    data = svc.parse_sale_form(db, cliente, medio_pago, nota, variant_id, cantidad, precio)
    if data.error:
        return _form(request, db, user, data, 400)
    try:  # validate ALL files before touching the database
        valid = await _read_valid_files(comprobantes, max_bytes, svc.MAX_RECEIPTS_PER_UPLOAD)
    except InvalidReceipt as exc:
        return _form(request, db, user, data, 400, error=str(exc))
    try:
        sale = inventory.create_sale(db, user.id, data.customer, data.payment_method, data.note, data.items)
    except inventory.InsufficientStock as exc:
        variant = db.get(Variant, exc.variant_id)
        label = next((v["label"] for v in svc.sellable_variants(db) if v["id"] == exc.variant_id), None)
        if label is None and variant is not None:
            label = svc.variant_label(variant, variant.product)
        msg = f"Solo quedan {exc.available} unidades de {label}"
        return _form(request, db, user, data, 409, error=msg)
    if valid:
        try:
            _store(db, storage, sale.id, valid, user)
        except Exception:  # noqa: BLE001
            logger.exception("receipt storage failed after sale %s", sale.id)
            flash(request, STORE_WARNING, "error")
    flash(request, f"Venta #{sale.id} registrada")
    return RedirectResponse(f"{SALES_URL}/{sale.id}", status_code=303)


@router.post(SALES_URL + "/{sale_id}/comprobantes")
async def add_receipts(
    request: Request,
    sale_id: int,
    comprobantes: list[UploadFile] = File(default=[]),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
    storage: ReceiptStorage = Depends(get_storage),
    max_bytes: int = Depends(get_max_upload_bytes),
):
    sale = _visible_sale(db, user, sale_id)  # admin, or the seller of this sale
    url = f"{SALES_URL}/{sale.id}"
    try:
        valid = await _read_valid_files(comprobantes, max_bytes, svc.MAX_RECEIPTS_PER_UPLOAD)
    except InvalidReceipt as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(url, status_code=303)
    if not valid:
        flash(request, "Elegí al menos un archivo", "error")
        return RedirectResponse(url, status_code=303)
    current = db.scalar(select(func.count()).select_from(Receipt).where(Receipt.sale_id == sale.id)) or 0
    if current + len(valid) > svc.MAX_RECEIPTS_PER_SALE:
        flash(request, f"Cada venta admite hasta {svc.MAX_RECEIPTS_PER_SALE} comprobantes", "error")
        return RedirectResponse(url, status_code=303)
    try:
        _store(db, storage, sale.id, valid, user)
    except Exception:  # noqa: BLE001
        logger.exception("receipt storage failed for sale %s", sale.id)
        flash(request, "No se pudieron guardar los comprobantes. Probá de nuevo.", "error")
        return RedirectResponse(url, status_code=303)
    flash(request, f"{len(valid)} comprobante{'' if len(valid) == 1 else 's'} agregado{'' if len(valid) == 1 else 's'}")
    return RedirectResponse(url, status_code=303)


@admin_router.post(SALES_URL + "/{sale_id}/comprobantes/{receipt_id}/eliminar")
def delete_receipt(request: Request, sale_id: int, receipt_id: int, user: User = Depends(require_admin),
                   db: Session = Depends(get_db), storage: ReceiptStorage = Depends(get_storage)):
    receipt = db.get(Receipt, receipt_id) if 0 < receipt_id < 2**62 else None
    if receipt is None or receipt.sale_id != sale_id:
        raise _not_found()
    stored_name = receipt.stored_name
    db.delete(receipt)
    db.add(AuditLog(user_id=user.id, action="receipt_delete", detail=f"sale_id={sale_id} receipt_id={receipt_id}"))
    db.commit()
    try:
        storage.delete(stored_name)
    except Exception:  # noqa: BLE001
        logger.exception("could not delete receipt file %s", stored_name)
        flash(request, "Comprobante eliminado, pero el archivo no pudo borrarse del almacenamiento", "error")
    else:
        flash(request, "Comprobante eliminado")
    return RedirectResponse(f"{SALES_URL}/{sale_id}", status_code=303)


@admin_router.post(SALES_URL + "/{sale_id}/anular")
def void_sale(request: Request, sale_id: int, confirmar: str = Form(""), user: User = Depends(require_admin),
              db: Session = Depends(get_db)):
    sale = _visible_sale(db, user, sale_id)
    url = f"{SALES_URL}/{sale.id}"
    if confirmar != "on":
        flash(request, "Marcá la casilla de confirmación para anular la venta", "error")
        return RedirectResponse(url, status_code=303)
    try:
        inventory.void_sale(db, sale.id, user.id)
    except inventory.SaleAlreadyVoided:
        flash(request, "La venta ya estaba anulada", "error")
        return RedirectResponse(url, status_code=303)
    flash(request, f"Venta #{sale.id} anulada: el stock volvió al inventario")
    return RedirectResponse(url, status_code=303)
