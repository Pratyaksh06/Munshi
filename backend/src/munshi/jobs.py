"""Background synchronisation.

A single daemon thread wakes every minute. Gmail sync runs when it is due (every
``sync_interval_hours``), when requested manually, or right after the laptop wakes from sleep if
a run was missed while asleep. Failures back off exponentially; an auth failure stops retrying
until the user reconnects.

Once a day the same thread writes an encrypted backup copy of the database and purges expired
sessions and old job runs (``run_maintenance``).
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.domain.timeutil import LOCAL
from munshi.ingest import gmail
from munshi.intake import lean_backup
from munshi.ledger import pipeline
from munshi.platform import backup
from munshi.platform.config import Settings, Thresholds
from munshi.platform.db import delete_count, session_scope
from munshi.platform.models import AuditLog, JobRun, SyncState
from munshi.platform.models.auth import AuthSession
from munshi.platform.security.credentials import DB_KEY, SecretStore

log = logging.getLogger(__name__)

GMAIL = "gmail"
OVERLAP = timedelta(days=7)  # re-ask for recent mail to catch delayed alerts
SYNC_PAGE = 100  # mails stored per transaction


def sync_state(db: Session, source: str = GMAIL) -> SyncState:
    state = db.get(SyncState, source)
    if state is None:
        state = SyncState(source=source, consecutive_failures=0)
        db.add(state)
        db.flush()
    return state


def run_gmail_sync(
    factory: sessionmaker[Session],
    store: SecretStore,
    trigger: str,
    fetcher: Callable[[SecretStore, datetime | None], Iterable[gmail.RawMail]] = gmail.fetch,
    thresholds: Thresholds | None = None,
) -> dict[str, int]:
    now = datetime.now(UTC)
    with session_scope(factory) as db:
        state = sync_state(db)
        state.last_attempt_at = now
        after = state.newest_message_at - OVERLAP if state.newest_message_at else None
        run = JobRun(job="gmail_sync", trigger=trigger, started_at=now, status="running")
        db.add(run)
        db.flush()
        run_id = run.id

    stats = {"fetched": 0, "new": 0}
    newest: datetime | None = None
    try:
        # Mail is downloaded a page at a time *outside* any transaction, then stored in a short
        # one: a write transaction holds the database's write lock, and the network is slow.
        for page in itertools.batched(fetcher(store, after), SYNC_PAGE):
            with session_scope(factory) as db:
                for mail in page:
                    stats["fetched"] += 1
                    outcome = intake.ingest_email(
                        db,
                        source="gmail_api",
                        external_id=mail.message_id,
                        sender=mail.sender,
                        subject=mail.subject,
                        body=mail.body,
                        received_at=mail.received_at,
                        verified=mail.verified,
                        authentication_results=mail.authentication_results,
                    )
                    stats["new"] += int(outcome.created)
                    if newest is None or mail.received_at > newest:
                        newest = mail.received_at
        with session_scope(factory) as db:
            rebuilt = pipeline.rebuild(db, thresholds)
            stats["transactions"] = rebuilt.transactions
            stats["needs_review"] = rebuilt.needs_review
    except Exception as exc:
        log.exception("gmail sync failed")
        with session_scope(factory) as db:
            state = sync_state(db)
            state.consecutive_failures += 1
            state.last_error = f"{type(exc).__name__}: {str(exc)[:180]}"
            state.needs_reconnect = gmail.is_auth_failure(exc)
            failed = db.get(JobRun, run_id)
            if failed is not None:
                failed.status, failed.finished_at = "error", datetime.now(UTC)
                failed.error, failed.stats = state.last_error, stats
        raise
    with session_scope(factory) as db:
        state = sync_state(db)
        state.last_success_at = datetime.now(UTC)
        state.consecutive_failures = 0
        state.needs_reconnect = False
        state.last_error = None
        if newest is not None and (
            state.newest_message_at is None or newest > state.newest_message_at
        ):
            state.newest_message_at = newest
        done = db.get(JobRun, run_id)
        if done is not None:
            done.status, done.finished_at, done.stats = "ok", datetime.now(UTC), stats
    log.info("gmail sync finished: %d fetched, %d new", stats["fetched"], stats["new"])
    return stats


JOB_RUN_RETENTION = timedelta(days=180)
FAILED_LOGIN_RETENTION = timedelta(days=365)


def purge_old_rows(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Delete expired login sessions, job runs older than 180 days and failed-login records older
    than a year. Every other audit entry is kept: it is the history of your changes."""
    now = now or datetime.now(UTC)
    sessions = delete_count(db, delete(AuthSession).where(AuthSession.expires_at < now))
    runs = delete_count(db, delete(JobRun).where(JobRun.started_at < now - JOB_RUN_RETENTION))
    failed = delete_count(
        db,
        delete(AuditLog).where(
            AuditLog.action == "auth.login_failed", AuditLog.at < now - FAILED_LOGIN_RETENTION
        ),
    )
    return {"expired_sessions": sessions, "old_job_runs": runs, "old_failed_logins": failed}


