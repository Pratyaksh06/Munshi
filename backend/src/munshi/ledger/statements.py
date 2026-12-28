"""Statements as the user sees them: summaries, checks, and analysis of the rows.

Family members' statements are analysed on their own and linked to the user's transfers to or
from that person. They never count as the user's income or spending. Reading and storing a
statement is ``munshi.intake.statements``. Arithmetic and fixed rules only; no AI."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain import display
from munshi.domain.text import normalize_name
from munshi.domain.timeutil import LOCAL
from munshi.ledger import categories as cat
from munshi.ledger import pipeline
from munshi.ledger.reports import totals, totals_json
from munshi.platform.models import (
    Account,
    Artifact,
    Observation,
    Person,
    Statement,
    Txn,
    TxnEvidence,
)


def person_names(person: Person) -> set[str]:
    return {n for n in (normalize_name(x) for x in [person.name, *person.bank_names]) if n}


def _mask(number: str | None) -> str | None:
    return f"••{number[-4:]}" if number else None


def summary_json(stmt: Statement, owner: Person | None) -> dict[str, Any]:
    c = stmt.checks or {}
    return {
        "id": stmt.id,
        "file_name": stmt.file_name,
        "person": {
            "id": stmt.person_id,
            "name": owner.name if owner else None,
            "relationship": owner.relationship if owner else None,
        },
        "is_own": bool(owner and owner.relationship == "self"),
        "institution": stmt.institution,
        "account": _mask(stmt.account_number),
        "holder_name": stmt.holder_name,
        "period_start": stmt.period_start.isoformat() if stmt.period_start else None,
        "period_end": stmt.period_end.isoformat() if stmt.period_end else None,
        "opening": stmt.opening_minor,
        "closing": stmt.closing_minor,
        "rows": stmt.rows,
        "uploaded_at": stmt.uploaded_at.isoformat(),
        "checks": {
            "balance_chain_ok": c.get("balance_chain_ok"),
            "totals_ok": c.get("totals_ok"),
            "mismatched_rows": c.get("mismatched_rows", []),
            "unknown_direction_rows": c.get("unknown_direction_rows", 0),
            "unread_lines": c.get("unread_lines", []),
            "holder_name_matches": c.get("holder_name_matches"),
            "debits": c.get("debits", 0),
            "credits": c.get("credits", 0),
        },
    }


def list_statements(db: Session) -> list[dict[str, Any]]:
    people = {p.id: p for p in db.scalars(select(Person))}
    stmts = db.scalars(select(Statement).order_by(Statement.period_end.desc(), Statement.id.desc()))
    return [summary_json(s, people.get(s.person_id)) for s in stmts]


def detail(db: Session, stmt: Statement) -> dict[str, Any]:
    owner = db.get(Person, stmt.person_id)
    out = summary_json(stmt, owner)
    rows = list(
        db.scalars(
            select(Observation)
            .where(Observation.artifact_id == stmt.artifact_id)
            .order_by(Observation.seq)
        )
    )
    if out["is_own"]:
        out.update(_own_analysis(db, stmt, rows))
    else:
        out.update(_family_analysis(db, stmt, owner, rows))
    return out


def _masked(text: str | None, last4: str | None) -> str | None:
    """Hide the statement's own account number (e.g. in interest rows): show ••last4."""
    if not text or not last4:
        return text
    # The number may have letters (a foreign bank's IBAN-style numbers); never read it as a pattern.
    tail = re.escape(last4)
    return re.sub(rf"(?<![A-Za-z0-9])[A-Za-z0-9]{{4,14}}{tail}(?![A-Za-z0-9])", f"••{last4}", text)


def _row_json(o: Observation) -> dict[str, Any]:
    return {
        "row": o.extra.get("statement_row"),
        "date": o.extra.get("statement_date") or o.occurred_at.astimezone(LOCAL).date().isoformat(),
        "description": (_masked(o.extra.get("description"), o.account_hint) or "")[:160],
        "counterparty": _masked(o.counterparty_name, o.account_hint),
        "direction": o.direction,
        "amount": o.amount_minor,
        "balance": o.extra.get("balance"),
        "rail": o.rail,
    }


