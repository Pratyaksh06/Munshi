"""Making sense of transactions: entries added by hand, and connected transactions (stories)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import select

from munshi.api.common import rebuild, require_person
from munshi.api.deps import AppSettings, CurrentSession, DbSession, RequestCurrency
from munshi.api.routes_finance import transaction_detail
from munshi.domain.money import Money
from munshi.ledger import categories as cat
from munshi.ledger import groups, manual, pipeline
from munshi.ledger.answers import contact_for
from munshi.platform.db import scope_to_currency
from munshi.platform.models import Decision, Observation, Txn, TxnGroup
from munshi.platform.models.audit import record_audit

router = APIRouter(prefix="/api", tags=["stories"])

TXN_KEY = r"^[0-9a-f]{20}$"


class ManualIn(BaseModel):
    date: date
    direction: Literal["debit", "credit"] = "debit"
    amount: str = Field(min_length=1, max_length=20)  # whole units, e.g. "6480" or "6,480.00"
    description: str = Field(min_length=1, max_length=80)  # what / where: "Amazon"
    txn_type: Literal["expense", "income"] = "expense"
    category: str | None = Field(default=None, max_length=64)
    paid_from: Literal["cash", "person"] = "cash"
    person_id: int | None = None
    # A new contact's name when the person who paid isn't known yet.
    person_name: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=1000)
    # The bank payment that paid this person back: it becomes "repaying what I borrowed" and
    # both are connected into one story.
    repays: str | None = Field(default=None, pattern=TXN_KEY)

    @field_validator("category")
    @classmethod
    def _category(cls, v: str | None) -> str | None:
        return cat.check_choice(v, cat.ALL_CATEGORIES, "category")

    @field_validator("description", "person_name", "note")
    @classmethod
    def _tidy(cls, v: str | None) -> str | None:
        return " ".join(v.split()) or None if v is not None else None


def _txn(db: DbSession, key: str) -> Txn:
    txn = db.scalar(select(Txn).where(Txn.key == key))
    if txn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "transaction not found")
    return txn


def _put(db: DbSession, key: str, kind: str, value: str | None) -> None:
    existing = db.scalar(select(Decision).where(Decision.txn_key == key, Decision.kind == kind))
    if existing is None:
        db.add(Decision(txn_key=key, kind=kind, value=value))
    else:
        existing.value = value


@router.post("/manual-transactions", status_code=status.HTTP_201_CREATED)
def add_manual(
    body: ManualIn,
    db: DbSession,
    session: CurrentSession,
    settings: AppSettings,
    currency: RequestCurrency,
) -> dict[str, Any]:
    try:
        minor = Money.parse(body.amount, currency).minor
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "not an amount") from exc
    repaid = _txn(db, body.repays) if body.repays else None
    if repaid is not None and (repaid.direction != "debit" or repaid.status != "posted"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only a payment you made can repay someone."
        )
    if repaid is not None and repaid.currency != currency:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"That payment is in {repaid.currency}; this entry is in {currency}.",
        )
    person_id = body.person_id
    if body.paid_from == "person" and person_id is None:
        name = body.person_name or (repaid.counterparty if repaid is not None else None)
        if not name:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose who paid for you.")
        person_id = contact_for(db, name).id
    require_person(db, person_id)
    category = body.category or (
        cat.keyword_category(body.description) or "Uncategorized"
        if body.txn_type == "expense"
        else "Other income"
    )
    try:
        artifact = manual.create(
            db,
            manual.Entry(
                day=body.date.isoformat(),
                direction=body.direction,
                amount_minor=minor,
                currency=currency,
                description=body.description,
                txn_type=body.txn_type,
                category=category,
                paid_from=body.paid_from,
                person_id=person_id if body.paid_from == "person" else None,
                note=body.note,
            ),
        )
    except manual.ManualError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    obs = db.scalar(select(Observation).where(Observation.artifact_id == artifact.id))
    if obs is None:  # manual.create always stores one
        raise RuntimeError("manual entry without its observation")
    key = pipeline.txn_key(pipeline.identity(obs))
    if repaid is not None:
        _put(db, repaid.key, "txn_type", "loan")
        _put(db, repaid.key, "person_id", str(person_id))
        _put(db, repaid.key, "purpose", "loan_repaid")
        groups.connect(db, key, [repaid.key], title=body.description, note=body.note)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="txn.add_manual",
        object_type="txn",
        object_id=key,
        details={"paid_from": body.paid_from, "repays": body.repays},
    )
    rebuild(db, settings)
    db.commit()
    scope_to_currency(db, currency)
    return transaction_detail(key, db, session)


@router.delete("/manual-transactions/{key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_manual(key: str, db: DbSession, session: CurrentSession, settings: AppSettings) -> None:
    txn = _txn(db, key)
    artifact = manual.artifact_for_reference(db, txn.reference)
    if artifact is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only transactions you added can be deleted."
        )
    groups.disconnect(db, key)
    manual.delete_entry(db, artifact, key)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="txn.delete_manual",
        object_type="txn",
        object_id=key,
    )
    rebuild(db, settings)
    db.commit()


class ConnectIn(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=groups.MAX_MEMBERS - 1)
    title: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("keys")
    @classmethod
    def _keys(cls, v: list[str]) -> list[str]:
        for k in v:
            if len(k) != 20 or any(ch not in "0123456789abcdef" for ch in k):
                raise ValueError("not a transaction key")
        return v


@router.post("/transactions/{key}/connect")
def connect(key: str, body: ConnectIn, db: DbSession, session: CurrentSession) -> dict[str, Any]:
    for k in [key, *body.keys]:
        _txn(db, k)
    try:
        group = groups.connect(db, key, body.keys, title=body.title, note=body.note)
    except groups.GroupError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="txn.connect",
        object_type="txn_group",
        object_id=group.id,
        details={"members": groups.members(db, group.id)},
    )
    db.commit()
    return transaction_detail(key, db, session)


@router.delete("/transactions/{key}/connect")
def disconnect(key: str, db: DbSession, session: CurrentSession) -> dict[str, Any]:
    _txn(db, key)
    groups.disconnect(db, key)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="txn.disconnect",
        object_type="txn",
        object_id=key,
    )
    db.commit()
    return transaction_detail(key, db, session)


class GroupUpdate(BaseModel):
    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
        | None
    ) = None
    note: str | None = Field(default=None, max_length=1000)


@router.patch("/groups/{group_id}")
def update_group(
    group_id: int, body: GroupUpdate, db: DbSession, session: CurrentSession
) -> dict[str, Any]:
    group = db.get(TxnGroup, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "story not found")
    changed = []
    if body.title is not None:
        group.title = body.title
        changed.append("title")
    if "note" in body.model_fields_set:
        group.note = (body.note or "").strip() or None
        changed.append("note")
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="txn.group_update",
        object_type="txn_group",
        object_id=group.id,
        details={"fields": changed},
    )
    db.commit()
    return {"id": group.id, "title": group.title, "note": group.note}
