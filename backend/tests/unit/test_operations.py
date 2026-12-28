"""Backups, recovery, startup safety, logging and untrusted input ."""

from __future__ import annotations

import base64
import json
import logging
import secrets
import time
from datetime import UTC, date, datetime, timedelta
from multiprocessing.connection import Connection
from pathlib import Path

import pytest
import statement_samples as ss
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from munshi import cli
from munshi.ingest import gmail, pdf_layout
from munshi.jobs import purge_old_rows, run_maintenance
from munshi.platform import backup, migrate
from munshi.platform.config import Settings
from munshi.platform.db import make_engine, make_session_factory
from munshi.platform.logging_setup import RedactingFilter
from munshi.platform.models import JobRun
from munshi.platform.models.auth import AppUser, AuthSession
from munshi.platform.security import auth
from munshi.platform.security.auth import authenticate, create_initial_user, setup_code_matches
from munshi.platform.security.credentials import DB_KEY, MemorySecretStore


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> MemorySecretStore:
    memory = MemorySecretStore()
    monkeypatch.setattr(cli, "KeyringSecretStore", lambda _service: memory)
    return memory


# ---------------------------------------------------------------- backups


def test_daily_backup_opens_with_the_key_and_old_copies_are_pruned(
    engine: Engine, db_key: str, tmp_path: Path
) -> None:
    folder = tmp_path / "backups"
    folder.mkdir()
    old = folder / "munshi-20260901.db"
    old.write_bytes(b"old")
    manual = folder / "pre-2026-10-13"
    manual.mkdir()
    made = backup.daily_backup(engine, db_key, folder, 14, today=date(2026, 10, 15))
    assert made == folder / "munshi-20261015.db"
    assert not old.exists() and manual.exists()  # only daily copies are pruned
    assert backup.daily_backup(engine, db_key, folder, 14, today=date(2026, 10, 15)) is None
    copy = make_engine(made, db_key)
    try:
        with copy.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM alembic_version")).scalar_one() == 1
    finally:
        copy.dispose()
    assert sorted(p.name for p in folder.iterdir()) == ["munshi-20261015.db", "pre-2026-10-13"]


def test_maintenance_backs_up_and_purges(
    session_factory: sessionmaker[Session], db_key: str, settings: Settings
) -> None:
    store = MemorySecretStore()
    store.set(DB_KEY, db_key)
    now = datetime.now(UTC)
    with session_factory() as db:
        user = create_initial_user(db, "me", "correct horse battery")
        db.add(
            AuthSession(
                token_hash="x" * 64,
                user_id=user.id,
                csrf_token="c",
                created_at=now - timedelta(days=2),
                last_seen_at=now - timedelta(days=2),
                expires_at=now - timedelta(days=1),
            )
        )
        db.add(JobRun(job="gmail_sync", trigger="schedule", started_at=now - timedelta(days=200)))
        db.commit()
    stats = run_maintenance(settings, session_factory, store)
    assert stats == {
        "backup_written": 1,
        "backup_restore_ok": 1,
        "expired_sessions": 1,
        "old_job_runs": 1,
        "old_failed_logins": 0,
    }
    assert len(list(settings.backups_dir.glob("munshi-*.lean"))) == 1
    with session_factory() as db:
        assert db.scalars(select(AuthSession)).all() == []
        assert [r.job for r in db.scalars(select(JobRun))] == ["maintenance"]
        assert purge_old_rows(db) == {
            "expired_sessions": 0,
            "old_job_runs": 0,
            "old_failed_logins": 0,
        }


def test_backup_command_writes_a_standalone_copy(
    tmp_path: Path, store: MemorySecretStore, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    assert cli._cmd_init(settings) == 0
    out = tmp_path / "usb"
    assert cli._cmd_backup(settings, tmp_path / "missing") == 1
    out.mkdir()
    assert cli._cmd_backup(settings, out) == 0
    (copy,) = out.iterdir()
    assert copy.name.startswith("munshi-backup-")
    key = store.get(DB_KEY)
    assert key is not None
    make_engine(copy, key).dispose()


def test_snapshot_before_a_pending_migration(
    tmp_path: Path, db_key: str, store: MemorySecretStore
) -> None:
    store.set(DB_KEY, db_key)
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    eng = make_engine(settings.db_path, db_key)
    try:
        migrate.upgrade(eng, "6c7b6e64f99c")  # an older schema: a migration is pending
        cli._snapshot_before_changes(settings, store, eng)
        (snap,) = settings.backups_dir.glob("pre-migrate-6c7b6e64f99c-*.db")
        migrate.upgrade(eng)
        cli._snapshot_before_changes(settings, store, eng)  # nothing pending: no new copy
        assert len(list(settings.backups_dir.iterdir())) == 1
    finally:
        eng.dispose()
    make_engine(snap, db_key).dispose()


# ---------------------------------------------------------------- recovery & setup


def test_restore_key_checks_before_storing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    right = secrets.token_hex(32)
    make_engine(settings.db_path, right).dispose()
    store = MemorySecretStore()
    typed = iter([secrets.token_hex(32), right])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: next(typed))
    assert cli._cmd_restore_key(settings, store) == 1
    assert store.get(DB_KEY) is None
    assert "does not open" in capsys.readouterr().err
    assert cli._cmd_restore_key(settings, store) == 0  # a second attempt is not refused
    assert store.get(DB_KEY) == right


