"""Loan accounts (what you owe a bank) and monthly budgets."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from munshi.api.common import Name, today
from munshi.api.deps import CurrentSession, DbSession, RequestCurrency
from munshi.ledger import categories as cat
from munshi.ledger import planning
from munshi.ledger.loans import loan_entries
from munshi.ledger.reports import load_txns
from munshi.platform.db import scope_to_currency
from munshi.platform.models import Budget, LoanAccount
from munshi.platform.models.audit import record_audit
from munshi.platform.models.base import utcnow

router = APIRouter(prefix="/api", tags=["planning"])


class LoanIn(BaseModel):
    name: Name
    lender: str | None = Field(default=None, max_length=64)
    outstanding: int = Field(ge=0, description="minor units, as the lender's statement shows")
    as_of: date
    rate_percent: float | None = Field(default=None, ge=0, le=60)
    emi: int | None = Field(default=None, ge=0, description="minor units per month")


class LoanPatch(BaseModel):
    name: Name = ""  # the default is never applied: only fields that were sent are
    lender: str | None = Field(default=None, max_length=64)
    outstanding: int = Field(default=0, ge=0)
    as_of: date = date.min
    rate_percent: float | None = Field(default=None, ge=0, le=60)
    emi: int | None = Field(default=None, ge=0)


def _loans(db: DbSession) -> list[dict[str, Any]]:
    return loan_entries(db, load_txns(db), today())


@router.get("/loan-accounts")
def list_loans(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    return {"items": _loans(db)}


@router.post("/loan-accounts", status_code=status.HTTP_201_CREATED)
def add_loan(
    body: LoanIn, db: DbSession, session: CurrentSession, currency: RequestCurrency
) -> dict[str, Any]:
    loan = LoanAccount(
        currency=currency,
        name=body.name,
        lender=body.lender,
        outstanding_minor=body.outstanding,
        as_of=body.as_of,
        rate_bps=round(body.rate_percent * 100) if body.rate_percent is not None else None,
        emi_minor=body.emi,
    )
    db.add(loan)
    db.flush()
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="loan_account.add",
        object_type="loan_account",
        object_id=loan.id,
    )
    db.commit()
    scope_to_currency(db, currency)
    return {"items": _loans(db)}


@router.patch("/loan-accounts/{loan_id}")
def update_loan(
    loan_id: int, body: LoanPatch, db: DbSession, session: CurrentSession
) -> dict[str, Any]:
    loan = db.get(LoanAccount, loan_id)
    if loan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "loan not found")
    fields = body.model_dump(exclude_unset=True)
    column = {"outstanding": "outstanding_minor", "emi": "emi_minor"}
    for name, value in fields.items():
        if name == "rate_percent":
            loan.rate_bps = None if value is None else round(value * 100)
        else:
            setattr(loan, column.get(name, name), value)
    loan.updated_at = utcnow()
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="loan_account.update",
        object_type="loan_account",
        object_id=loan.id,
        details={"fields": sorted(fields)},
    )
    db.commit()
    scope_to_currency(db, loan.currency)
    return {"items": _loans(db)}


@router.delete("/loan-accounts/{loan_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_loan(loan_id: int, db: DbSession, session: CurrentSession) -> None:
    loan = db.get(LoanAccount, loan_id)
    if loan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "loan not found")
    db.delete(loan)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="loan_account.delete",
        object_type="loan_account",
        object_id=loan_id,
    )
    db.commit()


class BudgetIn(BaseModel):
    category: str = Field(min_length=1, max_length=64)
    limit: int = Field(gt=0, description="minor units per month")

    @field_validator("category")
    @classmethod
    def _category(cls, v: str) -> str:
        if v != planning.TOTAL and v not in cat.EXPENSE_CATEGORIES:
            raise ValueError(f"unknown spending category: {v!r}")
        return v


@router.get("/budgets")
def list_budgets(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    return {
        "items": planning.budget_progress(db, today()),
        "categories": [planning.TOTAL, *cat.EXPENSE_CATEGORIES],
    }


@router.put("/budgets")
def set_budget(
    body: BudgetIn, db: DbSession, session: CurrentSession, currency: RequestCurrency
) -> dict[str, Any]:
    """Create or change the monthly limit for a category (in the currency being viewed)."""
    budget = db.scalar(
        select(Budget).where(Budget.category == body.category, Budget.currency == currency)
    )
    if budget is None:
        budget = Budget(category=body.category, monthly_minor=body.limit, currency=currency)
        db.add(budget)
    else:
        budget.monthly_minor = body.limit
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="budget.set",
        object_type="budget",
        object_id=body.category,
    )
    db.commit()
    scope_to_currency(db, currency)
    return {"items": planning.budget_progress(db, today())}


@router.delete("/budgets/{budget_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_budget(budget_id: int, db: DbSession, session: CurrentSession) -> None:
    budget = db.get(Budget, budget_id)
    if budget is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "budget not found")
    db.delete(budget)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="budget.delete",
        object_type="budget",
        object_id=budget_id,
    )
    db.commit()
