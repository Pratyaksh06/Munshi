"""Finance API: dashboard data, transactions and the review inbox.

People, accounts and rules are in ``routes_registry``; Gmail and data sources in
``routes_sources``; exports and the change history in ``routes_export``.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select

from munshi.api.common import (
    account_json,
    date_range,
    filtered_txns,
    lookups,
    person_json,
    rebuild,
    require_person,
    today,
    txn_json,
)
from munshi.api.deps import AppSettings, CurrentSession, DbSession
from munshi.api.schemas import RegularPayments
from munshi.domain.timeutil import LOCAL
from munshi.ledger import (
    answers,
    groups,
    manual,
    networth,
    pipeline,
    recurring,
    reports,
    statements,
    trail,
)
from munshi.ledger import categories as cat
from munshi.ledger import flags as flagging
from munshi.ledger import spending as spend
from munshi.platform.models import (
    Account,
    Artifact,
    Observation,
    Person,
    Txn,
    TxnEvidence,
    TxnGroup,
)
from munshi.platform.models.audit import record_audit

router = APIRouter(prefix="/api", tags=["finance"])


# ------------------------------------------------------------------ meta & dashboard


@router.get("/meta")
def meta(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    people = [person_json(p) for p in db.scalars(select(Person).order_by(Person.id))]
    accounts = [account_json(a) for a in db.scalars(select(Account).order_by(Account.id))]
    return {
        "txn_types": cat.TXN_TYPES,
        "expense_categories": cat.EXPENSE_CATEGORIES,
        "spend_groups": [{"group": g, "categories": c} for g, c in cat.SPEND_GROUPS],
        "income_categories": cat.INCOME_CATEGORIES,
        "investment_categories": cat.INVESTMENT_CATEGORIES,
        "family_purposes": cat.FAMILY_PURPOSES,
        "loan_purposes": cat.LOAN_PURPOSES,
        "people": people,
        "accounts": accounts,
        "today": today().isoformat(),
    }


@router.get("/summary")
def summary(
    db: DbSession, _s: CurrentSession, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    s, e = date_range(start, end)
    return reports.summary(db, s, e)


@router.get("/monthly")
def monthly(
    db: DbSession, _s: CurrentSession, months: int = Query(default=12, ge=1, le=36)
) -> dict[str, Any]:
    return reports.monthly(db, months, today())


@router.get("/spending")
def spending(
    db: DbSession, _s: CurrentSession, period: str | None = Query(default=None, max_length=10)
) -> dict[str, Any]:
    """Spend analysis for a month (2026-10), salary cycle (S2026-09, or "cycle" for the current
    one) or year (2026; the financial year is Jan-Dec)."""
    try:
        if period == "cycle":
            period = spend.current_cycle_key(db, today())
        p = (
            spend.resolve_period(db, period)
            if period
            else spend.month_period(today().replace(day=1))
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return spend.spending(db, p)


@router.get("/salary-cycle")
def salary_cycle(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    """The current salary cycle (credit to credit) and what the previous one cost."""
    return spend.salary_cycle(db, today())


@router.get("/recurring", response_model=RegularPayments)
def regular_payments(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    """Payments that repeat at a steady rhythm: when the next is due, and what changed."""
    found = recurring.find(db, today())
    return {
        "items": [
            {
                **asdict(r),
                "first": r.first.isoformat(),
                "last": r.last.isoformat(),
                "next_due": r.next_due.isoformat(),
            }
            for r in found
        ],
        "monthly_total": sum(r.monthly_cost for r in found),
    }


@router.get("/family")
def family(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    return reports.family(db)


@router.get("/loans")
def loans(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    return reports.loans(db)


@router.get("/assets")
def assets(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    return networth.networth(db)


@router.get("/flow")
def flow(
    db: DbSession, _s: CurrentSession, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """Sankey data: money sources → your accounts → where it went."""
    s, e = date_range(start, end)
    return reports.flow(db, s, e)


# ------------------------------------------------------------------ transactions


@router.get("/transactions")
def transactions(
    db: DbSession,
    _s: CurrentSession,
    start: date | None = None,
    end: date | None = None,
    q: str | None = Query(default=None, max_length=100),
    txn_type: str | None = None,
    category: str | None = None,
    review: bool | None = None,
    flagged: bool | None = None,
    person_id: int | None = None,
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    stmt = filtered_txns(
        start=start,
        end=end,
        q=q,
        txn_type=txn_type,
        category=category,
        review=review,
        person_id=person_id,
    )
    marks = flagging.for_all(db)
    if flagged:
        stmt = stmt.where(Txn.key.in_(list(marks) or [""]))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Txn.occurred_at.desc(), Txn.id).limit(limit).offset(offset))
    people, accounts = lookups(db)
    items = _with_stories(db, [txn_json(t, people, accounts) for t in rows])
    return {"total": total, "items": _with_flags(items, marks)}


@router.get("/trail")
def money_trail(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    """Where the money you sent to family went next, through their accounts."""
    return trail.report(db)


@router.get("/transactions/{key}")
def transaction_detail(key: str, db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    txn = db.scalar(select(Txn).where(Txn.key == key))
    if txn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "transaction not found")
    people, accounts = lookups(db)
    evidence = []
    rows = db.execute(
        select(TxnEvidence.role, Observation, Artifact)
        .join(Observation, Observation.id == TxnEvidence.observation_id)
        .join(Artifact, Artifact.id == Observation.artifact_id)
        .where(TxnEvidence.txn_id == txn.id)
    ).all()
    for role, obs, art in rows:
        evidence.append(
            {
                "role": role,
                "template": obs.template,
                "sender": art.sender,
                "subject": art.subject,
                "received_at": art.received_at.astimezone(LOCAL).isoformat(),
                "source": art.source,
                "fields": {
                    "amount": obs.amount_minor,
                    "direction": obs.direction,
                    "status": obs.status,
                    "reference": obs.reference,
                    "counterparty": obs.counterparty_name,
                    "upi_id": obs.counterparty_vpa,
                    "counterparty_account": obs.counterparty_account,
                    "ifsc": obs.counterparty_ifsc,
                    "card": obs.card_last4,
                    "account": obs.account_hint,
                    "balance_after": obs.balance_after_minor,
                },
                # Plain text only; the UI renders it as text, never as HTML.
                "body": (
                    statements.evidence_text(obs)
                    if art.source == pipeline.STATEMENT_SOURCE
                    else art.body[:4000]
                ),
            }
        )
    marks = flagging.for_all(db)
    detail = txn_json(txn, people, accounts)
    detail["explanation"] = txn.explanation
    detail["evidence"] = evidence
    detail["manual"] = manual.artifact_for_reference(db, txn.reference) is not None
    # The name the bank printed, when you renamed it (e.g. paid "ISHAN MEHTA" for Amazon).
    bank_name = next((obs.counterparty_name for role, obs, _ in rows if role == "primary"), None)
    detail["bank_counterparty"] = bank_name if bank_name != txn.counterparty else None
    detail["story"] = _story(db, key, people, accounts)
    detail["trail"] = trail.for_txn(db, txn)
    detail["refund_choices"] = _refund_choices(db, txn)
    _with_flags([detail], marks)
    detail["payee_history"] = flagging.payee_history(db, txn)
    return detail


def _story(
    db: DbSession, key: str, people: dict[int, str], accounts: dict[int, str]
) -> dict[str, Any] | None:
    """The connected transactions ``key`` belongs to (see ``ledger/groups.py``)."""
    gid = groups.group_id_of(db, key)
    group = db.get(TxnGroup, gid) if gid is not None else None
    if group is None:
        return None
    keys = groups.members(db, group.id)
    found = list(db.scalars(select(Txn).where(Txn.key.in_(keys)).order_by(Txn.occurred_at)))
    return {
        "id": group.id,
        "title": group.title,
        "note": group.note,
        "members": [txn_json(t, people, accounts) for t in found],
        # Members whose transaction is gone (e.g. its statement was removed).
        "missing": len(keys) - len(found),
    }


def _with_flags(
    items: list[dict[str, Any]], marks: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Add what is worth a second look to each transaction (see ledger/flags.py)."""
    for item in items:
        mark = marks.get(item["key"])
        item["flags"] = mark["flags"] if mark else []
        item["flagged"] = bool(mark and mark["flagged"])
        item["flag_note"] = mark["note"] if mark else ""
    return items