def run_maintenance(
    settings: Settings, factory: sessionmaker[Session], store: SecretStore
) -> dict[str, int]:
    """Daily housekeeping: a compact encrypted backup, restored in a throwaway database to prove
    it works, then purge rows past retention. (Full copies are made before migrations and other
    risky changes; older daily full copies are pruned.)"""
    started = datetime.now(UTC)
    stats: dict[str, int] = {}
    status, error = "ok", None
    try:
        key = store.get(DB_KEY)
        if key is None:
            raise RuntimeError("database key not in the credential store")
        engine: Engine = factory.kw["bind"]
        drill = lean_backup.daily(
            engine,
            key,
            settings.backups_dir,
            settings.backup_retention_days,
            settings.thresholds,
        )
        stats["backup_written"] = int(drill is not None)
        if drill is not None:
            stats["backup_restore_ok"] = int(drill.ok)
            if not drill.ok:
                raise RuntimeError(f"today's backup failed its restore drill: {drill.detail}")
        backup.prune(
            settings.backups_dir, settings.backup_retention_days, datetime.now(LOCAL).date()
        )
        with session_scope(factory) as db:
            stats.update(purge_old_rows(db))
    except Exception as exc:
        log.exception("daily maintenance failed")
        status, error = "error", f"{type(exc).__name__}: {str(exc)[:180]}"
    try:
        with session_scope(factory) as db:
            db.add(
                JobRun(
                    job="maintenance",
                    trigger="schedule",
                    started_at=started,
                    finished_at=datetime.now(UTC),
                    status=status,
                    stats=stats,
                    error=error,
                )
            )
    except Exception:  # e.g. the database stayed locked: the run just goes unrecorded
        log.exception("could not record the maintenance run")
    return stats


def record_import(factory: sessionmaker[Session], stats: dict[str, int]) -> None:
    now = datetime.now(UTC)
    with session_scope(factory) as db:
        db.add(
            JobRun(
                job="email_import",
                trigger="import",
                started_at=now,
                finished_at=now,
                status="ok",
                stats=stats,
            )
        )


class Scheduler:
    def __init__(self, settings: Settings, factory: sessionmaker[Session], store: SecretStore):
        self.settings = settings
        self.factory = factory
        self.store = store
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._manual = False
        self._thread: threading.Thread | None = None
        self._maintained: date | None = None
        self.running = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def trigger(self) -> bool:
        """Request a sync now. Returns False if one is already running."""
        if self.running or not gmail.is_connected(self.store):
            return False
        self._manual = True
        self._wake.set()
        return True

    def _due(self) -> tuple[bool, str]:
        if not gmail.is_connected(self.store):
            return False, ""
        if self._manual:
            return True, "manual"
        with session_scope(self.factory) as db:
            state = sync_state(db)
            interval = timedelta(hours=self.settings.sync_interval_hours)
            now = datetime.now(UTC)
            if state.consecutive_failures:
                backoff = min(
                    timedelta(minutes=5) * 2 ** (state.consecutive_failures - 1), interval
                )
                if state.needs_reconnect:
                    return False, ""  # Google refused the token: the user must reconnect
                last = state.last_attempt_at or now
                return now - last >= backoff, "retry"
            if state.last_success_at is None:
                return True, "schedule"
            return now - state.last_success_at >= interval, "schedule"

    def _loop(self) -> None:
        last_wall, last_mono = time.time(), time.monotonic()
        while not self._stop.is_set():
            self._wake.wait(timeout=60)
            self._wake.clear()
            if self._stop.is_set():
                return
            wall, mono = time.time(), time.monotonic()
            asleep = (wall - last_wall) - (mono - last_mono)
            last_wall, last_mono = wall, mono
            try:
                self._tick(asleep)
            except Exception:  # nothing may end this thread: it is the only scheduler there is
                log.exception("scheduler tick failed")

    def _tick(self, asleep: float) -> None:
        today = datetime.now(UTC).astimezone().date()
        if self._maintained != today:
            self._maintained = today  # once a day, even if it failed (logged)
            with self._lock:
                run_maintenance(self.settings, self.factory, self.store)
        due, reason = self._due()
        if asleep > 120 and due:
            reason = "catch_up"
            log.info("woke from sleep (about %.0f min); catching up", asleep / 60)
        if not due:
            return
        with self._lock:
            self.running, self._manual = True, False
            try:
                run_gmail_sync(
                    self.factory, self.store, reason, thresholds=self.settings.thresholds
                )
            except Exception:  # already logged and recorded in job_run
                log.debug("sync attempt failed; will retry with backoff")
            finally:
                self.running = False
