"""Storing alerts and statements as artifacts and parsing them into observations."""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from munshi.domain.parsed import EmailMessage, ParseResult, StatementResult
from munshi.domain.text import normalize_name
from munshi.domain.timeutil import LOCAL, midday
from munshi.ingest import alert_email, gmail, sms
from munshi.ingest import statements as statement_parsers
from munshi.ledger import manual
from munshi.ledger.pipeline.common import STATEMENT_SOURCE, UNVERIFIED
from munshi.ledger.pipeline.context import self_person
from munshi.platform.models import Artifact, BalanceCheckpoint, Observation, Statement
from munshi.sources import registry

log = logging.getLogger("munshi.intake")


# Artifacts that never came by email: they have no sender to authenticate.
_NOT_MAIL = frozenset({STATEMENT_SOURCE, manual.SOURCE, sms.SOURCE})


@dataclass
class IngestOutcome:
    created: bool
    status: str
    template: str | None = None


def ingest_email(
    db: Session,
    *,
    source: str,
    external_id: str,
    sender: str,
    subject: str,
    body: str,
    received_at: datetime,
    verified: bool = True,
    authentication_results: str | None = None,
) -> IngestOutcome:
    """Store one email as an artifact and parse it. Re-ingesting the same id is a no-op.

    ``verified=False`` (the mail failed sender authentication, e.g. no DMARC pass) keeps the
    email as evidence but never parses it into transactions: it could be a spoofed alert.
    ``authentication_results`` (the receiving server's header) is kept so ``reparse_all`` can
    judge the sender again when the rules change.
    """
    existing = db.scalar(select(Artifact).where(Artifact.external_id == external_id))
    if existing is not None:
        return IngestOutcome(False, existing.status, existing.template)
    artifact = Artifact(
        source=source,
        external_id=external_id,
        sender=sender.strip().lower(),
        subject=subject[:512],
        received_at=received_at,
        sha256=hashlib.sha256(body.encode()).hexdigest(),
        body=body,
        authentication_results=authentication_results,
    )
    if not verified:
        artifact.status = UNVERIFIED
        artifact.detail = "sender authentication (DMARC) did not pass; not counted"
    db.add(artifact)
    db.flush()
    if verified:
        _parse_artifact(db, artifact)
    return IngestOutcome(True, artifact.status, artifact.template)


def accept_unverified(db: Session, *, external_id: str, sender: str, body: str) -> bool:
    """Count a mail that was stored as unverified, on the owner's say-so
    (``import-emails --trust-unverified``). Only the very same sender and text qualify."""
    existing = db.scalar(select(Artifact).where(Artifact.external_id == external_id))
    if (
        existing is None
        or existing.status != UNVERIFIED
        or existing.sender != sender.strip().lower()
        or existing.sha256 != hashlib.sha256(body.encode()).hexdigest()
    ):
        return False
    existing.status, existing.detail, existing.authentication_results = "new", None, None
    _parse_artifact(db, existing)
    return True


def ingest_sms(
    db: Session, *, external_id: str, sender: str, body: str, received_at: datetime
) -> IngestOutcome:
    """Store one bank SMS as an artifact and parse it. Re-sending the same message is a no-op.

    The caller has already refused one-time passwords; this checks again so an OTP can never be
    stored, whoever calls it.
    """
    if sms.is_otp(body):
        return IngestOutcome(False, "ignored", None)
    existing = db.scalar(select(Artifact).where(Artifact.external_id == external_id))
    if existing is not None:
        return IngestOutcome(False, existing.status, existing.template)
    artifact = Artifact(
        source=sms.SOURCE,
        external_id=external_id,
        sender=sender.strip().upper(),
        subject=body[:80],
        received_at=received_at,
        sha256=hashlib.sha256(body.encode()).hexdigest(),
        body=body,
    )
    db.add(artifact)
    db.flush()
    _parse_artifact(db, artifact)
    return IngestOutcome(True, artifact.status, artifact.template)


def frozen_statement_ids(db: Session) -> set[int]:
    """Statements restored from a compact backup: their rows are kept, their layout isn't, so
    they can't be read again (their observations must never be deleted)."""
    return set(
        db.scalars(
            select(Artifact.id).where(Artifact.source == STATEMENT_SOURCE, Artifact.body == "")
        )
    )