def _own_analysis(db: Session, stmt: Statement, rows: list[Observation]) -> dict[str, Any]:
    ids = [o.id for o in rows]
    link: dict[int, Txn] = {}
    if ids:
        for obs_id, linked_txn in db.execute(
            select(TxnEvidence.observation_id, Txn)
            .join(Txn, Txn.id == TxnEvidence.txn_id)
            .where(TxnEvidence.observation_id.in_(ids))
        ):
            link[obs_id] = linked_txn
    txn_ids = {t.id for t in link.values()}
    sources: dict[int, set[str]] = defaultdict(set)
    if txn_ids:
        for txn_id, source in db.execute(
            select(TxnEvidence.txn_id, Artifact.source)
            .join(Observation, Observation.id == TxnEvidence.observation_id)
            .join(Artifact, Artifact.id == Observation.artifact_id)
            .where(TxnEvidence.txn_id.in_(txn_ids))
        ):
            sources[txn_id].add(source)

    out_rows = []
    counts = {"matched": 0, "statement_only": 0}
    for o in rows:
        txn = link.get(o.id)
        item = _row_json(o)
        if txn is None:
            item["match"] = "unlinked"
        elif sources[txn.id] - {pipeline.STATEMENT_SOURCE}:
            item["match"] = "matched"  # an alert email reported it too
        else:
            item["match"] = "statement_only"
        if item["match"] in counts:
            counts[item["match"]] += 1
        if txn is not None:
            item.update(
                key=txn.key,
                txn_type=txn.txn_type,
                category=txn.category,
                needs_review=txn.needs_review,
                status=txn.status,
            )
        out_rows.append(item)

    # Alerts inside the statement period, on this account, that no row confirms.
    missing: list[dict[str, Any]] = []
    account = (
        db.scalar(
            select(Account).where(
                Account.account_number == stmt.account_number, Account.currency == stmt.currency
            )
        )
        if stmt.account_number
        else None
    )
    if account is not None and stmt.period_start and stmt.period_end:
        lo = datetime.combine(stmt.period_start, time.min, tzinfo=LOCAL)
        hi = datetime.combine(stmt.period_end + timedelta(days=1), time.min, tzinfo=LOCAL)
        candidates = db.scalars(
            select(Txn).where(
                Txn.account_id == account.id,
                Txn.occurred_at >= lo,
                Txn.occurred_at < hi,
                Txn.status == "posted",
            )
        )
        in_statement = _txns_with_statement_evidence(db)
        for txn in candidates:
            if txn.id not in in_statement:
                missing.append(
                    {
                        "key": txn.key,
                        "date": txn.occurred_at.astimezone(LOCAL).date().isoformat(),
                        "direction": txn.direction,
                        "amount": txn.amount_minor,
                        "counterparty": txn.counterparty,
                    }
                )
    linked = list({t.id: t for t in link.values()}.values())
    return {
        "rows_detail": out_rows,
        "reconciliation": {**counts, "alerts_not_in_statement": missing},
        "totals": totals_json(totals(linked)),
        "top_payees": _top_payees(
            (t.counterparty, t.amount_minor)
            for t in linked
            if t.status == "posted" and t.direction == "debit" and t.txn_type == "expense"
        ),
    }


def _txns_with_statement_evidence(db: Session) -> set[int]:
    return set(
        db.scalars(
            select(TxnEvidence.txn_id)
            .join(Observation, Observation.id == TxnEvidence.observation_id)
            .join(Artifact, Artifact.id == Observation.artifact_id)
            .where(Artifact.source == pipeline.STATEMENT_SOURCE)
        )
    )


def _top_payees(items: Any, limit: int = 8) -> list[dict[str, Any]]:
    sums: dict[str, int] = defaultdict(int)
    for name, amount in items:
        sums[(name or "Unknown").strip()] += amount
    ranked = sorted(sums.items(), key=lambda kv: -kv[1])[:limit]
    return [{"name": n, "amount": a} for n, a in ranked]


def classify_row(o: Observation, owner: Person, me: Person, family: list[Person]) -> str:
    """Category of a row on a family member's account, from that person's point of view."""
    name = normalize_name(o.counterparty_name or "")

    def matches(p: Person) -> bool:
        # Banks cut names short both ways: "NANDINI RA" for Nandini Rao, "ASHA RAO MOT".
        return any(
            len(k) >= 6
            and (name == k or name.startswith(k) or (len(name) >= 6 and k.startswith(name)))
            for k in person_names(p)
        )

    if name and matches(owner):
        return "Own transfers"
    if name and matches(me):
        return "With you"
    if name and any(matches(p) for p in family if p.id != owner.id):
        return "With family"
    text = o.counterparty_name or ""
    if o.rail == "internal":
        return "Own transfers"  # the bank moving money between its own ledgers
    if o.rail == "deposit" or (o.rail == "nach" and cat.INVESTMENT_PATTERN.search(text)):
        return "Investments"  # into (or back from) their own RD/FD, SIPs
    if o.direction == "credit":
        if cat.INTEREST_PATTERN.search(text):
            return "Interest"
        if o.extra.get("kind") == "cashback":
            return "Cashback & rewards"
        if o.original_reference or o.extra.get("refund"):
            return "Refunds"
        return "Money received"
    if o.rail == "atm":
        return "Cash withdrawals"
    if o.rail == "billpay":
        return "Mobile & internet"
    keyword = cat.keyword_category(text)
    if keyword:
        return keyword
    if o.rail in ("imps", "neft", "rtgs", "ft") or (o.rail == "upi" and _person_like(text)):
        return "Payments to people"
    return "Uncategorized"