def test_init_prints_a_setup_code_and_import_status_reports_gmail(
    tmp_path: Path, store: MemorySecretStore, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    assert cli._cmd_init(settings) == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("Setup code"))
    assert setup_code_matches(store, line.rsplit(" ", 1)[1])
    assert cli._cmd_import_status(settings) == 0
    assert json.loads(capsys.readouterr().out)["gmail_sync_connected"] is False


def test_reset_password_from_the_console(
    tmp_path: Path, store: MemorySecretStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    cli._cmd_init(settings)
    key = store.get(DB_KEY)
    assert key is not None
    eng = make_engine(settings.db_path, key)
    factory = make_session_factory(eng)
    with factory() as db:
        create_initial_user(db, "me", "forgotten password!")
        db.commit()
    typed = iter(["a brand new password", "a brand new password"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt: next(typed))
    assert cli._cmd_reset_password(settings) == 0
    with factory() as db:
        assert authenticate(db, "me", "a brand new password") is not None
        assert db.scalar(select(AppUser)) is not None
    eng.dispose()


def test_startup_failure_reason_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    calls = iter([RuntimeError("migration 1234567890 failed for a/c XXXX4321"), None])

    def fake_serve(_settings: Settings) -> None:
        exc = next(calls)
        if exc:
            raise exc

    monkeypatch.setattr(cli, "_serve_once", fake_serve)
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)
    assert cli._cmd_serve(settings) == 0
    reason = settings.start_error_file.read_text(encoding="utf-8")
    assert "RuntimeError: migration" in reason
    assert "4321" not in reason and "1234567890" not in reason


# ---------------------------------------------------------------- logs


def test_tracebacks_are_redacted(caplog: pytest.LogCaptureFixture) -> None:
    error = IntegrityError(
        "UPDATE txn SET person_id=? WHERE txn.id = ?", (99999, "RAHUL MEHTA 4111"), Exception("FK")
    )
    try:
        raise error
    except IntegrityError:
        record = logging.getLogger("t").makeRecord(
            "t", logging.ERROR, __file__, 1, "request failed", None, __import__("sys").exc_info()
        )
    RedactingFilter().filter(record)
    out = logging.Formatter().format(record)
    assert "IntegrityError" in out and "UPDATE txn SET person_id" in out
    assert "99999" not in out and "RAHUL MEHTA" not in out
    assert "[parameters: <redacted>]" in out


# ---------------------------------------------------------------- untrusted input


def _slow_worker(conn: Connection, _data: bytes, _password: str | None) -> None:
    time.sleep(120)


def test_pdf_reading_is_killed_after_the_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_layout, "_WORKER", _slow_worker)
    started = time.monotonic()
    with pytest.raises(pdf_layout.PdfError, match="too long"):
        pdf_layout.extract(b"%PDF-1.4 whatever", timeout=2)
    assert time.monotonic() - started < 20


def test_pdf_is_read_in_a_worker() -> None:
    layout = pdf_layout.extract(ss.to_pdf(ss.september()))
    assert any(w.text == "Opening" or w.text.startswith("UPI") for w in layout.pages[0])
    with pytest.raises(pdf_layout.PdfError, match="not a PDF"):
        pdf_layout.extract(b"hello")


def _message(auth: str | list[str] | None) -> dict[str, object]:
    headers = [{"name": "From", "value": "Example Bank <alerts@examplebank.test>"}]
    for value in [auth] if isinstance(auth, str) else (auth or []):
        headers.append({"name": "Authentication-Results", "value": value})
    body = base64.urlsafe_b64encode(b"hello").decode()
    return {
        "id": "m1",
        "internalDate": "1790000000000",
        "payload": {"mimeType": "text/plain", "headers": headers, "body": {"data": body}},
    }


@pytest.mark.parametrize(
    ("auth", "verified"),
    [
        (
            "mx.google.com; dkim=pass; spf=pass; dmarc=pass (p=REJECT) header.from=examplebank.test",
            True,
        ),
        ("mx.google.com; dmarc=fail (p=REJECT) header.from=examplebank.test", False),
        ("mx.google.com; dmarc=pass (p=NONE) header.from=evil.example", False),
        (None, False),
    ],
)
def test_gmail_dmarc_verdict(auth: str | None, verified: bool) -> None:
    mail = gmail.to_raw_mail(_message(auth))
    assert mail is not None and mail.verified is verified


