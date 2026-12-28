"""Bank loans (education loan etc.): what is still owed, what it costs, when it ends.

The lender's own statement is the truth. The user enters the outstanding balance it showed on
a date; repayments the ledger saw after that date reduce it, and, when a rate is given, simple
interest on the entered balance is added. Everything derived is labelled an estimate.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain import display
from munshi.domain.timeutil import LOCAL
from munshi.platform.models import LoanAccount, Txn


def _months_to_clear(balance: int, rate_bps: int | None, emi: int | None) -> int | None:
    """Whole months until the balance is paid at ``emi``; None if it never is (or unknown)."""
    if not emi or balance <= 0:
        return 0 if balance <= 0 else None
    if not rate_bps:
        return math.ceil(balance / emi)
    r = rate_bps / 10_000 / 12
    if emi <= balance * r:
        return None
    return math.ceil(-math.log(1 - r * balance / emi) / math.log(1 + r))


def loan_entry(loan: LoanAccount, txns: list[Txn], single: bool, today: date) -> dict[str, Any]:
    paid = 0
    if single:  # with several loans a repayment can't be told apart: don't guess
        for t in txns:
            if (
                t.txn_type == "loan_repayment"
                and t.status == "posted"
                and t.direction == "debit"
                and t.occurred_at.astimezone(LOCAL).date() > loan.as_of
            ):
                paid += t.amount_minor
    days = max((today - loan.as_of).days, 0)
    interest = round(loan.outstanding_minor * (loan.rate_bps or 0) / 10_000 * days / 365)
    now = max(loan.outstanding_minor + interest - paid, 0)
    months = _months_to_clear(now, loan.rate_bps, loan.emi_minor)
    basis = f"Lender showed {display.text(loan.outstanding_minor)} on {loan.as_of:%d %b %Y}"
    if single:
        basis += f"; {display.text(paid)} repaid since"
    if interest:
        basis += f"; about {display.text(interest)} interest accrued (estimate)"
    return {
        "id": loan.id,
        "label": loan.name,
        "lender": loan.lender,
        "amount": now,
        "basis": basis,
        "loan": {
            "id": loan.id,
            "outstanding": loan.outstanding_minor,
            "as_of": loan.as_of.isoformat(),
            "rate_bps": loan.rate_bps,
            "emi": loan.emi_minor,
            "repaid_since": paid,
            "interest_since": interest,
            "months_left": months,
            "payoff_by": _add_months(today, months).isoformat() if months else None,
            "interest_per_year": round(now * (loan.rate_bps or 0) / 10_000),
            "estimate": True,
        },
    }


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, 28))


def loan_entries(db: Session, txns: list[Txn], today: date) -> list[dict[str, Any]]:
    loans = list(db.scalars(select(LoanAccount).order_by(LoanAccount.id)))
    return [loan_entry(loan, txns, len(loans) == 1, today) for loan in loans]
