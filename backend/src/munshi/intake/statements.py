"""Uploaded bank statements: read, check, store, and keep up to date.

The statement's own balance column is checked row by row and its rows are stored as
observations; the pipeline then reconciles them with alerts. What a stored statement shows is
``munshi.ledger.statements``. No AI is involved."""

from __future__ import annotations

import hashlib
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from munshi.domain.parsed import StatementResult, TrimError
from munshi.domain.text import normalize_name
from munshi.domain.timeutil import LOCAL
from munshi.ingest import csv_statement, pdf_layout
from munshi.ingest import statements as statement_parsers
from munshi.intake.artifacts import reader_is_gone, store_statement
from munshi.ledger import categories as cat
from munshi.ledger import pipeline
from munshi.ledger.statements import person_names
from munshi.platform.models import (
    Account,
    Artifact,
    BalanceCheckpoint,
    Observation,
    Person,
    Statement,
)
from munshi.platform.models.base import utcnow

MAX_BYTES = 25 * 1024 * 1024


class StatementError(Exception):
    """Upload refused; ``code`` lets the UI react (e.g. ask for a password)."""

    def __init__(self, message: str, code: str = "invalid") -> None:
        super().__init__(message)
        self.code = code


def upload(
    db: Session,
    *,
    data: bytes,
    file_name: str,
    person_id: int,
    password: str | None = None,
    currency: str = "INR",
) -> tuple[Statement, bool]:
    """Read, check and store a statement PDF or CSV. Returns (statement, created).

    Only the PDF's positioned words (or the CSV's text) are kept, inside the encrypted
    database, not the file, so a password-protected PDF never needs its password again.
    """
    if len(data) > MAX_BYTES:
        raise StatementError("The file is larger than 25 MB.")
    # Read the file before the first query: a transaction (and with it the write lock) only
    # starts at the first database access, so a slow PDF never blocks other requests.
    body, result = _read(data, file_name, password, currency)
    if not result.rows:
        raise StatementError("No transactions were found in this statement.")
    person = db.get(Person, person_id)
    if person is None or person.relationship == cat.CONTACT_RELATIONSHIP:
        raise StatementError("Choose whose statement this is (you or a family member).")

    digest = hashlib.sha256(body.encode()).hexdigest()
    existing = db.scalar(
        select(Statement)
        .join(Artifact, Artifact.id == Statement.artifact_id)
        .where(Artifact.external_id == f"statement:{digest}")
    )
    if existing is not None and existing.person_id == person.id:
        return existing, False
    if existing is not None:
        owner = db.get(Person, existing.person_id)
        raise StatementError(
            f"This statement was already uploaded as {owner.name if owner else 'someone'}'s."
        )
    if result.account_number:
        other = db.scalar(
            select(Statement).where(
                Statement.account_number == result.account_number,
                Statement.person_id != person.id,
            )
        )
        if other is not None:
            owner = db.get(Person, other.person_id)
            raise StatementError(
                f"Statements of this account were uploaded as {owner.name if owner else 'someone'}"
                "'s. Delete those first if that was a mistake."
            )

    overlap: dict[str, Any] | None = None
    if csv_text_ := _csv_text(data, file_name):
        body, result, overlap = _drop_covered(db, person, csv_text_, body, result)
        digest = hashlib.sha256(body.encode()).hexdigest()

    artifact = Artifact(
        source=pipeline.STATEMENT_SOURCE,
        external_id=f"statement:{digest}",
        sender=f"statement:{result.institution}",
        subject=file_name[:512],
        received_at=_as_of(result),
        sha256=digest,
        body=body,
        status="parsed",
        template=result.parser,
        parser_version=statement_parsers.PARSER_VERSION,
    )
    db.add(artifact)
    db.flush()
    statement = Statement(
        artifact_id=artifact.id,
        person_id=person.id,
        file_name=file_name[:255],
        currency=result.currency,
        institution=result.institution,
        account_number=result.account_number,
        holder_name=result.holder_name,
        period_start=result.period_start,
        period_end=result.period_end,
        opening_minor=result.opening_minor,
        closing_minor=result.closing_minor,
        rows=len(result.rows),
        checks=checks(result, _holder_matches(db, person, result.holder_name))
        | ({"overlap_trimmed": overlap} if overlap else {}),
        uploaded_at=utcnow(),
    )
    db.add(statement)
    db.flush()
    _register_account(db, person, result)
    _register_holder(db, person, result.holder_name)
    store_statement(db, artifact, statement, result)
    return statement, True


