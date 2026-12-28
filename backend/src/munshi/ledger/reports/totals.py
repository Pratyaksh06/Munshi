"""The sums everything else is built from: a period's income, spending and savings."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain.timeutil import LOCAL
from munshi.ledger.journal import lines_for
from munshi.platform.models import Txn


def local_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """[start, end] inclusive dates in the local time zone → aware datetimes [lo, hi)."""
    lo = datetime.combine(start, time.min, tzinfo=LOCAL)
    hi = datetime.combine(end + timedelta(days=1), time.min, tzinfo=LOCAL)
    return lo, hi


def month_start(d: date) -> date:
    return d.replace(day=1)


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


@dataclass
class Totals:
    income: int = 0
    expenses: int = 0
    investments: int = 0
    cash_withdrawn: int = 0
    own_transfers: int = 0
    family_out: int = 0
    family_in: int = 0
    loans_out: int = 0  # lent to people / paid back what you borrowed (non-family)
    loans_in: int = 0  # repaid to you / borrowed (non-family)
    loan_repayments: int = 0
    unresolved_amount: int = 0
    unresolved_in: int = 0  # money in of unknown type, kept out of every total
    unresolved_out: int = 0
    unresolved_count: int = 0
    net_cash_flow: int = 0
    by_category: dict[str, int] = field(default_factory=dict)
    income_by_category: dict[str, int] = field(default_factory=dict)

    @property
    def savings_rate(self) -> float | None:
        if self.income <= 0:
            return None
        return (self.income - self.expenses) / self.income

    @property
    def invested_rate(self) -> float | None:
        """Share of income that went into investments: the one saving the bank data proves."""
        if self.income <= 0:
            return None
        return self.investments / self.income


def load_txns(db: Session, lo: datetime | None = None, hi: datetime | None = None) -> list[Txn]:
    q = select(Txn).order_by(Txn.occurred_at)
    if lo is not None:
        q = q.where(Txn.occurred_at >= lo)
    if hi is not None:
        q = q.where(Txn.occurred_at < hi)
    return list(db.scalars(q))


def totals(txns: list[Txn]) -> Totals:
    t = Totals()
    by_cat: dict[str, int] = defaultdict(int)
    inc_cat: dict[str, int] = defaultdict(int)
    for txn in txns:
        if txn.needs_review:
            t.unresolved_count += 1
        if txn.status != "posted":
            continue
        if txn.txn_type == "family":
            if txn.direction == "debit":
                t.family_out += txn.amount_minor
            else:
                t.family_in += txn.amount_minor
        elif txn.txn_type == "loan":
            if txn.direction == "debit":
                t.loans_out += txn.amount_minor
            else:
                t.loans_in += txn.amount_minor
        for line in lines_for(txn):
            kind, _, rest = line.account.partition(":")
            if kind == "expense":
                by_cat[rest] += line.amount
                t.expenses += line.amount
            elif kind == "income":
                inc_cat[rest] += -line.amount
                t.income += -line.amount
            elif kind == "suspense":
                t.unresolved_amount += abs(line.amount)
                if txn.direction == "credit":
                    t.unresolved_in += abs(line.amount)
                else:
                    t.unresolved_out += abs(line.amount)
            elif line.account == "asset:investments":
                t.investments += line.amount
            elif line.account == "asset:cash" and txn.txn_type == "cash_withdrawal":
                t.cash_withdrawn += line.amount
            elif line.account == "asset:transit:own" and line.amount > 0:
                t.own_transfers += line.amount
            elif line.account == "liability:loans":
                t.loan_repayments += line.amount
            elif line.account.startswith("asset:bank:"):
                t.net_cash_flow += line.amount
    t.by_category = dict(sorted(((k, v) for k, v in by_cat.items() if v), key=lambda kv: -kv[1]))
    t.income_by_category = dict(sorted(inc_cat.items(), key=lambda kv: -kv[1]))
    return t


def totals_json(t: Totals) -> dict[str, Any]:
    return {
        "income": t.income,
        "expenses": t.expenses,
        "investments": t.investments,
        "cash_withdrawn": t.cash_withdrawn,
        "own_transfers": t.own_transfers,
        "family_out": t.family_out,
        "family_in": t.family_in,
        "loans_out": t.loans_out,
        "loans_in": t.loans_in,
        "loan_repayments": t.loan_repayments,
        "unresolved_amount": t.unresolved_amount,
        "unresolved_in": t.unresolved_in,
        "unresolved_out": t.unresolved_out,
        "unresolved_count": t.unresolved_count,
        "net_cash_flow": t.net_cash_flow,
        "savings_rate": t.savings_rate,
        "invested_rate": t.invested_rate,
        "by_category": [{"category": k, "amount": v} for k, v in t.by_category.items()],
        "income_by_category": [
            {"category": k, "amount": v} for k, v in t.income_by_category.items()
        ],
    }


def previous_range(start: date, end: date) -> tuple[date, date]:
    """The period to compare with. Month-aligned periods compare with the same days of the
    previous month(s) - 1-15 Oct with 1-15 Sep, September with August, a year to date (the
    financial year is Jan-Dec) with the same span a year earlier - because salary and bills
    fall on fixed days of the month. Any other range compares with the equally long range just
    before it."""
    if start.day != 1:
        span = (end - start).days + 1
        return start - timedelta(days=span), start - timedelta(days=1)
    months = (end.year - start.year) * 12 + end.month - start.month + 1
    if start.month == 1 and months > 3:  # (financial) year to date: year on year
        months = 12
    prev_start = add_months(start, -months)
    shifted = add_months(end.replace(day=1), -months)
    last_day = add_months(shifted, 1) - timedelta(days=1)
    if end == add_months(end.replace(day=1), 1) - timedelta(days=1):  # whole months
        return prev_start, last_day
    return prev_start, shifted.replace(day=min(end.day, last_day.day))
