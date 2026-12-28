"""Local login: Argon2id password hashes and server-side sessions."""

from __future__ import annotations

import hashlib
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from munshi.platform.models import Device
from munshi.platform.models.auth import AppUser, AuthSession
from munshi.platform.models.base import utcnow
from munshi.platform.security.credentials import SecretStore

MIN_PASSWORD_LENGTH = 12

_hasher = PasswordHasher()
# Each check takes 64 MB, and anyone who reaches the port can ask for one, so only a few run at
# a time; the rest wait their turn.
MAX_HASHES_AT_ONCE = 4
_hashing = threading.BoundedSemaphore(MAX_HASHES_AT_ONCE)
# Sign-ins running or waiting. Beyond this they are turned away at once, so a flood can't take
# every worker thread from the rest of the app.
MAX_SIGN_INS_WAITING = 12
_waiting = threading.BoundedSemaphore(MAX_SIGN_INS_WAITING)


class SignInBusyError(Exception):
    pass


class SetupAlreadyDoneError(Exception):
    pass


class WeakPasswordError(ValueError):
    pass


@dataclass(frozen=True)
class IssuedSession:
    token: str  # goes into the HttpOnly cookie; never stored
    csrf_token: str
    expires_at: datetime


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def user_exists(db: Session) -> bool:
    return db.scalar(select(func.count()).select_from(AppUser)) != 0


def _check_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPasswordError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")


def create_initial_user(db: Session, username: str, password: str) -> AppUser:
    if user_exists(db):
        raise SetupAlreadyDoneError
    _check_strength(password)
    user = AppUser(username=username, password_hash=_hasher.hash(password))
    db.add(user)
    db.flush()
    return user


def set_password(db: Session, user: AppUser, new_password: str, keep_token: str | None) -> None:
    """Replace the password and end every other session (a leaked password is rotated out)."""
    _check_strength(new_password)
    user.password_hash = _hasher.hash(new_password)
    user.password_changed_at = utcnow()
    query = delete(AuthSession).where(AuthSession.user_id == user.id)
    if keep_token is not None:
        query = query.where(AuthSession.token_hash != hash_token(keep_token))
    db.execute(query)


def unlink_all_devices(db: Session) -> None:
    """Revoke every linked phone and SMS key, so a password change also shuts out a key that
    someone made while they were signed in."""
    db.execute(update(Device).where(Device.revoked_at.is_(None)).values(revoked_at=utcnow()))


# ---------------------------------------------------------------- first-run setup code

SETUP_CODE = "setup-code-hash"
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I/L to misread


def _normalise_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def new_setup_code(store: SecretStore) -> str:
    """A one-time code, printed by ``munshi init``, that the first-run setup form requires.

    Only its hash is kept (in the credential store). Without it, any local process reaching the
    port before the owner could claim the only login.
    """
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
    store.set(SETUP_CODE, hashlib.sha256(raw.encode()).hexdigest())
    return f"{raw[:5]}-{raw[5:]}"


def setup_code_matches(store: SecretStore, code: str) -> bool:
    expected = store.get(SETUP_CODE)
    if expected is None:
        return False
    given = hashlib.sha256(_normalise_code(code).encode()).hexdigest()
    return secrets.compare_digest(given, expected)


def setup_code_issued(store: SecretStore) -> bool:
    return store.get(SETUP_CODE) is not None


def authenticate(db: Session, username: str, password: str) -> AppUser | None:
    """The user, if the password is theirs. Commits first: checking a password is slow on
    purpose, and the database's write lock must not be held meanwhile."""
    user = db.scalar(select(AppUser).where(AppUser.username == username))
    db.commit()
    if not _waiting.acquire(blocking=False):
        raise SignInBusyError
    try:
        with _hashing:
            if user is None:
                # Spend comparable time so the response doesn't reveal whether the user exists.
                _hasher.hash(password)
                return None
            try:
                _hasher.verify(user.password_hash, password)
            except (VerificationError, InvalidHashError):
                return None
            if _hasher.check_needs_rehash(user.password_hash):
                user.password_hash = _hasher.hash(password)
        return user
    finally:
        _waiting.release()


def issue_session(db: Session, user: AppUser, absolute_lifetime: timedelta) -> IssuedSession:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    now = utcnow()
    expires = now + absolute_lifetime
    db.add(
        AuthSession(
            token_hash=hash_token(token),
            user_id=user.id,
            csrf_token=csrf,
            created_at=now,
            last_seen_at=now,
            expires_at=expires,
        )
    )
    return IssuedSession(token=token, csrf_token=csrf, expires_at=expires)


def resolve_session(
    db: Session, token: str, idle_timeout: timedelta, touch: bool = True
) -> AuthSession | None:
    """Return the live session for ``token`` and refresh its idle timer, or None.

    ``touch=False`` for background checks the user didn't make: they must not keep an
    unattended session alive past its idle timeout."""
    row = db.get(AuthSession, hash_token(token))
    if row is None:
        return None
    now = utcnow()
    if now >= row.expires_at or now - row.last_seen_at >= idle_timeout:
        db.delete(row)
        return None
    if touch and now - row.last_seen_at >= timedelta(seconds=30):  # not a write per request
        row.last_seen_at = now
    return row


def revoke_session(db: Session, token: str) -> None:
    db.execute(delete(AuthSession).where(AuthSession.token_hash == hash_token(token)))
