"""Removing history: everything before a date, with all that depends on it.

Transactions are derived from evidence (alert emails, statement rows), so removing them means
removing the evidence, or a rebuild would bring them back. Statements that span the date are cut
down to the rows from that date (a bank source's ``trim_pdf``, else ``csv_statement.trim``); the
stored statement text keeps
nothing earlier, and re-uploading the same file is still recognised as already uploaded.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Select, delete, func, select
from sqlalchemy.orm import Session

from munshi.domain.layout import Layout
from munshi.domain.timeutil import LOCAL
from munshi.ingest import csv_statement, pdf_statement
from munshi.ingest import statements as statement_parsers
from munshi.intake import statements as stm
from munshi.ledger import pipeline
from munshi.platform.config import Thresholds
from munshi.platform.db import delete_count
from munshi.platform.models import (
    Artifact,
    AuditLog,
    Decision,
    Observation,
    Statement,
    SyncState,
    Txn,
)
from munshi.platform.models.audit import record_audit
from munshi.sources import registry


def delete_before(
    db: Session, cut: date, thresholds: Thresholds | None = None, actor: str = "console"
) -> dict[str, int]:
    """Permanently remove every transaction before ``cut`` (local time) and what depends on it:
    alert emails, statement rows, balance checkpoints, saved answers, change-history entries
    about those transactions. People, accounts and rules stay. Returns counts."""
    lo = datetime.combine(cut, time.min, tzinfo=LOCAL)
    stats = {"transactions_before": _count(db, select(Txn).where(Txn.occurred_at < lo))}

    # 1. Statements: whole ones that end before the date go; the rest are cut at the date.
    stats["statements_removed"] = stats["statements_trimmed"] = 0
    for statement in list(db.scalars(select(Statement))):
        artifact = db.get(Artifact, statement.artifact_id)
        if artifact is None:
            continue
        if statement.period_end is not None and statement.period_end < cut:
            stm.delete_statement(db, statement)
            stats["statements_removed"] += 1
            continue
        if not artifact.body:
            # Restored from a compact backup (rows only): drop its rows before the date instead.
            stats["statements_trimmed"] += _trim_rows(db, artifact.id, cut)
            continue
        if statement_parsers.is_csv_body(artifact.body):
            text = statement_parsers.csv_text(artifact.body)
            trimmed_text = csv_statement.trim(
                text, cut, statement.currency
            )  # raises TrimError: nothing is changed
            if trimmed_text is text:
                continue
            artifact.body = statement_parsers.csv_body(trimmed_text)
        else:
            layout = Layout.from_json(artifact.body)
            bank = next((s for s in registry.statement_sources() if s.detects_pdf(layout)), None)
            trimmed = bank.trim_pdf(layout, cut) if bank else None  # TrimError: nothing changed
            if trimmed is not None:
                if trimmed is layout:
                    continue
                artifact.body = trimmed.to_json()
            else:
                as_csv = pdf_statement.trim(
                    layout, cut, statement.currency
                )  # raises TrimError: nothing changed
                if as_csv is None:
                    continue
                artifact.body = statement_parsers.csv_body(as_csv)
        artifact.sha256 = hashlib.sha256(artifact.body.encode()).hexdigest()
        # external_id keeps the original file's digest: uploading that file again is
        # recognised as already uploaded, so the removed rows can't come back that way.
        stm.reparse(db, statement, artifact)
        stats["statements_trimmed"] += 1

    # 2. Alert emails received before the date, and any earlier claims in later emails.
    emails = Artifact.source != pipeline.STATEMENT_SOURCE
    stats["emails_removed"] = delete_count(
        db, delete(Artifact).where(emails, Artifact.received_at < lo)
    )
    stats["claims_removed"] = delete_count(
        db,
        delete(Observation).where(
            Observation.occurred_at < lo,
            Observation.artifact_id.in_(select(Artifact.id).where(emails)),
        ),
    )
    db.flush()

    # 3. Re-derive the ledger, then drop what pointed at transactions that no longer exist.
    rebuilt = pipeline.rebuild(db, thresholds)
    keys = select(Txn.key)
    stats["answers_removed"] = delete_count(
        db, delete(Decision).where(Decision.txn_key.not_in(keys))
    )
    stats["history_entries_removed"] = delete_count(
        db, delete(AuditLog).where(AuditLog.object_type == "txn", AuditLog.object_id.not_in(keys))
    )

    # 4. A first in-app Gmail sync would otherwise fetch the whole mailbox again.
    state = db.get(SyncState, "gmail")
    if state is None:
        state = SyncState(source="gmail", consecutive_failures=0)
        db.add(state)
    if state.newest_message_at is None or state.newest_message_at < lo:
        state.newest_message_at = lo + timedelta(days=7)  # syncs ask from 7 days before this

    stats["transactions_left"] = rebuilt.transactions
    stats["needs_review"] = rebuilt.needs_review
    record_audit(
        db,
        actor=actor,
        action="data.delete_before",
        object_type="ledger",
        object_id=cut.isoformat(),
        details=stats,
    )
    db.flush()
    return stats


def _count(db: Session, query: Select[Any]) -> int:
    return db.scalar(select(func.count()).select_from(query.subquery())) or 0


def _trim_rows(db: Session, artifact_id: int, cut: date) -> int:
    """Remove a rows-only statement's rows dated before ``cut``. Returns 1 if any went."""
    lo = datetime.combine(cut, time.min, tzinfo=LOCAL)
    gone = db.execute(
        delete(Observation).where(
            Observation.artifact_id == artifact_id, Observation.occurred_at < lo
        )
    )
    return int(bool(gone.rowcount))  # type: ignore[attr-defined]
