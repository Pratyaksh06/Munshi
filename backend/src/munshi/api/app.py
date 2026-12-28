"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from sqlalchemy.orm import Session, sessionmaker
from starlette.middleware.trustedhost import TrustedHostMiddleware

from munshi import __version__
from munshi.api.deps import UNSAFE_METHODS, DbSession, bind_display_currency
from munshi.api.limits import BodyLimit
from munshi.api.routes_assistant import router as assistant_router
from munshi.api.routes_auth import LoginThrottle
from munshi.api.routes_auth import router as auth_router
from munshi.api.routes_devices import router as devices_router
from munshi.api.routes_export import router as export_router
from munshi.api.routes_finance import router as munshi_router
from munshi.api.routes_flags import router as flags_router
from munshi.api.routes_holdings import router as holdings_router
from munshi.api.routes_planning import router as planning_router
from munshi.api.routes_preferences import router as preferences_router
from munshi.api.routes_registry import router as registry_router
from munshi.api.routes_sources import router as sources_router
from munshi.api.routes_statements import RAW_TYPES as STATEMENT_RAW_TYPES
from munshi.api.routes_statements import UPLOAD_PATH as STATEMENT_UPLOAD_PATH
from munshi.api.routes_statements import router as statements_router
from munshi.api.routes_stories import router as stories_router
from munshi.api.routes_system import router as system_router
from munshi.api.schemas import Health
from munshi.jobs import Scheduler
from munshi.platform.config import Settings
from munshi.platform.security.auth import user_exists
from munshi.platform.security.credentials import MemorySecretStore, SecretStore

# src/munshi/api/app.py -> repository root is four levels up.
DOCS_DIR = Path(__file__).resolve().parents[4] / "docs"

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}


def create_app(
    settings: Settings,
    session_factory: sessionmaker[Session],
    store: SecretStore | None = None,
    scheduler: Scheduler | None = None,
) -> FastAPI:
    app = FastAPI(
        title="Munshi",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[Depends(bind_display_currency)],
    )
    settings.apply_time_zone()
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.login_throttle = LoginThrottle()
    app.state.store = store if store is not None else MemorySecretStore()
    app.state.scheduler = scheduler
    app.state.gmail_connect = {"status": "idle", "error": None}

    allowed_origins = settings.allowed_origins

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default echoes the submitted body ("input"), passwords included.
        errors = [
            {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.middleware("http")
    async def request_guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method in UNSAFE_METHODS:
            # Browsers always send Origin on cross-site unsafe requests; reject foreign ones.
            origin = request.headers.get("origin")
            if origin is not None and origin not in allowed_origins:
                return JSONResponse({"detail": "cross-origin request rejected"}, status_code=403)
            # Requiring JSON forces a CORS preflight for any cross-site attempt (which we never
            # approve), so HTML forms on other sites cannot post here. The statement upload
            # also takes a raw PDF or CSV body: neither type is CORS-safelisted (text/plain
            # would be), so both equally need a preflight cross-site.
            content_type = request.headers.get("content-type", "")
            has_body = (
                "transfer-encoding" in request.headers
                or request.headers.get("content-length", "0") != "0"
            )
            allowed = content_type.startswith("application/json") or (
                content_type in STATEMENT_RAW_TYPES and request.url.path == STATEMENT_UPLOAD_PATH
            )
            if has_body and not allowed:
                return JSONResponse({"detail": "unsupported content type"}, status_code=415)
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    app.add_middleware(BodyLimit)
    # Added last so it runs first: rejects DNS-rebinding requests with a foreign Host header.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

    @app.get("/api/health", response_model=Health)
    def health(db: DbSession) -> dict[str, object]:
        return {"status": "ok", "version": __version__, "setup_required": not user_exists(db)}

    @app.get("/api/help/gmail-setup")
    def gmail_setup_guide() -> Response:
        """docs/gmail-setup.md, linked from the Sources page (no financial content)."""
        guide = DOCS_DIR / "gmail-setup.md"
        if not guide.is_file():
            return JSONResponse({"detail": "guide not found"}, status_code=404)
        return PlainTextResponse(guide.read_text(encoding="utf-8"))

    app.include_router(assistant_router)
    app.include_router(flags_router)
    app.include_router(auth_router)
    app.include_router(system_router)
    app.include_router(munshi_router)
    app.include_router(registry_router)
    app.include_router(holdings_router)
    app.include_router(planning_router)
    app.include_router(preferences_router)
    app.include_router(sources_router)
    app.include_router(export_router)
    app.include_router(statements_router)
    app.include_router(stories_router)
    app.include_router(devices_router)
    _mount_frontend(app, settings.frontend_dist)
    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    """Serve the built single-page app; unknown non-API paths fall back to index.html."""
    root = dist.resolve()
    index = root / "index.html"
    if not index.is_file():
        return

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if _plain_relative(path):
            candidate = (root / path).resolve()
            if candidate.is_file() and candidate.is_relative_to(root):
                return FileResponse(candidate)
        return FileResponse(index)


def _plain_relative(path: str) -> bool:
    """Whether a URL path names something below a folder, judged from its text alone.

    This has to happen before the file system sees it: on Windows, merely looking up
    ``\\\\host\\share`` or ``//host/share`` connects to that computer and offers it the
    user's login, and this route needs no sign-in.
    """
    if "\\" in path or ":" in path or "\0" in path:
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))