def _person_like(name: str) -> bool:
    """A UPI payee that reads like a person ("Tanvi Mausi", "Mr KARTIK MEN"), not a shop."""
    name = re.sub(r"^(?:mr|mrs|ms|smt|shri)\.?\s+", "", name.strip(), flags=re.I)
    return bool(
        re.fullmatch(r"[A-Za-z]+(?:\s+[A-Za-z.]+){1,3}", name)
        and not cat.COMPANY_PATTERN.search(name)
        and not re.search(r"technol|retail|commerce|pvt|store|mart|shop|pay\b|payments", name, re.I)
    )


def _family_analysis(
    db: Session, stmt: Statement, owner: Person | None, rows: list[Observation]
) -> dict[str, Any]:
    me = pipeline.self_person(db)
    family = [p for p in db.scalars(select(Person)) if p.relationship in cat.FAMILY_RELATIONSHIPS]
    if owner is None:
        return {"rows_detail": [_row_json(o) for o in rows]}
    # The user's own transfers with this person, to pair with rows on their side.
    mine = [
        t for t in db.scalars(select(Txn).where(Txn.person_id == owner.id, Txn.status == "posted"))
    ]
    used: set[int] = set()
    out_rows = []
    spend: dict[str, int] = defaultdict(int)
    received: dict[str, int] = defaultdict(int)
    for o in rows:
        item = _row_json(o)
        category = classify_row(o, owner, me, family)
        item["category"] = category
        day = date.fromisoformat(item["date"])

        def pairs(t: Txn, o: Observation = o, day: date = day) -> bool:
            return (
                t.id not in used
                and t.amount_minor == o.amount_minor
                and t.currency == o.currency
                and t.direction != o.direction
                and abs((t.occurred_at.astimezone(LOCAL).date() - day).days) <= 2
            )

        # The same UPI/IMPS reference on both sides is proof; else same amount within 2 days.
        partner = next(
            (t for t in mine if o.reference and t.reference == o.reference and pairs(t)), None
        ) or next((t for t in mine if pairs(t)), None)
        if partner is not None:
            used.add(partner.id)
            item["linked_key"] = partner.key
            item["category"] = category = "With you"
        if o.direction == "debit":
            spend[category] += o.amount_minor
        else:
            received[category] += o.amount_minor
        out_rows.append(item)
    not_spending = {"Own transfers", "With you", "With family", "Investments"}
    return {
        "rows_detail": out_rows,
        "family_view": {
            "spending": sum(v for k, v in spend.items() if k not in not_spending),
            "by_category": [
                {"category": k, "amount": v}
                for k, v in sorted(spend.items(), key=lambda kv: -kv[1])
            ],
            "received_by_category": [
                {"category": k, "amount": v}
                for k, v in sorted(received.items(), key=lambda kv: -kv[1])
            ],
            "linked_to_you": len(used),
        },
        "top_payees": _top_payees(
            (o.counterparty_name, o.amount_minor)
            for o, item in zip(rows, out_rows, strict=True)
            if o.direction == "debit" and item["category"] not in not_spending
        ),
    }


def evidence_text(o: Observation) -> str:
    """How a statement row is shown as evidence on a transaction."""
    row = _row_json(o)
    balance = row["balance"]
    return (
        f"Bank statement row {row['row']} ({row['date']}): {row['description']}\n"
        f"Ref: {o.extra.get('bank_ref') or '-'}   "
        f"{'Withdrawal' if o.direction == 'debit' else 'Deposit'}: "
        f"{display.text(o.amount_minor, whole=False, code=o.currency)}"
        + (
            f"   Balance: {display.text(balance, whole=False, code=o.currency)}"
            if balance is not None
            else ""
        )
    )
