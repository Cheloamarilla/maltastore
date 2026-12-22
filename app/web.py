"""Shared helpers for server-rendered admin pages."""
from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.security import csrf_token

templates = Jinja2Templates(directory="templates")
templates.env.globals["csrf_token"] = csrf_token


def flash(request: Request, message: str, category: str = "ok") -> None:
    request.session.setdefault("_flash", []).append([category, message])


def render(request: Request, template: str, status_code: int = 200, user=None, headers=None, **context):
    """Render an admin template. Pending flash messages are consumed (shown once)."""
    flashes = request.session.pop("_flash", [])
    return templates.TemplateResponse(
        request,
        template,
        {"user": user, "flashes": flashes, **context},
        status_code=status_code,
        headers=headers,
    )
