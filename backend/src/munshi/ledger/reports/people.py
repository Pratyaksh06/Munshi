"""Family, loans, bank balances and how far the data reaches: figures about people and accounts."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from munshi.domain.timeutil import LOCAL
from munshi.ledger.categories import CONTACT_RELATIONSHIP, FAMILY_PURPOSES, LOAN_PURPOSES
from munshi.ledger.journal import lines_for
from munshi.ledger.manual import ON_BEHALF
from munshi.ledger.reports.totals import load_txns
from munshi.platform.models import (
    Account,
    Artifact,
    BalanceCheckpoint,
    Observation,
    Person,
    Statement,
    Txn,
)


def family(db: Session) -> dict[str, Any]:
    """All-time family fund positions per person."""
    people = {
        p.id: p
        for p in db.scalars(
            select(Person).where(Person.relationship.not_in(("self", CONTACT_RELATIONSHIP)))
        )
    }
    out: dict[int, dict[str, Any]] = {}
    for pid, p in people.items():
        out[pid] = {
            "person_id": pid,
            "name": p.name,
            "relationship": p.relationship,
            "suggested": p.suggested,
            "sent": 0,
            "received": 0,
            "savings_held": 0,
            "loan_given_outstanding": 0,
            "borrowed_outstanding": 0,
            "household": 0,
            "gifts_given": 0,
            "unclassified_count": 0,
            "by_purpose": defaultdict(int),
            "timeline": [],
        }
    for txn in load_txns(db):
        if txn.txn_type != "family" or txn.person_id not in out or txn.status != "posted":
            continue
        row = out[txn.person_id]
        signed = txn.amount_minor if txn.direction == "debit" else -txn.amount_minor
        if txn.direction == "debit":
            row["sent"] += txn.amount_minor
        else:
            row["received"] += txn.amount_minor
        purpose = txn.purpose or "unclassified"
        row["by_purpose"][purpose] += txn.amount_minor
        if purpose in ("savings_contribution", "savings_withdrawal"):
            row["savings_held"] += signed
        elif purpose in ("loan_given", "loan_repayment_received"):
            row["loan_given_outstanding"] += signed
        elif purpose in ("borrowed", "loan_repaid"):
            row["borrowed_outstanding"] += -signed
        elif purpose == "household_contribution" and txn.direction == "debit":
            row["household"] += txn.amount_minor
        elif purpose == "gift_given":
            row["gifts_given"] += txn.amount_minor
        if purpose == "unclassified":
            row["unclassified_count"] += 1
        row["timeline"].append(
            {
                "key": txn.key,
                "date": txn.occurred_at.astimezone(LOCAL).date().isoformat(),
                "direction": txn.direction,
                "amount": txn.amount_minor,
                "purpose": purpose,
                "purpose_label": FAMILY_PURPOSES.get(purpose, purpose),
            }
        )
    result = []
    for row in out.values():
        row["by_purpose"] = dict(row["by_purpose"])
        row["net_sent"] = row["sent"] - row["received"]
        result.append(row)
    result.sort(key=lambda r: -(r["sent"] + r["received"]))
    return {"people": result, "purposes": FAMILY_PURPOSES}


_LOAN_SIGN = {
    # purpose -> (field, sign applied to "owed to you" or "you owe")
    "loan_given": ("lent", 1),
    "loan_repayment_received": ("repaid_to_you", -1),
    "borrowed": ("borrowed", 1),
    "loan_repaid": ("you_repaid", -1),
}


def loans(db: Session) -> dict[str, Any]:
    """Outstanding loans per person, with family and non-family contacts alike."""
    people = {p.id: p for p in db.scalars(select(Person).where(Person.relationship != "self"))}
    rows: dict[int, dict[str, Any]] = {}
    for txn in load_txns(db):
        # A purchase someone paid for you (an entry you added) is money you owe them.
        on_behalf = txn.rail == ON_BEHALF and txn.direction == "debit"
        if txn.status != "posted" or (txn.txn_type not in ("loan", "family") and not on_behalf):
            continue
        if txn.person_id not in people:
            continue
        purpose = "borrowed" if on_behalf else txn.purpose or "unclassified"
        if txn.txn_type == "family" and purpose not in _LOAN_SIGN:
            continue
        p = people[txn.person_id]
        row = rows.setdefault(
            p.id,
            {
                "person_id": p.id,
                "name": p.name,
                "relationship": p.relationship,
                "lent": 0,
                "repaid_to_you": 0,
                "borrowed": 0,
                "you_repaid": 0,
                "unclassified_count": 0,
                "timeline": [],
            },
        )
        if purpose in _LOAN_SIGN:
            field, _ = _LOAN_SIGN[purpose]
            row[field] += txn.amount_minor
        else:
            row["unclassified_count"] += 1
        row["timeline"].append(
            {
                "key": txn.key,
                "date": txn.occurred_at.astimezone(LOCAL).date().isoformat(),
                "direction": txn.direction,
                "amount": txn.amount_minor,
                "purpose": purpose,
                "purpose_label": "Paid for you (you owe them)"
                if on_behalf
                else LOAN_PURPOSES.get(purpose, FAMILY_PURPOSES.get(purpose, purpose)),
            }
        )
    out = []
    for row in rows.values():
        # A repayment larger than the loan the data shows means the loan (or the borrowing)
        # happened before the data starts. That excess is reported, never netted into a debt.
        row["repaid_to_you_before_data"] = max(0, row["repaid_to_you"] - row["lent"])
        row["you_repaid_before_data"] = max(0, row["you_repaid"] - row["borrowed"])
        owed = max(0, row["lent"] - row["repaid_to_you"])
        owe = max(0, row["borrowed"] - row["you_repaid"])
        net = owed - owe  # loans both ways with one person are netted, as in net worth
        row["owed_to_you"] = max(0, net)
        row["you_owe"] = max(0, -net)
        row["net"] = net
        row["status"] = "owes_you" if net > 0 else "you_owe" if net < 0 else "settled"
        out.append(row)
    out.sort(key=lambda r: (-abs(r["net"]), r["name"]))
    return {
        "people": out,
        "total_owed_to_you": sum(r["owed_to_you"] for r in out),
        "total_you_owe": sum(r["you_owe"] for r in out),
        "repaid_before_data": sum(
            r["repaid_to_you_before_data"] + r["you_repaid_before_data"] for r in out
        ),
        "purposes": LOAN_PURPOSES,
    }


def bank_balance(db: Session, acct: Account, txns: list[Txn]) -> tuple[int | None, str]:
    """Latest balance stated by the bank, rolled forward by later transactions."""
    anchor_amount: int | None = None
    anchor_at: datetime | None = None
    if acct.last4:
        row = db.execute(
            select(Observation.balance_after_minor, Observation.occurred_at)
            .where(
                Observation.account_hint == acct.last4,
                Observation.institution == acct.institution,
                Observation.balance_after_minor.is_not(None),
            )
            .order_by(Observation.occurred_at.desc())
            .limit(1)
        ).first()
        if row is not None:
            anchor_amount, anchor_at = row[0], row[1]
        cp = db.execute(
            select(BalanceCheckpoint.balance_minor, Artifact.received_at)
            .join(Artifact, Artifact.id == BalanceCheckpoint.artifact_id)
            .where(
                BalanceCheckpoint.account_hint == acct.last4,
                BalanceCheckpoint.institution == acct.institution,
            )
            .order_by(Artifact.received_at.desc())
            .limit(1)
        ).first()
        if cp is not None and (anchor_at is None or cp[1] > anchor_at):
            anchor_amount, anchor_at = cp[0], cp[1]
    if anchor_amount is None or anchor_at is None:
        return None, "No balance reported by the bank yet"
    moved = 0
    for txn in txns:
        if txn.account_id == acct.id and txn.occurred_at > anchor_at:
            for line in lines_for(txn):
                if line.account == f"asset:bank:{acct.id}":
                    moved += line.amount
    when = anchor_at.astimezone(LOCAL).strftime("%d %b %Y %H:%M")
    return anchor_amount + moved, f"Bank-reported balance on {when}, plus later alerts"


def coverage(db: Session) -> dict[str, Any]:
    emails = Artifact.source != "statement"
    first, last = db.execute(
        select(func.min(Artifact.received_at), func.max(Artifact.received_at)).where(emails)
    ).one()
    counts = dict(
        db.execute(
            select(Artifact.status, func.count()).where(emails).group_by(Artifact.status)
        ).all()
    )
    periods = db.execute(
        select(Statement.period_start, Statement.period_end).where(
            Statement.person_id == Person.id, Person.relationship == "self"
        )
    ).all()
    # A relative's statement is analysed on its own: their bank is not one of your sources.
    theirs = select(Statement.artifact_id).join(Person).where(Person.relationship != "self")
    mine = select(Observation.institution).where(Observation.artifact_id.not_in(theirs))
    banks = sorted({i for i in db.scalars(mine.distinct()) if i})
    return {
        "institutions": banks,
        "first_alert": first.isoformat() if first else None,
        "last_alert": last.isoformat() if last else None,
        "artifacts": {str(k): int(v) for k, v in counts.items()},
        "statements": [
            {"start": s.isoformat(), "end": e.isoformat()} for s, e in periods if s and e
        ],
    }