def reparse_all(db: Session) -> None:
    """Re-run parsers over every stored artifact (after a parser upgrade). What a reader that
    is no longer installed read stays exactly as it is."""
    frozen = frozen_statement_ids(db)
    frozen |= {
        a.id for a in db.scalars(select(Artifact)) if a.id not in frozen and reader_is_gone(db, a)
    }
    db.execute(delete(Observation).where(Observation.artifact_id.not_in(frozen)))
    db.execute(delete(BalanceCheckpoint).where(BalanceCheckpoint.artifact_id.not_in(frozen)))
    for artifact in db.scalars(select(Artifact)):
        if artifact.id in frozen:
            continue
        if artifact.authentication_results is not None and artifact.source not in _NOT_MAIL:
            # The sender check is run again on the stored header, so a rule that got stricter
            # (or fixed) applies to mail already in the database.
            if not gmail.dmarc_passed(artifact.authentication_results, artifact.sender):
                artifact.status = UNVERIFIED
                artifact.detail = "sender authentication (DMARC) did not pass; not counted"
                continue
        elif artifact.status == UNVERIFIED:
            continue  # no header kept: the old verdict stands
        _parse_artifact(db, artifact)


# The parser names the generic statement readers stamp on what they read.
_GENERIC_STATEMENTS = frozenset({"pdf.statement", "csv.statement"})


def reader_is_gone(db: Session, artifact: Artifact) -> bool:
    """Whether what was read from this artifact came from a reader that isn't installed now.
    Reading it again would lose those rows or change them, so they are left alone."""
    institution = None
    for rows in (Observation, BalanceCheckpoint):
        found = select(rows.institution).where(rows.artifact_id == artifact.id).limit(1)
        institution = institution or db.scalar(found)
    if institution is None:
        return False  # nothing was read: a new reader can only add
    template = artifact.template or ""
    if artifact.source == STATEMENT_SOURCE:
        return template not in _GENERIC_STATEMENTS and not any(
            s.institution == institution for s in registry.statement_sources()
        )
    if artifact.source == sms.SOURCE:
        return sms.institution_for(artifact.sender, artifact.body) != institution
    if artifact.source == manual.SOURCE or registry.email_source_for(artifact.sender):
        return False
    return not template.startswith("mail.") or registry.bank_for(artifact.sender) is None


def reanchor_days(db: Session) -> int:
    """Put every row that has a day but no time (statement rows, manual entries) at midday in the
    user's current zone, so a changed zone doesn't move them to the day before or after. Rows
    with a real time stay where they are. Returns how many moved.

    A row's place within its day (its few seconds after midday) is its rank among that day's rows
    of the same file, which is how the readers number them. Nothing a transaction's identity is
    made of changes: those use the printed date and the reference."""
    moved = 0
    rank: dict[tuple[int, str], int] = defaultdict(int)
    rows = db.scalars(
        select(Observation)
        .where(Observation.time_known.is_(False))
        .order_by(Observation.artifact_id, Observation.seq, Observation.id)
    )
    for o in list(rows):
        day = (o.extra or {}).get("statement_date")
        if not day:
            continue
        slot = (o.artifact_id, day)
        at = midday(date.fromisoformat(day), rank[slot])
        rank[slot] += 1
        if o.occurred_at != at:
            o.occurred_at = at
            moved += 1
    db.flush()
    return moved


def _parse_artifact(db: Session, artifact: Artifact) -> None:
    if artifact.source == STATEMENT_SOURCE:
        from munshi.intake import statements  # imports this module

        statement = db.scalar(select(Statement).where(Statement.artifact_id == artifact.id))
        if statement is not None:
            statements.reparse(db, statement, artifact)
        return
    if artifact.source == manual.SOURCE:
        manual.store(db, artifact)
        return
    if artifact.source == sms.SOURCE:
        try:
            result = sms.parse(artifact.sender, artifact.body, artifact.received_at)
        except Exception as exc:  # a parser bug must not stop ingestion of other messages
            log.exception("SMS parser crashed on artifact %s", artifact.id)
            artifact.status, artifact.detail = "error", f"parser error: {type(exc).__name__}"
            return
        _store_result(db, artifact, result, sms.PARSER_VERSION)
        return
    source = registry.email_source_for(artifact.sender)
    bank = registry.bank_for(artifact.sender)
    if source is None and bank is None:
        artifact.status, artifact.detail = "unparsed", "no parser for this sender yet"
        return
    msg = EmailMessage(artifact.sender, artifact.subject, artifact.body, artifact.received_at)
    try:
        result = source.parse(msg) if source else alert_email.parse(msg, bank or "")
    except Exception as exc:  # a parser bug must not stop ingestion of other mail
        log.exception("parser crashed on artifact %s", artifact.id)
        artifact.status, artifact.detail = "error", f"parser error: {type(exc).__name__}"
        return
    _store_result(
        db, artifact, result, source.parser_version if source else alert_email.PARSER_VERSION
    )


