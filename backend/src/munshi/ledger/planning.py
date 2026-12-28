"""Planning figures built from the ledger: the cash cushion and budget progress.

Descriptive arithmetic only. The cushion says how many months of your recent spending the money
you can see would cover; it does not say how much you should hold.
"""

from __future__ import annotations

import calendar
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.ledger.reports import add_months, load_txns, local_bounds, month_start, totals
from munshi.platform.models import Budget

TOTAL = "Total"  # the pseudo-category: a limit on all spending together


def monthly_need(db: Session, today: date, months: int = 3) -> tuple[int, int]:
    """Average monthly spending (card/UPI spending plus cash taken out) over the last
    ``months`` COMPLETE months that have data. Returns (average, months used)."""
    needs: list[int] = []
    first = month_start(today)
    for i in range(1, months + 1):
        start = add_months(first, -i)
        end = first if i == 1 else add_months(first, -(i - 1))
        lo, hi = local_bounds(start, end - date.resolution)
        t = totals(load_txns(db, lo, hi))
        if t.expenses or t.income:
            needs.append(t.expenses + t.cash_withdrawn)
    return (sum(needs) // len(needs), len(needs)) if needs else (0, 0)


def cushion(db: Session, today: date, own_liquid: int, in_family_accounts: int) -> dict[str, Any]:
    """Months of spending covered by what is in your own bank accounts, and also counting the
    money family statements show still sitting in their accounts (not yours to spend freely)."""
    need, used = monthly_need(db, today)
    return {
        "monthly_need": need,
        "months_used": used,
        "own_liquid": own_liquid,
        "in_family_accounts": in_family_accounts,
        "months_own": round(own_liquid / need, 1) if need else None,
        "months_with_family": round((own_liquid + in_family_accounts) / need, 1) if need else None,
        "basis": (
            f"Average of the last {used} full month(s) of spending plus cash withdrawn; "
            "your tracked bank balances only. Savings in deposits or funds are not counted "
            "as cash here."
            if used
            else "Not enough complete months of data yet."
        ),
    }


def budget_progress(db: Session, today: date) -> list[dict[str, Any]]:
    """Each budget against this month so far, with a straight-line projection to month end."""
    start = month_start(today)
    end = add_months(start, 1) - date.resolution
    lo, hi = local_bounds(start, end)
    t = totals(load_txns(db, lo, hi))
    days_in = calendar.monthrange(today.year, today.month)[1]
    elapsed = max(today.day, 1)
    out = []
    for b in db.scalars(select(Budget).order_by(Budget.id)):
        spent = t.expenses if b.category == TOTAL else t.by_category.get(b.category, 0)
        projected = round(spent / elapsed * days_in)
        out.append(
            {
                "id": b.id,
                "category": b.category,
                "limit": b.monthly_minor,
                "spent": spent,
                "pct": round(spent / b.monthly_minor * 100) if b.monthly_minor else None,
                "projected": projected,
                "status": (
                    "over"
                    if spent > b.monthly_minor
                    else "on_track_to_exceed"
                    if projected > b.monthly_minor
                    else "ok"
                ),
            }
        )
    return out
