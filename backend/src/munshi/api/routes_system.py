from __future__ import annotations

import platform
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import Engine, func, select

from munshi import __version__
from munshi.api.common import today
from munshi.api.deps import AppSettings, BackgroundSession, CurrentSession, DbSession
from munshi.api.schemas import DataVersion, Diagnostics
from munshi.ledger import fingerprint
from munshi.platform import backup as backup_mod
from munshi.platform import migrate
from munshi.platform.db import scope_to_currency
from munshi.platform.models import Artifact, JobRun, Observation, Statement, Txn
from munshi.sources.registry import registry

router = APIRouter(prefix="/api/system", tags=["system"])

_STARTED = time.monotonic()


def _without_home(path: Path) -> str:
    """A path with the home folder (which carries the account name) shown as ``~``."""
    return str(path).replace(str(Path.home()), "~")


class SystemStatus(BaseModel):
    version: str
    data_dir: str
    schema_revision: str | None
    schema_up_to_date: bool
    database_encrypted: bool
    bind_address: str


@router.get("/status")
def status(db: DbSession, settings: AppSettings, _s: CurrentSession) -> SystemStatus:
    engine = db.get_bind()
    if not isinstance(engine, Engine):
        raise TypeError("session must be bound to an Engine")
    current = migrate.current_revision(engine)
    return SystemStatus(
        version=__version__,
        data_dir=str(settings.data_dir),
        schema_revision=current,
        schema_up_to_date=current == migrate.head_revision(),
        database_encrypted=True,  # make_engine only ever opens SQLCipher databases
        bind_address=f"{settings.host}:{settings.port}",
    )


@router.get("/diagnostics", response_model=Diagnostics)
def diagnostics(db: DbSession, settings: AppSettings, _s: CurrentSession) -> dict[str, Any]:
    """What a bug report needs, in one place, with nothing private in it: versions, where the data
    is and how big, row counts, the last sync and backup, and why the last start failed.
    No names, amounts, addresses or keys."""
    scope_to_currency(db, None)  # counts cover every currency, not the one being viewed
    engine = db.get_bind()
    if not isinstance(engine, Engine):
        raise TypeError("session must be bound to an Engine")
    current = migrate.current_revision(engine)

    def last_run(job: str) -> dict[str, Any] | None:
        run = db.scalar(select(JobRun).where(JobRun.job == job).order_by(JobRun.id.desc()).limit(1))
        if run is None:
            return None
        return {
            "at": (run.finished_at or run.started_at).isoformat(),
            "status": run.status,
            "trigger": run.trigger,
            "error": run.error,
        }

    def size(path: Any) -> int | None:
        try:
            return int(path.stat().st_size)
        except OSError:
            return None

    lean = sorted(settings.backups_dir.glob("munshi-*.lean"), key=lambda p: p.stat().st_mtime)
    start_error: str | None = None
    try:
        start_error = settings.start_error_file.read_text(encoding="utf-8").strip() or None
        if start_error:
            start_error = start_error.replace(str(Path.home()), "~")
    except OSError:
        pass
    prefs = settings.preferences
    return {
        "version": __version__,
        "python": platform.python_version(),
        "platform": sys.platform,
        "uptime_seconds": int(time.monotonic() - _STARTED),
        "data_dir": _without_home(settings.data_dir),
        "bind_address": f"{settings.host}:{settings.port}",
        "schema_revision": current,
        "schema_up_to_date": current == migrate.head_revision(),
        "database_bytes": size(settings.db_path),
        "backups": {
            "count": len(lean),
            "latest_at": (
                datetime.fromtimestamp(lean[-1].stat().st_mtime, UTC).isoformat() if lean else None
            ),
            "folder_bytes": sum(size(p) or 0 for p in settings.backups_dir.glob("munshi-*")),
        },
        "counts": {
            "artifacts": db.scalar(select(func.count()).select_from(Artifact)) or 0,
            "observations": db.scalar(select(func.count()).select_from(Observation)) or 0,
            "transactions": db.scalar(select(func.count()).select_from(Txn)) or 0,
            "statements": db.scalar(select(func.count()).select_from(Statement)) or 0,
        },
        "sources": {
            "email": len(registry.email),
            "sms": len(registry.sms),
            "statements": len(registry.statements),
            "problems": len(registry.problems),
        },
        "jobs": {"sync": last_run("gmail_sync"), "maintenance": last_run("maintenance")},
        "preferences": {
            "currency": prefs.currency,
            "currencies": list(prefs.currencies),
            "timezone": prefs.timezone,
        },
        "last_start_error": start_error,
    }


