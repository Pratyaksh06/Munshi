"""Regular payments: rent, SIPs, EMIs, subscriptions, the weekly milk, found from your own history.

A payee is a regular payment when you paid it at least three times at a steady interval: weekly,
every two weeks, monthly, every three months or yearly. For each one this works out when the
next payment is due, what it costs per month, and whether it needs a look: it is late, it has
stopped, or its price changed. Only posted debits count, and an amount that was refunded or a
payment that failed is never part of a series. Nothing here changes a total; it only reads.
"""

from __future__ import annotations

import calendar
import itertools
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain.timeutil import LOCAL
from munshi.ledger import categories as cat
from munshi.ledger.pipeline.learning import payee_key
from munshi.platform.models import Txn

MIN_PAYMENTS = 3
SHARE_ON_PACE = 0.7  # intervals that must fit the cadence
PRICE_CHANGE = 0.05  # a change of this much in a fixed amount is worth saying
STOPPED_AFTER = 2.5  # intervals of silence before a payment counts as stopped
KINDS = ("expense", "investment", "loan_repayment")

# name, interval in days, the range of days between two payments that still fits it
CADENCES: list[tuple[str, int, tuple[int, int]]] = [
    ("weekly", 7, (6, 8)),
    ("fortnightly", 14, (12, 16)),
    ("monthly", 30, (26, 35)),
    ("quarterly", 91, (84, 98)),
    ("yearly", 365, (350, 380)),
]


@dataclass(frozen=True)
class Series:
    payee: str
    category: str | None
    txn_type: str
    cadence: str
    every_days: int
    payments: int
    first: date
    last: date
    last_amount: int
    usual_amount: int
    fixed_amount: bool  # the same amount each time (a bill that varies is not)
    previous_amount: int | None  # set when a fixed amount just changed
    next_due: date
    status: str  # on_time | late | stopped
    monthly_cost: int
    currency: str


def _cadence(intervals: list[int]) -> tuple[str, int] | None:
    for name, nominal, (low, high) in CADENCES:
        fits = sum(1 for d in intervals if low <= d <= high)
        if fits / len(intervals) >= SHARE_ON_PACE:
            return name, nominal
    return None


def _plus_months(d: date, n: int) -> date:
    """The same day of a later month; the last day when that month is shorter (31 Jan -> 28 Feb)."""
    index = d.year * 12 + d.month - 1 + n
    year, month = divmod(index, 12)
    return d.replace(
        year=year, month=month + 1, day=min(d.day, calendar.monthrange(year, month + 1)[1])
    )


def _next(last: date, cadence: str, typical: int) -> date:
    months = {"monthly": 1, "quarterly": 3, "yearly": 12}.get(cadence)
    return _plus_months(last, months) if months else last + timedelta(days=typical)


def find(db: Session, today: date) -> list[Series]:
    """Every regular payment in the ledger, most expensive per month first."""
    rows = db.scalars(
        select(Txn).where(
            Txn.status == "posted",
            Txn.direction == "debit",
            Txn.txn_type.in_(KINDS),
            Txn.counterparty.is_not(None),
        )
    )
    by_payee: dict[tuple[str, str], list[Txn]] = defaultdict(list)
    for t in rows:
        key = payee_key(t.counterparty)
        if key:
            by_payee[(key, t.currency)].append(t)

    found: list[Series] = []
    for payments in by_payee.values():
        if len(payments) < MIN_PAYMENTS:
            continue
        payments.sort(key=lambda t: t.occurred_at)
        days = [t.occurred_at.astimezone(LOCAL).date() for t in payments]
        # Two payments in one day are one payment as far as the rhythm goes.
        distinct = sorted(set(days))
        if len(distinct) < MIN_PAYMENTS:
            continue
        intervals = [(b - a).days for a, b in itertools.pairwise(distinct)]
        fit = _cadence(intervals)
        if fit is None:
            continue
        cadence, nominal = fit
        typical = round(statistics.median(intervals))
        amounts = [t.amount_minor for t in payments]
        usual = round(statistics.median(amounts))
        fixed = max(amounts) - min(amounts) <= usual * 0.02 or (
            len(set(amounts[:-1])) == 1 and len(amounts) >= 4
        )
        last = payments[-1]
        previous = None
        if (
            len(amounts) >= 4
            and len(set(amounts[:-1])) == 1
            and abs(amounts[-1] - amounts[-2]) > amounts[-2] * PRICE_CHANGE
        ):
            previous, fixed = amounts[-2], True
        next_due = _next(distinct[-1], cadence, typical)
        grace = max(5, round(nominal * 0.15))
        if (today - distinct[-1]).days > nominal * STOPPED_AFTER:
            status = "stopped"
        elif today > next_due + timedelta(days=grace):
            status = "late"
        else:
            status = "on_time"
        every = nominal if cadence != "monthly" else 30
        found.append(
            Series(
                payee=cat.merchant_name(last.counterparty),
                category=last.category,
                txn_type=last.txn_type,
                cadence=cadence,
                every_days=every,
                payments=len(payments),
                first=distinct[0],
                last=distinct[-1],
                last_amount=amounts[-1],
                usual_amount=usual,
                fixed_amount=fixed,
                previous_amount=previous,
                next_due=next_due,
                status=status,
                monthly_cost=0 if status == "stopped" else round(amounts[-1] * 30.4 / every),
                currency=last.currency,
            )
        )
    found.sort(key=lambda s: (s.status == "stopped", -s.monthly_cost, s.payee))
    return found