FORGED = "evil.example; dmarc=pass header.from=examplebank.test"
GENUINE_FAIL = "mx.google.com; dmarc=fail (p=NONE) header.from=examplebank.test"


@pytest.mark.parametrize(
    "auth",
    [
        FORGED,  # a header the sender wrote themselves
        "examplebank.test; dmarc=pass header.from=examplebank.test",
        [GENUINE_FAIL, FORGED],  # Gmail's real verdict is a fail; the forgery must not win
        [FORGED, GENUINE_FAIL],
        "mx.google.com; dmarc=fail header.from=evil.example; x=y dmarc=pass header.from=examplebank.test",
        "mx.google.com; dmarc=pass header.from=com",  # a parent domain is not the sender's domain
        "mx.google.com; dmarc=pass header.from=evilexamplebank.test",
    ],
)
def test_gmail_dmarc_ignores_forged_or_loose_results(auth: str | list[str]) -> None:
    mail = gmail.to_raw_mail(_message(auth))
    assert mail is not None and mail.verified is False


def test_gmail_dmarc_uses_the_trusted_header_among_several() -> None:
    genuine = "mx.google.com; dmarc=pass (p=REJECT) header.from=examplebank.test"
    mail = gmail.to_raw_mail(_message([FORGED, genuine]))
    assert mail is not None and mail.verified is True


def test_eml_import_keeps_only_the_topmost_authentication_results(tmp_path: Path) -> None:
    from munshi.ingest import eml

    path = tmp_path / "m.eml"
    path.write_text(
        "Authentication-Results: mx.example.net; dmarc=fail header.from=examplebank.test\r\n"
        "Authentication-Results: forged; dmarc=pass header.from=examplebank.test\r\n"
        "From: alerts@examplebank.test\r\nSubject: s\r\nDate: Mon, 01 Jan 2026 10:00:00 +0000\r\n"
        "Message-ID: <1@x>\r\n\r\nbody\r\n"
    )
    item = eml.read_eml(path)
    assert "forged" not in item["authentication_results"]
    assert gmail.dmarc_passed(item["authentication_results"], "alerts@examplebank.test") is False


def test_purge_drops_old_failed_logins_but_keeps_the_history_of_changes(
    session_factory: sessionmaker[Session],
) -> None:
    from munshi.platform.models.audit import AuditLog

    now = datetime(2026, 12, 21, tzinfo=UTC)
    old = now - timedelta(days=400)
    with session_factory() as db:
        for action, at in (
            ("auth.login_failed", old),
            ("auth.login_failed", now - timedelta(days=1)),
            ("txn.update", old),
        ):
            db.add(AuditLog(actor="x", action=action, at=at))
        db.commit()
        assert purge_old_rows(db, now)["old_failed_logins"] == 1
        db.commit()
        left = sorted((a.action, a.at.date().isoformat()) for a in db.scalars(select(AuditLog)))
        assert left == [("auth.login_failed", "2026-12-20"), ("txn.update", "2025-11-16")]


def test_invented_usernames_cannot_push_out_or_reset_the_owners_throttle(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from conftest import SETUP

    from munshi.api.routes_auth import UNKNOWN_BUCKETS

    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    throttle = client.app.state.login_throttle  # type: ignore[attr-defined]
    bad = {"username": "me", "password": "wrong password!"}
    for _ in range(5):
        assert client.post("/api/auth/login", json=bad).status_code == 401
    # Hashing each invented name at full cost can outlast the 30 second wait under test.
    cheap = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    monkeypatch.setattr(auth, "_hasher", cheap)
    for i in range(300):  # a flood of invented names
        client.post(
            "/api/auth/login", json={"username": f"ghost{i}", "password": "wrong password!"}
        )
    assert "me" in throttle._by_name
    assert len(throttle._by_name) <= UNKNOWN_BUCKETS + 1  # invented names can't grow it
    assert client.post("/api/auth/login", json=user).status_code == 429  # still throttled


def test_throttle_survives_concurrent_use() -> None:
    import threading

    from munshi.api.routes_auth import LoginThrottle

    throttle = LoginThrottle()
    errors: list[BaseException] = []

    def hammer(n: int) -> None:
        try:
            for i in range(500):
                throttle.record_failure(f"u{n}-{i % 50}")
                throttle.retry_after(f"u{n}-{i % 50}")
                throttle.reset(f"u{(n + 1) % 4}-{i % 50}")
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=hammer, args=(n,)) for n in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