def _csv_text(data: bytes, file_name: str) -> str | None:
    if data.startswith(b"%PDF") or not file_name.lower().endswith((".csv", ".txt")):
        return None
    try:
        return csv_statement.decode(data)
    except csv_statement.CsvError:
        return None


def _drop_covered(
    db: Session, person: Person, text: str, body: str, result: StatementResult
) -> tuple[str, StatementResult, dict[str, Any] | None]:
    """A CSV that overlaps statements already stored for the same account keeps only the days
    after them. Re-reading the overlap can't be trusted to match row for row (Excel mangles
    references, a bank dates quarterly interest differently in its PDF and CSV), so the
    overlap is dropped rather than risk counting it twice."""
    if not result.account_number:
        return body, result, None
    covered_to = db.scalar(
        select(func.max(Statement.period_end)).where(
            Statement.person_id == person.id,
            Statement.account_number == result.account_number,
            Statement.currency == result.currency,
        )
    )
    if covered_to is None or result.period_start is None or result.period_start > covered_to:
        return body, result, None
    if result.period_end is not None and result.period_end <= covered_to:
        raise StatementError(
            f"Your earlier statements already cover this account up to {covered_to:%d %b %Y}, "
            "and this one ends by then. Nothing new to add.",
            code="covered",
        )
    cut = covered_to + timedelta(days=1)
    try:
        trimmed = csv_statement.trim(text, cut, result.currency)
        new = statement_parsers.parse_csv(trimmed, result.currency)
    except (TrimError, csv_statement.CsvError) as exc:
        raise StatementError(
            f"This file overlaps statements you already uploaded (up to {covered_to:%d %b %Y}) "
            f"and couldn't be cut safely: {exc}. Download only the days after that date."
        ) from exc
    if not new.rows:
        raise StatementError(
            "Nothing new after the statements you already uploaded.", code="covered"
        )
    note = {
        "covered_to": covered_to.isoformat(),
        "rows_dropped": len(result.rows) - len(new.rows),
        "kept_from": cut.isoformat(),
    }
    return statement_parsers.csv_body(trimmed), new, note


def _read(
    data: bytes, file_name: str, password: str | None, currency: str = "INR"
) -> tuple[str, StatementResult]:
    """(what to store, what it says) for an uploaded PDF or CSV."""
    if not data.startswith(b"%PDF") and file_name.lower().endswith((".csv", ".txt")):
        try:
            text = csv_statement.decode(data)
            return statement_parsers.csv_body(text), statement_parsers.parse_csv(text, currency)
        except csv_statement.CsvError as exc:
            raise StatementError(str(exc)) from exc
        except statement_parsers.UnsupportedStatement as exc:
            raise StatementError(str(exc), code="unsupported") from exc
    try:
        layout = pdf_layout.extract(data, password)
    except pdf_layout.PdfPasswordRequired as exc:
        raise StatementError(str(exc), code="password") from exc
    except pdf_layout.PdfError as exc:
        raise StatementError(str(exc)) from exc
    try:
        return layout.to_json(), statement_parsers.parse(layout, currency)
    except statement_parsers.UnsupportedStatement as exc:
        raise StatementError(str(exc), code="unsupported") from exc


def reparse(db: Session, statement: Statement, artifact: Artifact | None = None) -> None:
    """Read a stored statement again with the current parser (after a parser fix)."""
    artifact = artifact or db.get(Artifact, statement.artifact_id)
    if artifact is None or not artifact.body:
        return  # restored from a compact backup: only its rows were kept
    if reader_is_gone(db, artifact):
        return  # the bank's own reader isn't installed now: keep what it read
    result = statement_parsers.parse_stored(artifact.body, statement.currency)
    owner = db.get(Person, statement.person_id)
    statement.opening_minor = result.opening_minor
    statement.closing_minor = result.closing_minor
    statement.period_start, statement.period_end = result.period_start, result.period_end
    statement.checks = checks(
        result, _holder_matches(db, owner, result.holder_name) if owner else None
    )
    store_statement(db, artifact, statement, result)