def _store_result(db: Session, artifact: Artifact, result: ParseResult, version: int) -> None:
    artifact.template = result.template
    artifact.parser_version = version
    artifact.detail = result.detail
    artifact.status = {"transaction": "parsed", "balance": "parsed"}.get(result.kind, result.kind)
    if result.holder_name:
        _learn_holder_name(db, result.holder_name)
    if result.txn is not None:
        t = result.txn
        extra = t.extra
        if not t.time_known and t.occurred_at.tzinfo is LOCAL and "statement_date" not in extra:
            # A printed day with no time, placed at midday in the user's zone (``midday``): keep
            # the day, so ``reanchor_days`` can place it again if the zone changes.
            extra = {**extra, "statement_date": t.occurred_at.date().isoformat()}
        db.add(
            Observation(
                artifact_id=artifact.id,
                template=t.template,
                institution=t.institution,
                account_hint=t.account_hint,
                card_last4=t.card_last4,
                direction=t.direction,
                amount_minor=t.amount_minor,
                currency=t.currency,
                occurred_at=t.occurred_at,
                time_known=t.time_known,
                status=t.status,
                rail=t.rail,
                reference=t.reference,
                original_reference=t.original_reference,
                counterparty_name=t.counterparty_name,
                counterparty_vpa=t.counterparty_vpa,
                counterparty_account=t.counterparty_account,
                counterparty_ifsc=t.counterparty_ifsc,
                balance_after_minor=t.balance_after_minor,
                extra=extra,
            )
        )
    if result.balance is not None:
        b = result.balance
        db.add(
            BalanceCheckpoint(
                artifact_id=artifact.id,
                institution=b.institution,
                account_hint=b.account_hint,
                as_of=b.as_of,
                balance_minor=b.balance_minor,
                currency=b.currency,
            )
        )


def store_statement(
    db: Session, artifact: Artifact, statement: Statement, result: StatementResult
) -> None:
    """(Re)write a statement's rows as observations, plus its closing balance for own accounts."""
    db.execute(delete(Observation).where(Observation.artifact_id == artifact.id))
    db.execute(delete(BalanceCheckpoint).where(BalanceCheckpoint.artifact_id == artifact.id))
    artifact.parser_version = statement_parsers.PARSER_VERSION
    artifact.template = result.parser
    artifact.status = "parsed"
    for seq, row in enumerate(result.rows):
        t = row.txn
        db.add(
            Observation(
                artifact_id=artifact.id,
                seq=seq,
                template=t.template,
                institution=t.institution,
                account_hint=t.account_hint,
                card_last4=t.card_last4,
                direction=t.direction,
                amount_minor=t.amount_minor,
                currency=t.currency,
                occurred_at=t.occurred_at,
                time_known=t.time_known,
                status=t.status,
                rail=t.rail,
                reference=t.reference,
                original_reference=t.original_reference,
                counterparty_name=t.counterparty_name,
                counterparty_vpa=t.counterparty_vpa,
                counterparty_account=t.counterparty_account,
                counterparty_ifsc=t.counterparty_ifsc,
                # The running balance stays in ``extra``: rows carry dates, not times, so they
                # must not anchor the account balance against alerts timed later that day.
                balance_after_minor=None,
                extra={**t.extra, "balance": row.balance_minor},
            )
        )
    if (
        statement.person_id == self_person(db).id
        and result.closing_minor is not None
        and result.account_number
        and result.period_end
    ):
        db.add(
            BalanceCheckpoint(
                artifact_id=artifact.id,
                institution=result.institution,
                account_hint=result.account_number[-4:],
                as_of=result.period_end,
                balance_minor=result.closing_minor,
                currency=result.currency,
            )
        )
    statement.rows = len(result.rows)
    db.flush()


def _learn_holder_name(db: Session, name: str) -> None:
    me = self_person(db)
    if normalize_name(name) not in {normalize_name(n) for n in me.bank_names}:
        me.bank_names = [*me.bank_names, name]
        if me.name == "Me":
            me.name = name.title()
