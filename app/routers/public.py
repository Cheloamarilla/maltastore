import logging
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db import get_db
from app.services.catalog import build_catalog, inventory_rows
from app.storage import IMAGE_TYPES, ReceiptStorage, get_product_storage

logger = logging.getLogger("malta.public")
router = APIRouter()

templates = Jinja2Templates(directory="templates")


@router.api_route("/health", methods=["GET", "HEAD"], response_class=JSONResponse)
def health():
    """Liveness probe for the external pinger: no database, no auth."""
    return {"status": "ok"}


@router.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    productos, talles_disponibles = build_catalog(db)
    return templates.TemplateResponse(
        request, "index.html", {"productos": productos, "talles_disponibles": talles_disponibles})


@router.get("/inventario", response_class=JSONResponse)
def inventario(db: Session = Depends(get_db)):
    return {"inventario": inventory_rows(db)}


MEDIA_NAME_RE = re.compile(r"[0-9a-f]{32}\.(png|jpg|webp)")


@router.api_route("/media/products/{name}", methods=["GET", "HEAD"])
def product_photo(name: str, storage: ReceiptStorage = Depends(get_product_storage)):
    """Public product photos only (the catalog is public). Receipts live elsewhere and are never served here."""
    match = MEDIA_NAME_RE.fullmatch(name)
    if match is None:
        raise HTTPException(status_code=404, detail="No encontrado")
    try:
        data = storage.read(name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="No encontrado")
    except OSError:
        logger.exception("product photo %s could not be read from storage", name)  # outage, not a missing file
        raise HTTPException(status_code=404, detail="No encontrado")
    return Response(content=data, media_type=IMAGE_TYPES[match.group(1)], headers={
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "public, max-age=31536000, immutable",
    })