def outdated(db: Session) -> list[Statement]:
    """Statements stored by an older parser version."""
    return list(
        db.scalars(
            select(Statement)
            .join(Artifact, Artifact.id == Statement.artifact_id)
            .where(
                (Artifact.parser_version < statement_parsers.PARSER_VERSION)
                | Artifact.parser_version.is_(None)
            )
        )
    )


def reparse_outdated(db: Session) -> int:
    """Re-read statements stored by an older parser version. Returns how many."""
    stale = outdated(db)
    for statement in stale:
        reparse(db, statement)
    return len(stale)


def delete_statement(db: Session, statement: Statement) -> None:
    artifact_id = statement.artifact_id
    db.delete(statement)
    db.execute(delete(Observation).where(Observation.artifact_id == artifact_id))
    db.execute(delete(BalanceCheckpoint).where(BalanceCheckpoint.artifact_id == artifact_id))
    db.execute(delete(Artifact).where(Artifact.id == artifact_id))
    db.flush()


def _as_of(result: StatementResult) -> datetime:
    """When the statement's closing balance was true (anchors the account balance)."""
    if result.generated_at is not None:
        return result.generated_at
    if result.period_end is not None:
        return datetime.combine(result.period_end, time(23, 59, 59), tzinfo=LOCAL)
    return utcnow()


def checks(result: StatementResult, holder_matches: bool | None) -> dict[str, Any]:
    """The statement's own arithmetic: every printed balance must follow from the rows."""
    debits = sum(r.txn.amount_minor for r in result.rows if r.txn.direction == "debit")
    credits = sum(r.txn.amount_minor for r in result.rows if r.txn.direction == "credit")
    mismatched: list[int] = []
    running = result.opening_minor
    for row in result.rows:
        sign = {"credit": 1, "debit": -1}.get(row.txn.direction, 0)
        if running is not None:
            running += sign * row.txn.amount_minor
            if row.balance_minor is not None and running != row.balance_minor:
                mismatched.append(row.number)
        if row.balance_minor is not None:
            running = row.balance_minor
    totals_ok = (
        result.opening_minor is not None
        and result.closing_minor is not None
        and result.opening_minor + credits - debits == result.closing_minor
    )
    return {
        "balance_chain_ok": result.opening_minor is not None and not mismatched,
        "mismatched_rows": mismatched[:20],
        "totals_ok": totals_ok,
        "debits": debits,
        "credits": credits,
        "unknown_direction_rows": sum(1 for r in result.rows if r.txn.direction == "unknown"),
        "unread_lines": result.unread_lines[:20],
        "holder_name_matches": holder_matches,
    }


def _holder_matches(db: Session, person: Person, holder: str | None) -> bool | None:
    if not holder:
        return None
    known = person_names(person)
    if person.relationship == "self":
        known |= person_names(pipeline.self_person(db))
    if len(known) == 0 or (person.relationship == "self" and person.name == "Me"):
        return None
    key = normalize_name(holder)
    return any(key == k or key.startswith(k) or k.startswith(key) for k in known if len(k) >= 6)


def _register_holder(db: Session, person: Person, holder: str | None) -> None:
    """Remember the name the bank prints, so transfers to/from this person are recognised."""
    if not holder or normalize_name(holder) in person_names(person):
        return
    person.bank_names = [*person.bank_names, holder.upper()]
    if person.relationship == "self" and person.name == "Me":
        person.name = holder.title()


def _register_account(db: Session, person: Person, result: StatementResult) -> None:
    if not result.account_number:
        return
    number, last4 = result.account_number, result.account_number[-4:]
    currency = result.currency
    # An account holds one currency; one number that holds several is one account per currency.
    acct = db.scalar(
        select(Account).where(Account.account_number == number, Account.currency == currency)
    )
    if acct is None:
        acct = db.scalar(
            select(Account).where(
                Account.institution == result.institution,
                Account.last4 == last4,
                Account.person_id == person.id,
                Account.currency == currency,
            )
        )
    if acct is None:
        acct = Account(
            person_id=person.id,
            institution=result.institution,
            kind="savings",
            currency=currency,
            label=f"{result.institution.upper()} ••{last4}"
            + ("" if currency == "INR" else f" ({currency})"),
            last4=last4,
            vpas=[],
            card_last4s=[],
            # Alerts reach the app only for the user's own accounts.
            tracked=person.relationship == "self",
            auto_created=True,
        )
        db.add(acct)
    acct.account_number = number
    acct.ifsc = acct.ifsc or result.ifsc
    db.flush()
