import secrets
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from munshi.platform import migrate
from munshi.platform.bootstrap import MissingKeyError, open_database
from munshi.platform.config import Settings
from munshi.platform.db import WrongKeyError, make_engine, make_session_factory, session_scope
from munshi.platform.models import AuditLog, AuthSession
from munshi.platform.models.base import utcnow
from munshi.platform.security.credentials import DB_KEY, MemorySecretStore

MARKER = "plaintext-marker-7f3a"


def test_database_file_is_encrypted(tmp_path: Path, db_key: str) -> None:
    path = tmp_path / "enc.db"
    engine = make_engine(path, db_key)
    migrate.upgrade(engine)
    with session_scope(make_session_factory(engine)) as db:
        db.add(AuditLog(actor="test", action=MARKER))
    engine.dispose()

    raw = path.read_bytes()
    assert not raw.startswith(b"SQLite format 3")
    assert MARKER.encode() not in raw
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(path).execute("SELECT * FROM audit_log").fetchall()


def test_wrong_key_is_rejected(tmp_path: Path, db_key: str) -> None:
    path = tmp_path / "enc.db"
    make_engine(path, db_key).dispose()
    with pytest.raises(WrongKeyError):
        make_engine(path, secrets.token_hex(32))


def test_key_format_validated(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        make_engine(tmp_path / "x.db", "not-a-key")


def test_pragmas(engine: Engine) -> None:
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA synchronous")).scalar() == 2  # FULL


def test_foreign_keys_enforced(engine: Engine) -> None:
    factory = make_session_factory(engine)
    with pytest.raises(IntegrityError), session_scope(factory) as db:
        db.add(AuthSession(token_hash="h", user_id=999, csrf_token="c", expires_at=utcnow()))


def test_naive_datetimes_rejected(engine: Engine) -> None:
    factory = make_session_factory(engine)
    with pytest.raises(Exception, match="naive datetime"), session_scope(factory) as db:
        db.add(AuditLog(actor="a", action="b", at=datetime(2026, 1, 1)))  # noqa: DTZ001


def test_datetimes_come_back_aware(engine: Engine) -> None:
    factory = make_session_factory(engine)
    with session_scope(factory) as db:
        db.add(AuditLog(actor="a", action="b"))
    with session_scope(factory) as db:
        row = db.query(AuditLog).one()
        assert row.at.tzinfo is not None


def test_migrations_at_head_and_match_models(engine: Engine) -> None:
    assert migrate.current_revision(engine) == migrate.head_revision()
    assert migrate.schema_drift(engine) == []


def test_downgrade_then_upgrade(engine: Engine) -> None:
    migrate.downgrade(engine, "base")
    assert migrate.current_revision(engine) is None
    migrate.upgrade(engine)
    assert migrate.schema_drift(engine) == []


class TestBootstrap:
    def test_creates_key_on_first_run_and_reuses_it(self, tmp_path: Path) -> None:
        settings = Settings(data_dir=tmp_path / "data")
        store = MemorySecretStore()
        open_database(settings, store).dispose()
        key = store.get(DB_KEY)
        assert key is not None
        open_database(settings, store).dispose()
        assert store.get(DB_KEY) == key

    def test_existing_db_without_key_is_not_silently_replaced(self, tmp_path: Path) -> None:
        settings = Settings(data_dir=tmp_path / "data")
        open_database(settings, MemorySecretStore()).dispose()
        with pytest.raises(MissingKeyError):
            open_database(settings, MemorySecretStore())
