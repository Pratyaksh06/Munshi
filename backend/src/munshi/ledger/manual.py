"""Transactions the user adds by hand: what no bank statement or alert shows.

Two kinds of money are never on the user's statements:

* cash spent (or received) after an ATM withdrawal: "paid in cash";
* a purchase someone else paid for the user, e.g. on their credit card: "paid by <person>".
  The user owes them until they pay it back, so it books a debt to that person; the bank
  payment that repays them is then a loan repayment, not a second expense.

An entry is stored as evidence like an alert email (an ``Artifact`` with source ``manual``,
its JSON body the user's own words) and becomes one ``Observation``, so rebuilds, backups and
answers treat it like any other transaction. Its classification comes from the entry; the user
can still change it later like any other.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from munshi.domain.timeutil import LOCAL, midday
from munshi.platform.models import Artifact, Decision, Observation

SOURCE = "manual"
TEMPLATE = "manual"
INSTITUTION = "manual"
# How the money moved: rails the ledger maps to the right account (see journal.lines_for).
CASH = "cash"
ON_BEHALF = "on_behalf"
PAID_FROM = {"cash": CASH, "person": ON_BEHALF}


class ManualError(Exception):
    pass


@dataclass(frozen=True)
class Entry:
    day: str  # ISO date
    direction: str  # debit (money spent) | credit (money received)
    amount_minor: int  # in minor units of ``currency``
    description: str  # what / where, shown as the counterparty ("Amazon")
    txn_type: str  # expense | income
    category: str | None
    paid_from: str  # cash | person
    person_id: int | None = None  # who paid for you (paid_from == "person")
    note: str | None = None
    currency: str = "INR"


def create(db: Session, entry: Entry) -> Artifact:
    if entry.amount_minor <= 0:
        raise ManualError("The amount must be more than zero.")
    if entry.paid_from not in PAID_FROM:
        raise ManualError("Choose how it was paid.")
    if entry.paid_from == "person" and entry.person_id is None:
        raise ManualError("Choose who paid for you.")
    day = date.fromisoformat(entry.day)
    if day > datetime.now(LOCAL).date():
        raise ManualError("The date is in the future.")
    body = json.dumps(asdict(entry), ensure_ascii=False, sort_keys=True)
    ident = uuid.uuid4().hex
    artifact = Artifact(
        source=SOURCE,
        external_id=f"manual:{ident}",
        sender="you",
        subject=f"Added by you: {entry.description}"[:512],
        received_at=midday(day),
        sha256=ident,
        body=body,
        status="parsed",
        template=TEMPLATE,
        parser_version=1,
    )
    db.add(artifact)
    db.flush()
    store(db, artifact)
    return artifact


def entry_of(artifact: Artifact) -> Entry:
    return Entry(**json.loads(artifact.body))


def store(db: Session, artifact: Artifact) -> None:
    """(Re)create the entry's observation from its stored body."""
    db.execute(delete(Observation).where(Observation.artifact_id == artifact.id))
    e = entry_of(artifact)
    day = date.fromisoformat(e.day)
    db.add(
        Observation(
            artifact_id=artifact.id,
            seq=0,
            template=TEMPLATE,
            institution=INSTITUTION,
            account_hint=None,
            direction=e.direction,
            amount_minor=e.amount_minor,
            currency=e.currency,
            occurred_at=midday(day),
            time_known=False,
            status="success",
            rail=PAID_FROM[e.paid_from],
            # Its own reference keeps the transaction's key stable and unique.
            reference=artifact.external_id,
            counterparty_name=e.description,
            extra={
                "manual": True,
                "txn_type": e.txn_type,
                "category": e.category,
                "person_id": e.person_id,
                "note": e.note,
                "statement_date": e.day,
            },
        )
    )
    db.flush()


def delete_entry(db: Session, artifact: Artifact, txn_key: str) -> None:
    db.execute(delete(Observation).where(Observation.artifact_id == artifact.id))
    db.execute(delete(Decision).where(Decision.txn_key == txn_key))
    db.delete(artifact)
    db.flush()


def artifact_for_reference(db: Session, reference: str | None) -> Artifact | None:
    if not reference or not reference.startswith("manual:"):
        return None
    return db.scalar(
        select(Artifact).where(Artifact.source == SOURCE, Artifact.external_id == reference)
    )
