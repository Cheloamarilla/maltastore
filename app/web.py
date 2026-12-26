"""Shared helpers for server-rendered admin pages."""
from fastapi import Request
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from app.security import csrf_token


@pass_context
def relative_url_for(context, name: str, /, **path_params) -> str:
    """Path-only url_for. Starlette's default returns an absolute URL built from the request scheme, which
    is http behind a TLS-terminating proxy, and browsers block such stylesheets as mixed content."""
    return str(context["request"].app.url_path_for(name, **path_params))


def make_templates() -> Jinja2Templates:
    t = Jinja2Templates(directory="templates")
    t.env.globals["url_for"] = relative_url_for
    return t


templates = make_templates()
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
