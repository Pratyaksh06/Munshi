"""Investment holdings: portfolios whose value the user copies in from the provider's app."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from munshi.api.common import Name
from munshi.api.deps import CurrentSession, DbSession, RequestCurrency
from munshi.ledger import categories as cat
from munshi.ledger.networth import holding_entry
from munshi.ledger.reports import load_txns
from munshi.platform.db import scope_to_currency
from munshi.platform.models import Holding
from munshi.platform.models.audit import record_audit
from munshi.platform.models.base import utcnow

router = APIRouter(prefix="/api/holdings", tags=["holdings"])


class HoldingIn(BaseModel):
    name: Name
    provider: str | None = Field(default=None, max_length=64)
    category: str = "Mutual funds / SIP"
    invested: int = Field(ge=0, description="minor units of the holding's currency")
    value: int = Field(ge=0, description="minor units")
    as_of: date
    monthly_sip: int | None = Field(default=None, ge=0, description="minor units")

    @field_validator("category")
    @classmethod
    def _category(cls, v: str) -> str:
        if v not in cat.INVESTMENT_CATEGORIES:
            raise ValueError(f"unknown investment category: {v!r}")
        return v


class HoldingPatch(BaseModel):
    """A new reading from the provider's app (any subset of fields)."""

    name: Name = ""  # the default is never applied: only fields that were sent are
    provider: str | None = Field(default=None, max_length=64)
    invested: int = Field(default=0, ge=0)
    value: int = Field(default=0, ge=0)
    as_of: date = date.min
    monthly_sip: int | None = Field(default=None, ge=0)


def _json(h: Holding, db: DbSession) -> dict[str, Any]:
    return holding_entry(h, load_txns(db)) | {"name": h.name}


@router.get("")
def list_holdings(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    return {"items": [_json(h, db) for h in db.scalars(select(Holding).order_by(Holding.id))]}


@router.post("", status_code=status.HTTP_201_CREATED)
def add_holding(
    body: HoldingIn, db: DbSession, session: CurrentSession, currency: RequestCurrency
) -> dict[str, Any]:
    h = Holding(
        currency=currency,
        name=body.name,
        provider=body.provider,
        category=body.category,
        invested_minor=body.invested,
        value_minor=body.value,
        as_of=body.as_of,
        monthly_sip_minor=body.monthly_sip,
    )
    db.add(h)
    db.flush()
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="holding.add",
        object_type="holding",
        object_id=h.id,
    )
    db.commit()
    scope_to_currency(db, h.currency)  # its SIP total counts only this currency's debits
    return _json(h, db)


@router.patch("/{holding_id}")
def update_holding(
    holding_id: int, body: HoldingPatch, db: DbSession, session: CurrentSession
) -> dict[str, Any]:
    h = db.get(Holding, holding_id)
    if h is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "holding not found")
    fields = body.model_dump(exclude_unset=True)
    column = {
        "invested": "invested_minor",
        "value": "value_minor",
        "monthly_sip": "monthly_sip_minor",
    }
    for name, value in fields.items():
        setattr(h, column.get(name, name), value)
    h.updated_at = utcnow()
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="holding.update",
        object_type="holding",
        object_id=h.id,
        details={"fields": sorted(fields)},
    )
    db.commit()
    scope_to_currency(db, h.currency)
    return _json(h, db)


@router.delete("/{holding_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_holding(holding_id: int, db: DbSession, session: CurrentSession) -> None:
    h = db.get(Holding, holding_id)
    if h is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "holding not found")
    db.delete(h)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="holding.delete",
        object_type="holding",
        object_id=holding_id,
    )
    db.commit()
