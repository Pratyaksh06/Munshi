from __future__ import annotations

import hashlib
import math
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.api.deps import SESSION_COOKIE, AppSettings, CurrentSession, DbSession
from munshi.api.routes_devices import pairing
from munshi.api.schemas import Created
from munshi.platform.config import Settings
from munshi.platform.models.audit import record_audit
from munshi.platform.models.auth import AppUser
from munshi.platform.security.auth import (
    SETUP_CODE,
    SetupAlreadyDoneError,
    SignInBusyError,
    WeakPasswordError,
    authenticate,
    create_initial_user,
    issue_session,
    revoke_session,
    set_password,
    setup_code_issued,
    setup_code_matches,
    unlink_all_devices,
    user_exists,
)
from munshi.platform.security.credentials import SecretStore

router = APIRouter(prefix="/api/auth", tags=["auth"])


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class SetupRequest(Credentials):
    # Printed by `munshi init` (the installer script shows it).
    setup_code: str = Field(default="", max_length=32)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)
    unlink_phones: bool = True


class SessionInfo(BaseModel):
    username: str
    csrf_token: str


@dataclass
class _Failures:
    count: int
    last: float


# Names that aren't accounts share this many counters. Enough that each behaves like a counter
# of its own, so the delay doesn't tell a real username from an invented one.
UNKNOWN_BUCKETS = 512
_BUCKET_SALT = secrets.token_bytes(16)  # per run: nobody can pick names that share a counter


def unknown_name(username: str) -> str:
    """The counter a name that isn't an account is throttled under."""
    digest = hashlib.sha256(_BUCKET_SALT + username.encode()).digest()
    return f"\0{int.from_bytes(digest[:4]) % UNKNOWN_BUCKETS}"


class LoginThrottle:
    """Slow down password guessing per username, with a growing delay instead of a lockout.

    The first ``free`` failures cost nothing; each further one doubles the wait (from ``base``
    seconds, at most ``cap``). Failures for one name never delay another, so a process
    hammering a wrong username cannot lock the owner out. Forgotten after ``window`` seconds.

    Callers pass a real account's name as it is and every other name as ``unknown_name`` (see
    ``_throttle_name``), so the table never holds more than the accounts plus
    ``UNKNOWN_BUCKETS``: a flood of invented usernames can neither grow it without end nor push
    the owner's failures out of it.
    """

    def __init__(
        self, free: int = 5, base: float = 30.0, cap: float = 900.0, window: float = 900.0
    ) -> None:
        self.free, self.base, self.cap, self.window = free, base, cap, window
        self._by_name: dict[str, _Failures] = {}
        self._lock = threading.Lock()  # requests run in a thread pool

    @staticmethod
    def _key(username: str) -> str:
        return username.strip().lower()

    def _prune(self, now: float) -> None:  # the caller holds the lock
        stale = [k for k, f in self._by_name.items() if now - f.last > self.window + self.cap]
        for k in stale:
            del self._by_name[k]

    def _wait(self, username: str, now: float) -> float:  # the caller holds the lock
        self._prune(now)
        f = self._by_name.get(self._key(username))
        if f is None or f.count < self.free:
            return 0.0
        wait = min(self.cap, self.base * 2.0 ** (f.count - self.free))
        return max(0.0, f.last + wait - now)

    def _count(self, username: str, now: float) -> None:  # the caller holds the lock
        self._prune(now)
        f = self._by_name.get(self._key(username))
        if f is None or now - f.last > self.window:
            f = self._by_name[self._key(username)] = _Failures(0, now)
        f.count += 1
        f.last = now

    def retry_after(self, username: str) -> float:
        """Seconds until ``username`` may try again (0 = now)."""
        with self._lock:
            return self._wait(username, time.monotonic())

    def record_failure(self, username: str) -> None:
        with self._lock:
            self._count(username, time.monotonic())

    def begin(self, username: str) -> float:
        """Claim one attempt: the seconds still to wait, or 0 after counting this one as a
        failure (``reset`` takes it back when the password is right). Checking and counting in
        one step, so attempts that arrive together can't all slip in before any has failed."""
        now = time.monotonic()
        with self._lock:
            wait = self._wait(username, now)
            if wait <= 0:
                self._count(username, now)
            return wait

    def reset(self, username: str) -> None:
        with self._lock:
            self._by_name.pop(self._key(username), None)

    def cancel(self, username: str) -> None:
        """Take back an attempt that was turned away before the password was looked at."""
        with self._lock:
            f = self._by_name.get(self._key(username))
            if f is not None and f.count > 0:
                f.count -= 1