@router.get("/data-version", response_model=DataVersion)
def data_version(db: DbSession, _s: BackgroundSession) -> dict[str, str]:
    """A fingerprint of the data, cheap enough to poll: it changes whenever an email or statement
    arrives, a sync or import runs, anything is edited, or the ledger is rebuilt differently.
    The UI polls it and refreshes what it shows when it changes."""
    return {"version": fingerprint.data_version(db)}


@router.get("/freshness")
def freshness(db: DbSession, settings: AppSettings, _s: BackgroundSession) -> dict[str, Any]:
    """How current the numbers are: newest bank alert and SMS, how far statements reach, and
    the last backup with its restore drill. Shown on the Overview so a stopped import or a
    failed backup can't hide behind a convincing dashboard."""
    newest = dict(
        db.execute(
            select(Artifact.source, func.max(Artifact.received_at)).group_by(Artifact.source)
        ).all()
    )
    alerts = [ts for src, ts in newest.items() if src not in ("statement", "sms") and ts]
    run = db.scalar(
        select(JobRun).where(JobRun.job == "maintenance").order_by(JobRun.id.desc()).limit(1)
    )
    lean = sorted(settings.backups_dir.glob("munshi-*.lean"), key=lambda p: p.stat().st_mtime)
    restore_ok = run.stats.get("backup_restore_ok") if run and run.stats else None
    now = datetime.now(UTC)
    latest_alert = max(alerts) if alerts else None
    statements_until = db.scalar(select(func.max(Statement.period_end)))
    missing = backup_mod.missing_daily_backups(settings.backups_dir, today())
    offsite = backup_mod.last_offsite(settings.backups_dir)
    warnings: list[str] = []
    if latest_alert is None or (now - latest_alert).days >= 3:
        since = f"for {(now - latest_alert).days} days" if latest_alert else "yet"
        warnings.append(
            f"No bank alert {since}: auto-import is off or Gmail is disconnected, so "
            "recent payments are missing until you import or upload a statement."
        )
    if statements_until is not None and (today() - statements_until).days > 10:
        warnings.append(
            f"Statements end {(today() - statements_until).days} days ago. Alerts don't cover "
            "every debit (app transfers send none), so upload a newer statement."
        )
    if missing:
        warnings.append(
            f"No daily backup on {len(missing)} of the last 14 days (the PC was off or the app "
            "wasn't running)."
        )
    if offsite is None:
        warnings.append(
            "No backup has ever been copied off this disk. Plug in a drive and run: "
            "munshi backup --out <folder on another drive>"
        )
    elif (now - offsite).days > 45:
        warnings.append(f"Your last off-disk backup was {(now - offsite).days} days ago.")
    return {
        "warnings": warnings,
        "missing_backup_days": [d.isoformat() for d in missing],
        "offsite_backup_at": offsite.isoformat() if offsite else None,
        "latest_alert": latest_alert.isoformat() if latest_alert else None,
        "latest_sms": newest["sms"].isoformat() if newest.get("sms") else None,
        "statements_until": statements_until.isoformat() if statements_until else None,
        "backup": {
            "at": (
                datetime.fromtimestamp(lean[-1].stat().st_mtime, UTC).isoformat() if lean else None
            ),
            "restore_ok": None if restore_ok is None else bool(restore_ok),
            "failed": bool(run and run.status == "error"),
        },
    }
