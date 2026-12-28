"""Recording what the user said about a transaction.

An answer is stored as a ``Decision`` against the transaction's key (never on the transaction
itself), so it survives every rebuild. Callers rebuild afterwards to apply it; this module only
writes the decisions, plus the rule when the user asked for one.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from munshi.domain.text import normalize_name
from munshi.ledger import categories as cat
from munshi.ledger import pipeline
from munshi.platform.models import Decision, Observation, Person, Rule, Txn, TxnEvidence

# A payee name shorter than this ("TE") would capture unrelated payees: not a safe rule.
MIN_RULE_PATTERN = 4

# Answers that are stored as given.
_PLAIN = ("txn_type", "category", "purpose", "note", "counterparty", "refund_of")


class AnswerError(Exception):
    """The answer can't be recorded; the message is safe to show the user."""


def contact_for(db: Session, counterparty: str) -> Person:
    """The person matching this counterparty name, or a new loan contact for it."""
    key = normalize_name(counterparty)
    for person in db.scalars(select(Person)):
        names = [person.name, *person.bank_names]
        if any(normalize_name(n) == key for n in names):
            return person
    contact = Person(
        name=counterparty.strip().title(),
        relationship=cat.CONTACT_RELATIONSHIP,
        bank_names=[counterparty.strip().upper()],
        suggested=False,
        evidence="Added when you marked a transaction as a loan",
    )
    db.add(contact)
    db.flush()
    return contact


def check_rule_possible(txn: Txn) -> None:
    if len((txn.counterparty or "").strip()) < MIN_RULE_PATTERN:
        raise AnswerError("The payee name is too short for a rule.")


def record_answers(
    db: Session,
    txn: Txn,
    values: Mapping[str, Any],
    provided: set[str],
    *,
    create_rule: bool = False,
    not_duplicate: bool = False,
    loan_with_counterparty: bool = False,
) -> None:
    """Write the decisions for the fields the user provided (``provided``), taking each field's
    value from ``values``. The caller rebuilds the ledger afterwards."""
    key = txn.key

    def put(kind: str, value: str | None) -> None:
        existing = db.scalar(select(Decision).where(Decision.txn_key == key, Decision.kind == kind))
        if existing is None:
            db.add(Decision(txn_key=key, kind=kind, value=value))
        else:
            existing.value = value

    if loan_with_counterparty:
        if not txn.counterparty:
            raise AnswerError("no counterparty name")
        contact = contact_for(db, txn.counterparty)
        put("txn_type", "loan")
        put("person_id", str(contact.id))
        if "purpose" not in provided:
            put("purpose", "loan_given" if txn.direction == "debit" else "loan_repayment_received")
    for name in _PLAIN:
        if name in provided:
            put(name, values.get(name))
    if "person_id" in provided:
        person_id = values.get("person_id")
        put("person_id", str(person_id) if person_id else None)
    if not_duplicate:
        put("not_duplicate", "1")  # identical repeated alerts become separate debits
        # Split attached duplicate-notification emails back out as their own items.
        for obs in db.scalars(
            select(Observation)
            .join(TxnEvidence, TxnEvidence.observation_id == Observation.id)
            .where(TxnEvidence.txn_id == txn.id, TxnEvidence.role == "corroborating")
        ):
            own_key = pipeline.txn_key(pipeline.identity(obs))
            already = db.scalar(
                select(Decision).where(
                    Decision.txn_key == own_key, Decision.kind == "not_duplicate"
                )
            )
            if already is None:
                db.add(Decision(txn_key=own_key, kind="not_duplicate", value="1"))
    for flag in ("void", "confirmed"):
        if flag in provided:
            if values.get(flag):
                put(flag, "1")
            else:
                db.execute(delete(Decision).where(Decision.txn_key == key, Decision.kind == flag))
    if create_rule and txn.counterparty:
        db.add(
            Rule(
                pattern=txn.counterparty.strip()[:128],
                direction=txn.direction,
                txn_type=values.get("txn_type") or txn.txn_type,
                category=values.get("category"),
                person_id=values.get("person_id"),
                purpose=values.get("purpose"),
            )
        )
