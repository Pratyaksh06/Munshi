"""Helpers shared by the API route modules."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any

from fastapi import HTTPException, status
from pydantic import StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain.timeutil import LOCAL
from munshi.ledger import pipeline
from munshi.ledger.queries import filtered_txns, like_pattern
from munshi.platform.config import Settings
from munshi.platform.models import Account, Person, Txn

# A name typed into a form: surrounding spaces are dropped before the length check, so "   "
# is refused instead of stored as "".
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]

__all__ = ["Name", "filtered_txns", "like_pattern"]  # re-exported for the route modules


def today() -> date:
    return datetime.now(LOCAL).date()


def date_range(start: date | None, end: date | None) -> tuple[date, date]:
    t = today()
    s = start or t.replace(day=1)
    e = end or t
    if e < s:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "end is before start")
    return s, e


def rebuild(db: Session, settings: Settings) -> pipeline.RebuildStats:
    return pipeline.rebuild(db, settings.thresholds)


def lookups(db: Session) -> tuple[dict[int, str], dict[int, str]]:
    people = {p.id: p.name for p in db.scalars(select(Person))}
    accounts = {a.id: a.label for a in db.scalars(select(Account))}
    return people, accounts


def txn_json(txn: Txn, people: dict[int, str], accounts: dict[int, str]) -> dict[str, Any]:
    return {
        "key": txn.key,
        "date": txn.occurred_at.astimezone(LOCAL).isoformat(),
        "time_known": txn.time_known,
        "direction": txn.direction,
        "amount": txn.amount_minor,
        "currency": txn.currency,
        "rail": txn.rail,
        "reference": txn.reference,
        "counterparty": txn.counterparty,
        "status": txn.status,
        "txn_type": txn.txn_type,
        "category": txn.category,
        "purpose": txn.purpose,
        "person_id": txn.person_id,
        "person": people.get(txn.person_id) if txn.person_id else None,
        "account": accounts.get(txn.account_id) if txn.account_id else None,
        "needs_review": txn.needs_review,
        "review_reason": txn.review_reason,
        "knowledge": txn.knowledge,
        "note": txn.note,
        "linked_key": txn.linked_key,
    }


def person_json(p: Person) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "relationship": p.relationship,
        "bank_names": p.bank_names,
        "suggested": p.suggested,
        "evidence": p.evidence,
    }


def account_json(a: Account) -> dict[str, Any]:
    return {
        "id": a.id,
        "person_id": a.person_id,
        "institution": a.institution,
        "kind": a.kind,
        "currency": a.currency,
        "label": a.label,
        "last4": a.last4,
        "account_number": a.account_number,
        "ifsc": a.ifsc,
        "vpas": a.vpas,
        "card_last4s": a.card_last4s,
        "tracked": a.tracked,
        "auto_created": a.auto_created,
    }


def require_person(db: Session, person_id: int | None) -> None:
    """422 for a person id that doesn't exist (e.g. deleted in another tab)."""
    if person_id is not None and db.get(Person, person_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown person")
