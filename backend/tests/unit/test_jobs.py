"""The background scheduler and Gmail sync."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from google.auth.exceptions import RefreshError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake, jobs
from munshi.ingest import gmail
from munshi.ledger import pipeline
from munshi.platform.config import Settings
from munshi.platform.db import session_scope
from munshi.platform.models import Artifact, JobRun, SyncState
from munshi.platform.security.credentials import MemorySecretStore

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _mail(n: int, auth: str | None = None) -> gmail.RawMail:
    return gmail.RawMail(
        message_id=f"m{n}",
        sender="no-reply@examplebank.test",
        subject=f"Alert {n}",
        body="nothing a parser knows",
        received_at=NOW + timedelta(minutes=n),
        authentication_results=auth,
    )


def _connected() -> MemorySecretStore:
    store = MemorySecretStore()
    store.set(gmail.TOKEN_NAME, "{}")
    return store


def test_mail_is_downloaded_outside_any_write_transaction(
    session_factory: sessionmaker[Session],
) -> None:
    """While the next page is fetched, another writer must be able to write at once. (If the
    sync held its transaction open, this write would wait out the 15 s busy timeout and fail.)"""
    wrote_while_fetching: list[bool] = []

    def fetcher(_store: object, _after: object) -> Iterator[gmail.RawMail]:
        for n in range(jobs.SYNC_PAGE + 5):
            if n == jobs.SYNC_PAGE:  # the second page is about to be downloaded
                with session_scope(session_factory) as other:
                    other.add(JobRun(job="probe", trigger="test"))
                wrote_while_fetching.append(True)
            yield _mail(n)

    stats = jobs.run_gmail_sync(session_factory, _connected(), "manual", fetcher=fetcher)
    assert wrote_while_fetching == [True]
    assert stats["fetched"] == stats["new"] == jobs.SYNC_PAGE + 5
    with session_factory() as db:
        assert len(db.scalars(select(Artifact)).all()) == jobs.SYNC_PAGE + 5
        state = db.get(SyncState, jobs.GMAIL)
        assert state is not None and state.consecutive_failures == 0


def test_a_refused_token_stops_retries_until_reconnected(
    session_factory: sessionmaker[Session], settings: Settings
) -> None:
    def refused(_store: object, _after: object) -> Iterator[gmail.RawMail]:
        raise RefreshError("invalid_grant")
        yield  # pragma: no cover

    store = _connected()
    with pytest.raises(RefreshError):
        jobs.run_gmail_sync(session_factory, store, "schedule", fetcher=refused)
    scheduler = jobs.Scheduler(settings, session_factory, store)
    with session_factory() as db:
        state = db.get(SyncState, jobs.GMAIL)
        assert state is not None and state.needs_reconnect
    assert scheduler._due() == (False, "")
    # Connecting again asks for a sync at once, which clears the flag.
    assert scheduler.trigger() is True
    assert scheduler._due() == (True, "manual")
    jobs.run_gmail_sync(session_factory, store, "manual", fetcher=lambda *_: iter([]))
    with session_factory() as db:
        state = db.get(SyncState, jobs.GMAIL)
        assert state is not None and not state.needs_reconnect


def test_other_failures_keep_retrying(session_factory: sessionmaker[Session]) -> None:
    def broken(_store: object, _after: object) -> Iterator[gmail.RawMail]:
        raise OSError("network down")
        yield  # pragma: no cover

    with pytest.raises(OSError, match="network down"):
        jobs.run_gmail_sync(session_factory, _connected(), "schedule", fetcher=broken)
    with session_factory() as db:
        state = db.get(SyncState, jobs.GMAIL)
        assert state is not None and not state.needs_reconnect and state.consecutive_failures == 1


def test_a_sync_request_is_refused_when_gmail_is_not_connected(
    session_factory: sessionmaker[Session], settings: Settings
) -> None:
    scheduler = jobs.Scheduler(settings, session_factory, MemorySecretStore())
    assert scheduler.trigger() is False
    assert scheduler._manual is False  # nothing is left queued for a later connection


def test_the_scheduler_thread_survives_a_failing_tick(
    session_factory: sessionmaker[Session], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduler = jobs.Scheduler(settings, session_factory, MemorySecretStore())
    calls: list[int] = []

    def tick(_asleep: float) -> None:
        calls.append(1)
        scheduler._wake.set()
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        scheduler.stop()

    monkeypatch.setattr(scheduler, "_tick", tick)
    scheduler._wake.set()
    scheduler._loop()  # returns only when stopped; a crash would have escaped as an exception
    assert len(calls) == 2


def test_maintenance_that_cannot_record_itself_does_not_raise(
    session_factory: sessionmaker[Session],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = jobs.session_scope
    seen = {"n": 0}

    def flaky(factory: sessionmaker[Session]):  # type: ignore[no-untyped-def]
        seen["n"] += 1
        if seen["n"] >= 2:  # the closing "record the run" write
            raise RuntimeError("database is locked")
        return real(factory)

    monkeypatch.setattr(jobs, "session_scope", flaky)
    # No key in the store: the backup step fails and is recorded as an error, then recording fails.
    stats = jobs.run_maintenance(settings, session_factory, MemorySecretStore())
    assert stats == {}


# ---------------------------------------------------------------- sender check on stored mail


def _stored(session_factory: sessionmaker[Session], auth: str | None, verified: bool) -> int:
    with session_scope(session_factory) as db:
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id="x1",
            sender="no-reply@examplebank.test",
            subject="s",
            body="b",
            received_at=NOW,
            verified=verified,
            authentication_results=auth,
        )
        return db.scalars(select(Artifact.id)).one()


PASS = "mx.google.com; dmarc=pass header.from=examplebank.test"
FAIL = "mx.google.com; dmarc=fail header.from=examplebank.test"


def test_reparse_applies_a_stricter_sender_check_to_stored_mail(
    session_factory: sessionmaker[Session],
) -> None:
    artifact_id = _stored(session_factory, FAIL, verified=True)  # an old, too-lenient verdict
    with session_scope(session_factory) as db:
        intake.reparse_all(db)
    with session_factory() as db:
        artifact = db.get(Artifact, artifact_id)
        assert artifact is not None and artifact.status == pipeline.UNVERIFIED


def test_reparse_releases_mail_whose_header_does_pass(
    session_factory: sessionmaker[Session],
) -> None:
    artifact_id = _stored(session_factory, PASS, verified=False)
    with session_scope(session_factory) as db:
        intake.reparse_all(db)
    with session_factory() as db:
        artifact = db.get(Artifact, artifact_id)
        assert artifact is not None and artifact.status != pipeline.UNVERIFIED


def test_mail_with_no_stored_header_keeps_its_old_verdict(
    session_factory: sessionmaker[Session],
) -> None:
    artifact_id = _stored(session_factory, None, verified=False)
    with session_scope(session_factory) as db:
        intake.reparse_all(db)
    with session_factory() as db:
        artifact = db.get(Artifact, artifact_id)
        assert artifact is not None and artifact.status == pipeline.UNVERIFIED
