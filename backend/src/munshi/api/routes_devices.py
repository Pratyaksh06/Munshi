"""The phone app: linking a phone, receiving its bank SMS, and downloading the app.

Linking: on the computer, Settings shows a short one-time code (valid 10 minutes). The phone app
sends it once and receives a long random token; only the token's SHA-256 hash is stored here.
Every SMS upload carries that token. Unlinking a phone in Settings revokes it at once.

SMS: only bank alerts arrive here (the app filters on the phone), and one-time passwords are
refused again here, so they can never be stored.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from munshi import intake
from munshi.api.common import rebuild, today
from munshi.api.deps import AppSettings, CurrentSession, DbSession
from munshi.api.schemas import (
    DeviceClaim,
    DeviceList,
    DeviceToken,
    PairingCode,
    SmsCounts,
)
from munshi.ingest import sms
from munshi.platform.models import Device, Txn
from munshi.platform.models.audit import record_audit
from munshi.platform.models.base import utcnow

router = APIRouter(prefix="/api", tags=["devices"])

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
CODE_LENGTH = 8
CODE_TTL = timedelta(minutes=10)
MAX_CLAIM_FAILURES = 5  # wrong codes before the current code is cancelled
MAX_BATCH = 500
APK_NAME = "munshi.apk"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Pairing:
    """The one pairing code that may be open at a time (in memory: a restart cancels it)."""

    def __init__(self) -> None:
        self.code_hash: str | None = None
        self.expires: float = 0.0
        self.failures = 0

    def open(self) -> tuple[str, float]:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        self.code_hash, self.failures = _hash(code), 0
        self.expires = time.monotonic() + CODE_TTL.total_seconds()
        return code, CODE_TTL.total_seconds()

    def cancel(self) -> None:
        self.code_hash = None

    def claim(self, code: str) -> bool:
        """Use the code (once). Too many wrong guesses cancel it."""
        normalised = code.strip().upper().replace("-", "").replace(" ", "")
        if self.code_hash is None or time.monotonic() > self.expires:
            self.code_hash = None
            return False
        if secrets.compare_digest(_hash(normalised), self.code_hash):
            self.code_hash = None
            return True
        self.failures += 1
        if self.failures >= MAX_CLAIM_FAILURES:
            self.code_hash = None
        return False


def pairing(request: Request) -> Pairing:
    state = request.app.state
    if not hasattr(state, "pairing"):
        state.pairing = Pairing()
    found: Pairing = state.pairing
    return found


def data_start(db: DbSession) -> datetime:
    """Messages from before the ledger's first day are not wanted (history before it was
    deliberately removed). With no data yet, the last 30 days."""
    first = db.scalar(select(func.min(Txn.occurred_at)))
    if first is None:
        return datetime.combine(today() - timedelta(days=30), datetime.min.time(), tzinfo=UTC)
    return datetime.combine(first.date(), datetime.min.time(), tzinfo=UTC) - timedelta(days=1)


def current_device(db: DbSession, authorization: Annotated[str | None, Header()] = None) -> Device:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "device token required")
    device = db.scalar(
        select(Device).where(Device.token_hash == _hash(token), Device.revoked_at.is_(None))
    )
    if device is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "this phone is not linked")
    return device


LinkedDevice = Annotated[Device, Depends(current_device)]


# ---------------------------------------------------------------- linking (from the computer)


@router.post("/devices/pair", response_model=PairingCode)
def open_pairing(request: Request, session: CurrentSession, db: DbSession) -> dict[str, Any]:
    code, ttl = pairing(request).open()
    record_audit(
        db, actor=f"user:{session.user_id}", action="device.pair_code", object_type="device"
    )
    db.commit()
    return {"code": f"{code[:4]}-{code[4:]}", "expires_in": int(ttl)}


@router.get("/devices", response_model=DeviceList)
def list_devices(db: DbSession, _s: CurrentSession, settings: AppSettings) -> dict[str, Any]:
    rows = db.scalars(select(Device).where(Device.revoked_at.is_(None)).order_by(Device.id))
    apk = settings.data_dir / "app" / APK_NAME
    return {
        "items": [
            {
                "id": d.id,
                "name": d.name,
                "linked_at": d.created_at.isoformat(),
                "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None,
                "messages": d.messages,
            }
            for d in rows
        ],
        "server_names": settings.remote_host_names,
        "apk_available": apk.is_file(),
    }


@router.delete("/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_device(device_id: int, db: DbSession, session: CurrentSession) -> None:
    device = db.get(Device, device_id)
    if device is None or device.revoked_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such phone")
    device.revoked_at = utcnow()
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="device.unlink",
        object_type="device",
        object_id=str(device_id),
    )
    db.commit()


@router.get("/app/android.apk")
def download_apk(settings: AppSettings, _s: CurrentSession) -> FileResponse:
    apk: Path = settings.data_dir / "app" / APK_NAME
    if not apk.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the Android app hasn't been built yet")
    return FileResponse(
        apk, media_type="application/vnd.android.package-archive", filename=APK_NAME
    )


# ---------------------------------------------------------------- from the phone


class Claim(BaseModel):
    code: str = Field(min_length=8, max_length=12)
    name: str = Field(min_length=1, max_length=64)


class NewKey(BaseModel):
    name: str = Field(min_length=1, max_length=64)


def _new_device(db: Session, name: str) -> tuple[Device, str]:
    """A device row and its token. Only the token's hash is stored: this is the one time the
    token exists in the clear."""
    token = secrets.token_urlsafe(32)
    device = Device(name=name.strip(), token_hash=_hash(token), messages=0)
    db.add(device)
    db.flush()
    return device, token


@router.post("/devices/key", response_model=DeviceToken)
def create_key(body: NewKey, db: DbSession, session: CurrentSession) -> dict[str, Any]:
    """A key for an iPhone Shortcut (which can't do the code exchange easily): made while you're
    logged in here, shown once. Unlinking it in Settings revokes it like any phone."""
    device, token = _new_device(db, body.name)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="device.key",
        object_type="device",
        object_id=str(device.id),
    )
    db.commit()
    return {"token": token}


# The installed phone app calls these two. They are also served under /api/v1, which is the path
# to document and to keep stable; the old ones stay so apps already installed keep working.
@router.post("/v1/devices/claim", response_model=DeviceClaim)
@router.post("/devices/claim", response_model=DeviceClaim, include_in_schema=False)
def claim(body: Claim, request: Request, db: DbSession) -> dict[str, Any]:
    if not pairing(request).claim(body.code):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "that code is wrong or has expired")
    device, token = _new_device(db, body.name)
    record_audit(
        db, actor="device", action="device.link", object_type="device", object_id=str(device.id)
    )
    db.commit()
    return {"token": token, "since": data_start(db).isoformat()}


class Sms(BaseModel):
    sender: str = Field(min_length=3, max_length=32)
    body: str = Field(min_length=1, max_length=2000)
    received_at: datetime  # when the phone received it, with its UTC offset


class SmsBatch(BaseModel):
    messages: list[Sms] = Field(max_length=MAX_BATCH)


@router.post("/v1/sms", response_model=SmsCounts)
@router.post("/sms", response_model=SmsCounts, include_in_schema=False)
def receive_sms(
    batch: SmsBatch, device: LinkedDevice, db: DbSession, settings: AppSettings
) -> dict[str, Any]:
    """Store a batch of bank SMS from a linked phone, then rebuild once."""
    start = data_start(db)
    counts = {"stored": 0, "already_had": 0, "skipped": 0}
    for m in batch.messages:
        received = m.received_at if m.received_at.tzinfo else m.received_at.replace(tzinfo=UTC)
        if sms.is_otp(m.body) or received < start or sms.institution_for(m.sender, m.body) is None:
            counts["skipped"] += 1
            continue
        sender = m.sender.strip().upper()
        stamp = int(received.timestamp())
        external_id = "sms:" + _hash(f"{sender}|{stamp}|{m.body}")[:40]
        outcome = intake.ingest_sms(
            db, external_id=external_id, sender=sender, body=m.body, received_at=received
        )
        counts["stored" if outcome.created else "already_had"] += 1
    if counts["stored"]:
        rebuild(db, settings)
    device.messages += counts["stored"]
    device.last_seen_at = utcnow()
    db.commit()
    return counts
