"""Data sources: Gmail connection and sync, processed emails, saved answers that no longer match."""

from __future__ import annotations

import json
import logging
import shutil
import threading
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from munshi import intake
from munshi.api.common import rebuild
from munshi.api.deps import AppSettings, CurrentSession, DbSession
from munshi.api.schemas import AlertSenders, NewAlertSender
from munshi.domain.timeutil import LOCAL
from munshi.ingest import gmail
from munshi.intake import senders as intake_senders
from munshi.ledger import pipeline, reports
from munshi.platform.models import Artifact, Decision, JobRun, SyncState, Txn
from munshi.platform.models.audit import record_audit
from munshi.platform.security.credentials import SecretStore
from munshi.sources import registry

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["sources"])


def _store(request: Request) -> SecretStore:
    store: SecretStore = request.app.state.store
    return store


def _connect_state(request: Request) -> dict[str, str | None]:
    state: dict[str, str | None] = request.app.state.gmail_connect
    return state


def orphaned_decisions(db: Session) -> list[dict[str, Any]]:
    """Saved answers whose transaction no longer exists (its identity changed or its evidence
    was removed). They are kept, not applied; listed so nothing disappears silently."""
    keys = select(Txn.key)
    by_key: dict[str, dict[str, Any]] = {}
    for d in db.scalars(
        select(Decision).where(Decision.txn_key.not_in(keys)).order_by(Decision.created_at)
    ):
        item = by_key.setdefault(
            d.txn_key, {"txn_key": d.txn_key, "saved_at": d.created_at.isoformat(), "answers": {}}
        )
        item["answers"][d.kind] = d.value
    # "not_duplicate" markers on alerts that were merged back are bookkeeping, not answers.
    return [i for i in by_key.values() if set(i["answers"]) - {"not_duplicate"}]


@router.get("/sources")
def sources(
    request: Request, db: DbSession, settings: AppSettings, _s: CurrentSession
) -> dict[str, Any]:
    store = _store(request)
    connect = _connect_state(request)
    state = db.get(SyncState, "gmail")
    by_status = dict(
        db.execute(select(Artifact.status, func.count()).group_by(Artifact.status)).all()
    )
    by_template = [
        {"template": t or "(none)", "status": s_, "count": c}
        for t, s_, c in db.execute(
            select(Artifact.template, Artifact.status, func.count()).group_by(
                Artifact.template, Artifact.status
            )
        ).all()
    ]
    unparsed = [
        {
            "subject": a.subject,
            "sender": a.sender,
            "detail": a.detail,
            "received_at": a.received_at.astimezone(LOCAL).isoformat(),
        }
        for a in db.scalars(
            select(Artifact)
            .where(Artifact.status.in_(("unparsed", "error", pipeline.UNVERIFIED)))
            .order_by(Artifact.received_at.desc())
            .limit(50)
        )
    ]
    runs = [
        {
            "job": r.job,
            "trigger": r.trigger,
            "status": r.status,
            "stats": r.stats,
            "error": r.error,
            "started_at": r.started_at.astimezone(LOCAL).isoformat(),
            "finished_at": r.finished_at.astimezone(LOCAL).isoformat() if r.finished_at else None,
        }
        for r in db.scalars(select(JobRun).order_by(JobRun.id.desc()).limit(15))
    ]
    scheduler = getattr(request.app.state, "scheduler", None)
    next_due = None
    if state and state.last_success_at:
        next_due = (
            (state.last_success_at + timedelta(hours=settings.sync_interval_hours))
            .astimezone(LOCAL)
            .isoformat()
        )
    backups = sorted(settings.backups_dir.glob("munshi-*.db"))
    return {
        "gmail": {
            "client_secret_present": settings.google_client_secret.is_file(),
            "client_secret_path": str(settings.google_client_secret),
            "connected": gmail.is_connected(store),
            "connect_status": connect["status"],
            "connect_error": connect["error"],
            "syncing": bool(scheduler and scheduler.running),
            "last_success_at": state.last_success_at.astimezone(LOCAL).isoformat()
            if state and state.last_success_at
            else None,
            "last_error": state.last_error if state else None,
            "next_due_at": next_due,
            "interval_hours": settings.sync_interval_hours,
            "senders": registry.email_senders(),
        },
        "artifacts": {str(k): int(v) for k, v in by_status.items()},
        "by_template": by_template,
        "unparsed": unparsed,
        "runs": runs,
        "coverage": reports.coverage(db),
        "orphaned_decisions": orphaned_decisions(db),
        "backups": {
            "folder": str(settings.backups_dir),
            "latest": backups[-1].name if backups else None,
            "count": len(backups),
        },
    }


