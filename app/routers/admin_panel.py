from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import require_admin
from app.services import stats
from app.web import render

# Admin only: the dashboard exposes costs and profit.
page_router = APIRouter(dependencies=[Depends(require_admin)])


@page_router.get("/admin/panel")
def panel(request: Request, periodo: str = stats.DEFAULT_PERIOD, desde: str = "", hasta: str = "",
          user: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        period = stats.resolve_period(periodo, desde, hasta, stats.local_today())
    except stats.PeriodError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    custom = period.key == "rango"
    data = stats.dashboard(db, period)
    return render(request, "admin/panel.html", user=user, active="panel", d=data, period=period,
                  periods=stats.PERIODS, gs=stats.fmt_gs, pct=stats.fmt_pct,
                  desde=desde.strip() if custom else "", hasta=hasta.strip() if custom else "")
