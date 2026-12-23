import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware


def create_app(session_factory=None) -> FastAPI:
    from app import config, migrate, models  # noqa: F401  (register tables on Base.metadata)
    from app.db import SessionLocal, engine, get_db
    from app.routers import admin_auth, admin_models, admin_panel, admin_sales, admin_stock, admin_users, public
    from app.security import LoginRateLimiter
    from app.services.users import bootstrap_admin
    from app.web import render

    secret_key = config.resolve_secret_key()  # raises outside dev when missing
    config.validate_storage()
    factory = session_factory or SessionLocal
    bind = factory.kw.get("bind") or engine

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        migrate.upgrade(bind)
        with factory() as db:
            bootstrap_admin(db, os.environ)
        yield

    application = FastAPI(lifespan=lifespan)
    application.state.login_limiter = LoginRateLimiter()
    application.state.ip_limiter = LoginRateLimiter(max_attempts=30)

    if session_factory is not None:
        def _get_db():
            db = factory()
            try:
                yield db
            finally:
                db.close()

        application.dependency_overrides[get_db] = _get_db

    @application.exception_handler(StarletteHTTPException)
    async def admin_http_errors(request: Request, exc: StarletteHTTPException):
        if 300 <= exc.status_code < 400:
            return Response(status_code=exc.status_code, headers=exc.headers)  # redirects: empty body
        if request.url.path.startswith("/admin") and exc.status_code >= 400:
            return render(request, "admin/error.html", status_code=exc.status_code, headers=exc.headers,
                          message=exc.detail)
        return await http_exception_handler(request, exc)

    @application.exception_handler(RequestValidationError)
    async def admin_validation_errors(request: Request, exc: RequestValidationError):
        # A malformed path/query value under /admin is simply "not found" in the HTML admin.
        if request.url.path == "/admin" or request.url.path.startswith("/admin/"):
            return render(request, "admin/error.html", status_code=404, message="No encontrado")
        return await request_validation_exception_handler(request, exc)

    @application.middleware("http")
    async def no_store_for_admin(request: Request, call_next):
        # Reject oversized uploads before Starlette spools the multipart body to disk.
        declared = request.headers.get("content-length", "")
        limit = (config.MAX_UPLOAD_MB * 4 + 1) * 1024 * 1024
        if request.method == "POST" and declared.isdigit() and int(declared) > limit:
            return PlainTextResponse("El archivo es demasiado grande", status_code=413)
        response = await call_next(request)
        if request.url.path == "/admin" or request.url.path.startswith("/admin/"):
            response.headers.setdefault("Cache-Control", "no-store")  # receipts set "private, no-store"
        return response

    # Added last = outermost, so the session is available to the middleware/handlers above.
    application.add_middleware(
        SessionMiddleware,
        secret_key=secret_key,
        session_cookie="malta_session",
        same_site="lax",
        https_only=config.cookie_secure(),
        max_age=config.SESSION_MAX_AGE,
    )

    application.mount("/static", StaticFiles(directory="static"), name="static")
    application.include_router(public.router)
    application.include_router(admin_auth.router)
    application.include_router(admin_users.page_router)
    application.include_router(admin_users.router)
    for module in (admin_stock, admin_models):
        application.include_router(module.page_router)
        application.include_router(module.router)
    application.include_router(admin_panel.page_router)
    for router in (admin_sales.page_router, admin_sales.router, admin_sales.admin_router):
        application.include_router(router)
    return application