def _valid_client_file(path: Path) -> bool:
    """A Google "Desktop app" OAuth client file: {"installed": {client_id, client_secret, ...}}."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    installed = data.get("installed") if isinstance(data, dict) else None
    return (
        isinstance(installed, dict)
        # Google's library reads a "web" section before this one, so it would go unchecked.
        and "web" not in data
        and bool(installed.get("client_id"))
        and bool(installed.get("client_secret"))
        # The file says where you sign in and where the token is fetched. A planted one could
        # name its own pages, so only Google's are accepted.
        and _served_by(installed.get("auth_uri"), {"accounts.google.com"})
        and _served_by(
            installed.get("token_uri"),
            {"oauth2.googleapis.com", "accounts.google.com", "www.googleapis.com"},
        )
    )


def _served_by(url: object, hosts: set[str]) -> bool:
    if not isinstance(url, str) or "\\" in url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:  # not an address at all
        return False
    return parts.scheme == "https" and parts.netloc in hosts


@router.post("/sources/gmail/client-file")
def gmail_client_file(
    settings: AppSettings, session: CurrentSession, db: DbSession
) -> dict[str, str | bool]:
    """Move the newest client_secret*.json out of the Downloads folder into app storage."""
    downloads = Path.home() / "Downloads"
    candidates = sorted(
        downloads.glob("client_secret*.json"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    if not candidates:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"No client_secret….json found in {downloads}. Download it from Google Cloud first.",
        )
    source = candidates[0]
    if not _valid_client_file(source):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "That file isn't a Desktop-app OAuth client. In Google Cloud, create the client with "
            'application type "Desktop app" and download its JSON.',
        )
    settings.google_client_secret.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, settings.google_client_secret)
    # The client secret must not linger in a commonly synced and shared folder.
    try:
        source.unlink()
        removed = True
    except OSError:
        log.warning("could not delete the client file from Downloads")
        removed = False
    record_audit(db, actor=f"user:{session.user_id}", action="gmail.client_file_imported")
    db.commit()
    return {"status": "saved", "from": source.name, "removed_from_downloads": removed}


@router.post("/sources/gmail/connect")
def gmail_connect(
    request: Request, settings: AppSettings, session: CurrentSession, db: DbSession
) -> dict[str, str | None]:
    if not settings.google_client_secret.is_file():
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Google client file not found at {settings.google_client_secret}",
        )
    state = _connect_state(request)
    if state["status"] == "waiting":
        return state
    store = _store(request)
    state.update(status="waiting", error=None)

    def run() -> None:
        try:
            gmail.connect(settings.google_client_secret, store)
            state.update(status="connected", error=None)
            scheduler = getattr(request.app.state, "scheduler", None)
            if scheduler:
                scheduler.trigger()
        except gmail.ConsentTimeoutError:
            state.update(status="error", error="Google sign-in timed out; try again.")
        except Exception as exc:  # surfaced to the UI
            state.update(status="error", error=f"{type(exc).__name__}: {exc}"[:200])

    threading.Thread(target=run, name="gmail-connect", daemon=True).start()
    record_audit(db, actor=f"user:{session.user_id}", action="gmail.connect_started")
    db.commit()
    return state


@router.post("/sources/gmail/disconnect")
def gmail_disconnect(request: Request, session: CurrentSession, db: DbSession) -> dict[str, str]:
    gmail.disconnect(_store(request))
    _connect_state(request).update(status="idle", error=None)
    record_audit(db, actor=f"user:{session.user_id}", action="gmail.disconnect")
    db.commit()
    return {"status": "disconnected"}


@router.post("/sources/gmail/sync")
def gmail_sync(request: Request, _s: CurrentSession) -> dict[str, bool]:
    scheduler = getattr(request.app.state, "scheduler", None)
    if scheduler is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "scheduler not running")
    return {"started": scheduler.trigger()}


@router.post("/sources/reprocess")
def reprocess(db: DbSession, session: CurrentSession, settings: AppSettings) -> dict[str, int]:
    intake.reparse_all(db)
    stats = rebuild(db, settings)
    record_audit(db, actor=f"user:{session.user_id}", action="sources.reprocess")
    db.commit()
    return {"transactions": stats.transactions, "needs_review": stats.needs_review}


def _senders(settings: AppSettings) -> dict[str, Any]:
    saved = intake_senders.listed(settings)
    return {"items": [{"address": address, "bank": bank} for address, bank, _ in saved]}


def _read_again(
    db: Session, settings: AppSettings, session: CurrentSession, action: str, address: str
) -> None:
    """Read every stored message again with the senders as they are now."""
    intake.reparse_all(db)
    rebuild(db, settings)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action=action,
        object_type="sender",
        object_id=address,
    )
    db.commit()


@router.get("/senders", response_model=AlertSenders)
def senders(_s: CurrentSession, settings: AppSettings) -> dict[str, Any]:
    """The bank alert senders the user added."""
    return _senders(settings)


@router.post("/senders", response_model=AlertSenders)
def add_sender(
    body: NewAlertSender, db: DbSession, session: CurrentSession, settings: AppSettings
) -> dict[str, Any]:
    try:
        intake_senders.add(db, settings, body.address, body.bank)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    # The next sync looks through the whole mailbox again, so this bank's older mail comes too.
    for state in db.scalars(select(SyncState)):
        state.newest_message_at = None
    _read_again(db, settings, session, "sender.add", body.address.strip().lower())
    return _senders(settings)


@router.delete("/senders/{address}", response_model=AlertSenders)
def remove_sender(
    address: str, db: DbSession, session: CurrentSession, settings: AppSettings
) -> dict[str, Any]:
    """Stop fetching and reading a sender's mail. What was already read stays."""
    if not intake_senders.remove(settings, address):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such sender")
    _read_again(db, settings, session, "sender.remove", address.strip().lower())
    return _senders(settings)


@router.get("/source-plugins")
def source_plugins(settings: AppSettings, _s: CurrentSession) -> dict[str, Any]:
    """The installed sources (installed packages and your own) and any file that failed to load."""
    return {
        "folder": str(settings.sources_dir),
        "sources": [asdict(s) for s in registry.summaries()],
        "problems": [asdict(p) for p in registry.problems],
    }


@router.post("/source-plugins/reload")
def reload_source_plugins(
    db: DbSession, session: CurrentSession, settings: AppSettings
) -> dict[str, Any]:
    """Read the sources folder again, then re-read every stored message with the new parsers."""
    registry.reload(settings.sources_dir)
    intake.reparse_all(db)
    stats = rebuild(db, settings)
    record_audit(db, actor=f"user:{session.user_id}", action="sources.reload")
    db.commit()
    return {
        "sources": len(registry.summaries()),
        "problems": len(registry.problems),
        "transactions": stats.transactions,
        "needs_review": stats.needs_review,
    }
