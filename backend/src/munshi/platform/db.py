"""Encrypted SQLite (SQLCipher) engine and session factory."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import sqlcipher3
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session, sessionmaker

_HEX_KEY = re.compile(r"[0-9a-f]{64}")
WRITE_OPTION = "ft_write"


class WrongKeyError(Exception):
    """The database exists but cannot be opened with the supplied key."""


def make_engine(db_path: Path, key_hex: str) -> Engine:
    """Open (or create) the encrypted database at ``db_path``.

    ``key_hex`` is a 256-bit raw key as 64 lowercase hex characters. It is passed to SQLCipher
    as a raw key, so no passphrase derivation is involved.
    """
    if not _HEX_KEY.fullmatch(key_hex):
        raise ValueError("database key must be 64 lowercase hex characters")

    engine = create_engine(f"sqlite:///{db_path}", module=sqlcipher3)

    @event.listens_for(engine, "connect")
    def _configure(dbapi_conn: Any, _record: Any) -> None:
        # PRAGMA key must be the first statement on a new connection.
        cursor = dbapi_conn.cursor()
        cursor.execute(f"PRAGMA key = \"x'{key_hex}'\"")
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA journal_mode = WAL")
        # Financial data: durability over write speed.
        cursor.execute("PRAGMA synchronous = FULL")
        cursor.execute("PRAGMA busy_timeout = 15000")
        cursor.close()
        # Let SQLAlchemy own transaction boundaries (needed for correct SAVEPOINT behaviour).
        dbapi_conn.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin(conn: Any) -> None:
        # Writers take the write lock up front (IMMEDIATE), so concurrent writers queue
        # (busy_timeout) instead of failing with "database is locked" when a read transaction
        # later writes. Readers (see ``reader``) use a plain BEGIN: in WAL mode they never wait
        # for a writer, so a long rebuild or PDF upload doesn't stall the dashboard.
        writes = conn.get_execution_options().get(WRITE_OPTION, True)
        conn.exec_driver_sql("BEGIN IMMEDIATE" if writes else "BEGIN")

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT count(*) FROM sqlite_master")).scalar_one()
    except DatabaseError as exc:
        engine.dispose()
        raise WrongKeyError(f"cannot open {db_path}: wrong key or not a database") from exc
    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def reader(factory: sessionmaker[Session]) -> Session:
    """A session for mostly-read work: its transactions start without the write lock.

    It may still write (the first write then waits for the lock), but a write that races
    another writer can fail with "database is locked"; keep such writes best-effort.
    """
    engine = factory.kw["bind"]
    return factory(bind=engine.execution_options(**{WRITE_OPTION: False}))


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Transactional scope: commit on success, roll back on any exception."""
    session = factory()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def delete_count(db: Session, statement: Any) -> int:
    """Run a DELETE and say how many rows it removed."""
    return int(db.execute(statement).rowcount)  # type: ignore[attr-defined]


# ---------------------------------------------------------------- one currency at a time
#
# Amounts in different currencies are never added together. A session that has a currency in its
# ``info`` sees only that currency's rows (transactions, accounts, holdings, loans, budgets,
# statements and balances): every query in the ledger code is narrowed here, in one place, so no
# report can forget to. Without it (ingest, rebuilds, backups) a session sees everything.

CURRENCY_KEY = "currency"


def scope_to_currency(db: Session, currency: str | None) -> None:
    """Narrow what ``db`` sees to one currency (``None`` lifts it)."""
    if currency is None:
        db.info.pop(CURRENCY_KEY, None)
    else:
        db.info[CURRENCY_KEY] = currency


@event.listens_for(Session, "do_orm_execute")
def _only_this_currency(state: Any) -> None:
    currency = state.session.info.get(CURRENCY_KEY)
    if not currency or not state.is_select or state.is_column_load or state.is_relationship_load:
        return
    from sqlalchemy.orm import with_loader_criteria

    from munshi.platform import models

    scoped = (
        models.Txn,
        models.Observation,
        models.Account,
        models.Statement,
        models.BalanceCheckpoint,
        models.Holding,
        models.LoanAccount,
        models.Budget,
    )
    state.statement = state.statement.options(
        *(with_loader_criteria(m, m.currency == currency, include_aliases=True) for m in scoped)
    )