def _with_stories(db: DbSession, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    titles = groups.titles_for(db, [i["key"] for i in items])
    for item in items:
        item["story"] = titles.get(item["key"])
    return items


class TxnUpdate(BaseModel):
    txn_type: str | None = None
    category: str | None = Field(default=None, max_length=64)
    purpose: str | None = None
    person_id: int | None = None
    note: str | None = Field(default=None, max_length=1000)
    # Who this was, when the bank left it out (e.g. a card refund): shown instead of the bank text.
    counterparty: str | None = Field(default=None, max_length=80)
    # The purchase a refund is money back for (its key), or "none".
    refund_of: str | None = Field(default=None, pattern=r"^(?:[0-9a-f]{20}|none)$")
    void: bool | None = None
    confirmed: bool | None = None
    not_duplicate: bool | None = None
    create_rule: bool = False
    # Start tracking a loan with this transaction's counterparty (creates the contact if new).
    loan_with_counterparty: bool = False

    @field_validator("counterparty")
    @classmethod
    def _payee(cls, v: str | None) -> str | None:
        return " ".join(v.split()) or None if v is not None else None

    @field_validator("txn_type")
    @classmethod
    def _type(cls, v: str | None) -> str | None:
        return cat.check_choice(v, cat.TXN_TYPES, "transaction type")

    @field_validator("category")
    @classmethod
    def _category(cls, v: str | None) -> str | None:
        return cat.check_choice(v, cat.ALL_CATEGORIES, "category")

    @field_validator("purpose")
    @classmethod
    def _purpose(cls, v: str | None) -> str | None:
        return cat.check_choice(v, cat.ALL_PURPOSES, "purpose")


@router.patch("/transactions/{key}")
def update_transaction(
    key: str, body: TxnUpdate, db: DbSession, session: CurrentSession, settings: AppSettings
) -> dict[str, Any]:
    txn = db.scalar(select(Txn).where(Txn.key == key))
    if txn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "transaction not found")
    provided = body.model_fields_set - {"create_rule", "not_duplicate", "loan_with_counterparty"}
    before = _audited(txn)
    require_person(db, body.person_id)
    try:
        if body.create_rule:
            answers.check_rule_possible(txn)
        answers.record_answers(
            db,
            txn,
            body.model_dump(),
            provided,
            create_rule=body.create_rule,
            not_duplicate=bool(body.not_duplicate),
            loan_with_counterparty=body.loan_with_counterparty,
        )
    except answers.AnswerError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    rebuild(db, settings)
    after = db.scalar(select(Txn).where(Txn.key == key))
    now = _audited(after) if after is not None else {}
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="txn.update",
        object_type="txn",
        object_id=key,
        details={
            "fields": sorted(provided),
            "changes": {f: [before[f], now.get(f)] for f in before if before[f] != now.get(f)},
        },
    )
    db.commit()
    return transaction_detail(key, db, session)