def _throttle_name(db: Session, username: str) -> str:
    """The name to throttle under: an account's own, or one shared bucket for any other."""
    exists = db.scalar(select(AppUser.id).where(AppUser.username == username)) is not None
    return username if exists else unknown_name(username)


def _throttle(request: Request) -> LoginThrottle:
    throttle: LoginThrottle = request.app.state.login_throttle
    return throttle


def _check_password(
    db: Session, username: str, password: str, throttle: LoginThrottle, name: str
) -> AppUser | None:
    try:
        return authenticate(db, username, password)
    except SignInBusyError:
        throttle.cancel(name)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many sign-ins at once. Try again in a few seconds.",
        ) from None


def _store(request: Request) -> SecretStore:
    store: SecretStore = request.app.state.store
    return store


def _wait_text(seconds: float) -> str:
    if seconds < 90:
        n = max(1, math.ceil(seconds))
        return f"{n} second{'s' if n != 1 else ''}"
    n = math.ceil(seconds / 60)
    return f"{n} minutes"


def _set_session_cookie(response: Response, token: str, max_age: int, *, secure: bool) -> None:
    # Secure only when signed in through the private HTTPS name (tailscale serve): on this PC the
    # app is plain HTTP on loopback, where a Secure cookie would never be sent back.
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        samesite="strict",
        path="/",
        secure=secure,
    )


def _via_remote_host(request: Request, settings: Settings) -> bool:
    host = request.headers.get("host", "").split(":")[0].lower()
    return host in settings.remote_host_names


@router.post("/setup", status_code=status.HTTP_201_CREATED, response_model=Created)
def setup(body: SetupRequest, request: Request, db: DbSession) -> dict[str, str]:
    """First-run only: create the single local user. Needs the code `munshi init` printed."""
    store = _store(request)
    if user_exists(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "setup already completed")
    if not setup_code_issued(store):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "No setup code has been issued. Run `munshi init` and enter the code it prints.",
        )
    if not setup_code_matches(store, body.setup_code):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That setup code is not right.")
    try:
        user = create_initial_user(db, body.username, body.password)
    except SetupAlreadyDoneError:
        raise HTTPException(status.HTTP_409_CONFLICT, "setup already completed") from None
    except WeakPasswordError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    record_audit(
        db, actor=user.username, action="user.setup", object_type="app_user", object_id=user.id
    )
    db.commit()
    store.delete(SETUP_CODE)  # one-time
    return {"status": "created"}


@router.post("/login")
def login(
    body: Credentials, request: Request, response: Response, db: DbSession, settings: AppSettings
) -> SessionInfo:
    throttle = _throttle(request)
    name = _throttle_name(db, body.username)
    wait = throttle.begin(name)
    if wait > 0:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed sign-in attempts. Try again in {_wait_text(wait)}.",
        )
    user = _check_password(db, body.username, body.password, throttle, name)
    if user is None:
        record_audit(db, actor="anonymous", action="auth.login_failed")
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid username or password")
    throttle.reset(name)
    lifetime = timedelta(hours=settings.session_absolute_hours)
    issued = issue_session(db, user, lifetime)
    record_audit(db, actor=user.username, action="auth.login")
    db.commit()
    _set_session_cookie(
        response,
        issued.token,
        int(lifetime.total_seconds()),
        secure=_via_remote_host(request, settings),
    )
    return SessionInfo(username=user.username, csrf_token=issued.csrf_token)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: PasswordChange, request: Request, db: DbSession, session: CurrentSession
) -> None:
    """Change the login password; every other session is signed out, and unless
    ``unlink_phones`` is false every linked phone and SMS key is revoked."""
    user = db.get(AppUser, session.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "user no longer exists")
    throttle = _throttle(request)
    wait = throttle.begin(user.username)
    if wait > 0:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many wrong passwords. Try again in {_wait_text(wait)}.",
        )
    # 403, not 401: the session is fine, only the typed password is wrong.
    if _check_password(db, user.username, body.current_password, throttle, user.username) is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your current password is not right.")
    throttle.reset(user.username)
    try:
        set_password(db, user, body.new_password, keep_token=request.cookies.get(SESSION_COOKIE))
    except WeakPasswordError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    if body.unlink_phones:
        unlink_all_devices(db)
        pairing(request).cancel()  # a code opened before the change must not link a phone after
    record_audit(
        db,
        actor=user.username,
        action="auth.password_changed",
        details={"phones_unlinked": body.unlink_phones},
    )
    db.commit()


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, db: DbSession, _s: CurrentSession) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        revoke_session(db, token)
        db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me")
def me(db: DbSession, session: CurrentSession) -> SessionInfo:
    user = db.get(AppUser, session.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "user no longer exists")
    return SessionInfo(username=user.username, csrf_token=session.csrf_token)
