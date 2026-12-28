from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from munshi.domain import display
from munshi.domain.money import is_supported
from munshi.platform.config import Settings
from munshi.platform.db import reader, scope_to_currency
from munshi.platform.models.auth import AuthSession
from munshi.platform.security.auth import resolve_session

SESSION_COOKIE = "ft_session"
CSRF_HEADER = "X-CSRF-Token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CURRENCY_HEADER = "X-Currency"


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _asked_currency(request: Request) -> str | None:
    """The currency the page asked for (``?currency=`` or the ``X-Currency`` header), if any."""
    code = request.query_params.get("currency") or request.headers.get(CURRENCY_HEADER) or ""
    code = code.strip().upper()
    if not code:
        return None
    if not is_supported(code):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown currency")
    return code


def request_currency(request: Request, settings: AppSettings) -> str:
    """The currency a new row is created in: the one being viewed, else the opening currency."""
    return _asked_currency(request) or settings.preferences.currency


async def bind_display_currency(request: Request, settings: AppSettings) -> None:
    """Make the request's currency the one the server's sentences ("₹1,234 vs ₹980") speak in.
    Async on purpose: it runs in the request's own task, so the value reaches the route code."""
    display.set_currency(_asked_currency(request) or settings.preferences.currency)


def get_db(request: Request) -> Iterator[Session]:
    factory: sessionmaker[Session] = request.app.state.session_factory
    # GET requests read: they must not queue behind a long write (rebuild, statement upload).
    db = factory() if request.method in UNSAFE_METHODS else reader(factory)
    try:
        if request.method not in UNSAFE_METHODS:
            # The page being viewed is in one currency (``?currency=USD`` or this header): reads
            # see only that currency's rows. Writes see everything, so an edit finds its row.
            code = _asked_currency(request)
            if code:
                scope_to_currency(db, code)
        yield db
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


DbSession = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


RequestCurrency = Annotated[str, Depends(request_currency)]


def current_session(request: Request, db: DbSession, settings: AppSettings) -> AuthSession:
    """Authenticate the request; for unsafe methods also verify the CSRF token."""
    return _authenticate(request, db, settings, touch=True)


def background_session(request: Request, db: DbSession, settings: AppSettings) -> AuthSession:
    """Like ``current_session`` for the UI's automatic checks: doesn't count as activity, so an
    unattended tab still signs out after the idle timeout."""
    return _authenticate(request, db, settings, touch=False)


def _authenticate(request: Request, db: Session, settings: Settings, *, touch: bool) -> AuthSession:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not logged in")
    session = resolve_session(
        db, token, timedelta(minutes=settings.session_idle_minutes), touch=touch
    )
    try:
        db.commit()  # persist the idle-timer refresh, or the deletion of an expired session
    except OperationalError:
        # A read request lost the race for the write lock: the refresh is best-effort and is
        # retried on a later request; the purge job removes expired sessions anyway.
        db.rollback()
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "session expired")
    if request.method in UNSAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not secrets.compare_digest(sent, session.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "missing or invalid CSRF token")
    return session


CurrentSession = Annotated[AuthSession, Depends(current_session)]
BackgroundSession = Annotated[AuthSession, Depends(background_session)]