# What the change history keeps: the classification, before and after. Never the amount, note
# or bank text, so the history isn't a second copy of your financial data.
_AUDITED = ("txn_type", "category", "purpose", "person_id", "status")


def _audited(txn: Txn) -> dict[str, Any]:
    values: dict[str, Any] = {f: getattr(txn, f) for f in _AUDITED}
    values["payee_named"] = txn.counterparty is not None
    return values


@router.get("/review")
def review(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    people, accounts = lookups(db)
    rows = db.scalars(
        select(Txn).where(Txn.needs_review.is_(True)).order_by(Txn.amount_minor.desc())
    )
    decided = flagging.decided_by_payee(db)
    marks = flagging.for_all(db)
    items = [
        txn_json(t, people, accounts)
        | {
            "explanation": t.explanation,
            "refund_choices": _refund_choices(db, t),
            "suggestion": flagging.suggestion(db, t, decided),
        }
        for t in rows
    ]
    return {"items": _with_flags(items, marks)}


def _refund_choices(db: DbSession, txn: Txn) -> list[dict[str, Any]]:
    """For a refund waiting for "which purchase was this for?": the purchases it could be."""
    if txn.txn_type != "refund" or txn.linked_key or not txn.needs_review:
        return []
    pool = list(
        db.scalars(
            select(Txn).where(
                Txn.txn_type == "expense",
                Txn.occurred_at >= txn.occurred_at - pipeline.REFUND_MATCH_WINDOW,
                Txn.occurred_at <= txn.occurred_at,
            )
        )
    )
    refunded: dict[str, int] = {
        key: int(total)
        for key, total in db.execute(
            select(Txn.linked_key, func.sum(Txn.amount_minor))
            .where(Txn.txn_type == "refund", Txn.linked_key.is_not(None))
            .group_by(Txn.linked_key)
        ).all()
        if key is not None
    }
    return [
        {
            "key": t.key,
            "date": t.occurred_at.astimezone(LOCAL).date().isoformat(),
            "amount": t.amount_minor,
            "counterparty": t.counterparty,
        }
        for t in pipeline.refund_candidates(txn, pool, refunded)[:8]
    ]


@router.get("/tips")
def tips(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    """Tips built only from the user's own transactions (see ledger/tips.py)."""
    from munshi.ledger.tips import tips as build

    return {"items": build(db, today())}
