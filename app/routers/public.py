from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db import get_db
from app.services.catalog import build_catalog, inventory_rows

router = APIRouter()

templates = Jinja2Templates(directory="templates")


@router.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    productos, talles_disponibles = build_catalog(db)
    return templates.TemplateResponse(
        request, "index.html", {"productos": productos, "talles_disponibles": talles_disponibles})


@router.get("/inventario", response_class=JSONResponse)
def inventario(db: Session = Depends(get_db)):
    return {"inventario": inventory_rows(db)}
