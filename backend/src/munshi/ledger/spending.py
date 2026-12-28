"""Spending analysis: month / salary cycle / year (the financial year, Jan-Dec), broad group →
category → merchant → transaction, with the previous period and a 12-period trend.

A salary cycle runs from the day a salary is credited to the day before the next one, so the
money of one pay packet is measured against what it was spent on. The salary arrives on the last
working day of the month; the actual credit date is used whenever it is in the data, otherwise
the expected one (the month's last weekday; bank holidays aren't known).

Amounts are expense journal lines, the same figures as everywhere else in the app: transfers,
family money, loans, investments and cash withdrawals are never spending, and a refund reduces
the spending of its category (and shows as a negative entry for its merchant).
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from munshi.domain.timeutil import LOCAL
from munshi.ledger import categories as cat
from munshi.ledger.journal import lines_for
from munshi.ledger.reports import add_months, load_txns, local_bounds, month_start, totals
from munshi.platform.models import Txn


@dataclass(frozen=True)
class Period:
    kind: str  # month | cycle | year
    key: str  # "2026-10" | "S2026-09" | "2026"
    start: date
    end: date  # inclusive
    label: str

    def previous(self) -> Period:
        if self.kind == "month":
            return month_period(add_months(self.start, -1))
        if self.key.startswith("TY"):
            return parse_period(f"TY{self.start.year - 1}")
        return parse_period(str(self.start.year - 1))

    def next(self) -> Period:
        if self.kind == "month":
            return month_period(add_months(self.start, 1))
        if self.key.startswith("TY"):
            return parse_period(f"TY{self.start.year + 1}")
        return parse_period(str(self.start.year + 1))


# ---------------------------------------------------------------- salary cycles

SALARY_CATEGORY = "Salary"
# A credit counts as a month's salary when it lands this close to that month's expected date.
_EARLY, _LATE = timedelta(days=10), timedelta(days=7)


def last_working_day(year: int, month: int) -> date:
    """The month's last weekday (Monday-Friday)."""
    day = date.fromordinal(add_months(date(year, month, 1), 1).toordinal() - 1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


@dataclass(frozen=True)
class SalaryCredit:
    day: date
    amount: int
    key: str


def salary_credits(db: Session) -> list[SalaryCredit]:
    """Every posted salary credit, oldest first (classified Salary by rules or by you)."""
    rows = db.scalars(
        select(Txn)
        .where(
            Txn.category == SALARY_CATEGORY,
            Txn.txn_type == "income",
            Txn.direction == "credit",
            Txn.status == "posted",
        )
        .order_by(Txn.occurred_at)
    )
    return [
        SalaryCredit(t.occurred_at.astimezone(LOCAL).date(), t.amount_minor, t.key) for t in rows
    ]


def salary_day(
    credits: list[SalaryCredit], year: int, month: int
) -> tuple[date, SalaryCredit | None]:
    """When the salary of ``month`` was credited (or is expected), and the credit if any."""
    expected = last_working_day(year, month)
    near = [c for c in credits if expected - _EARLY <= c.day <= expected + _LATE]
    if not near:
        return expected, None
    best = min(near, key=lambda c: (abs((c.day - expected).days), -c.amount))
    return best.day, best


def _today() -> date:
    return datetime.now(LOCAL).date()


def cycle_period(
    credits: list[SalaryCredit], year: int, month: int, today: date | None = None
) -> Period:
    """The cycle paid for by the salary of ``year-month``: from its credit to the day before the
    next month's credit. While that next salary is due but not credited yet, the cycle stays
    open up to ``today``."""
    start, _ = salary_day(credits, year, month)
    nxt = add_months(date(year, month, 1), 1)
    next_start, next_credit = salary_day(credits, nxt.year, nxt.month)
    end = next_start - timedelta(days=1)
    today = today or _today()
    if next_credit is None and next_start <= today <= next_start + _LATE:
        end = today
    # Named for the salary's month: two cycles can start in one month (1 and 31 December).
    label = f"{date(year, month, 1):%b %Y} salary cycle"
    return Period("cycle", f"S{year}-{month:02d}", start, end, label)


def cycle_containing(credits: list[SalaryCredit], day: date) -> Period:
    """The cycle ``day`` falls in. A month's cycle starts when its salary is credited; if the
    credit is late, the previous cycle simply runs on (up to a week past the expected day)."""
    expected = last_working_day(day.year, day.month)
    start, credit = salary_day(credits, day.year, day.month)
    if start <= day and (credit is not None or day > expected + _LATE):
        return cycle_period(credits, day.year, day.month, day)
    before = add_months(date(day.year, day.month, 1), -1)
    return cycle_period(credits, before.year, before.month, day)


def _cycle_month(period: Period) -> date:
    return date(int(period.key[1:5]), int(period.key[6:8]), 1)


def _shift_cycle(credits: list[SalaryCredit], period: Period, months: int) -> Period:
    first = add_months(_cycle_month(period), months)
    return cycle_period(credits, first.year, first.month)


def resolve_period(db: Session, key: str) -> Period:
    """``parse_period`` plus salary cycles ("S2026-09": the cycle of September's salary)."""
    if m := re.fullmatch(r"S(\d{4})-(\d{2})", key, re.IGNORECASE):
        year, month = int(m.group(1)), int(m.group(2))
        if not 1 <= month <= 12:
            raise ValueError("month must be 01-12")
        return cycle_period(salary_credits(db), year, month)
    return parse_period(key)


def current_cycle_key(db: Session, today: date | None = None) -> str:
    return cycle_containing(salary_credits(db), today or _today()).key


def spend_total(db: Session, start: date, end: date) -> int:
    lo, hi = local_bounds(start, end)
    return sum(amount for txn in load_txns(db, lo, hi) for _, amount in _expense_lines(txn))


def salary_cycle(db: Session, today: date) -> dict[str, Any]:
    """The current salary cycle and the one before, for the Overview.

    As soon as a salary is credited, the cycle it closes is final: ``just_closed`` holds that
    cycle's spending for the first days after the credit.
    """
    credits = salary_credits(db)
    current = cycle_containing(credits, today)
    previous = _shift_cycle(credits, current, -1)
    month = _cycle_month(current)
    _, credit = salary_day(credits, month.year, month.month)
    nxt = add_months(month, 1)
    next_day, next_credit = salary_day(credits, nxt.year, nxt.month)
    so_far = spend_total(db, current.start, min(current.end, today))
    prev_total = spend_total(db, previous.start, previous.end)
    days_in = (today - current.start).days + 1
    return {
        "current": _period_json(current),
        "previous": _period_json(previous),
        "salary": {"date": credit.day.isoformat(), "amount": credit.amount, "key": credit.key}
        if credit
        else None,
        "salary_credited": credit is not None,
        "next_salary_expected": next_day.isoformat() if next_credit is None else None,
        "spent_so_far": so_far,
        "days_in": days_in,
        "days_total": (current.end - current.start).days + 1,
        "previous_spent": prev_total,
        # The first three days after a credit: the cycle that just ended is the headline.
        "just_closed": credit is not None and days_in <= 3,
        "has_salary_data": bool(credits),
    }


def month_period(first: date) -> Period:
    end = add_months(first, 1)
    return Period(
        "month",
        first.strftime("%Y-%m"),
        first,
        date.fromordinal(end.toordinal() - 1),
        first.strftime("%B %Y"),
    )


def parse_period(key: str) -> Period:
    """ "2026-10" (month), "2026" (the year, which is also the financial year: Jan-Dec;
    "FY2026" is accepted for it) or "TY2026" (the Apr-Mar tax year that starts in 2026)."""
    if m := re.fullmatch(r"(\d{4})-(\d{2})", key):
        year, month = int(m.group(1)), int(m.group(2))
        if not 1 <= month <= 12:
            raise ValueError("month must be 01-12")
        return month_period(date(year, month, 1))
    if m := re.fullmatch(r"(\d{4})", key):
        year = int(m.group(1))
        return Period("year", key, date(year, 1, 1), date(year, 12, 31), str(year))
    if m := re.fullmatch(r"TY(\d{4})", key, re.IGNORECASE):
        # The tax year income-tax returns use: 1 April to 31 March ("TY2026" = Apr 2026 - Mar 2027).
        year = int(m.group(1))
        return Period(
            "year",
            f"TY{year}",
            date(year, 4, 1),
            date(year + 1, 3, 31),
            f"Tax year {year}-{str(year + 1)[2:]} (Apr–Mar)",
        )
    if m := re.fullmatch(r"FY(\d{4})", key, re.IGNORECASE):
        # Your financial year is the calendar year: old "FY" links open that year.
        return parse_period(m.group(1))
    raise ValueError("period must look like 2026-10, 2026, FY2026 or TY2026")


def _month_key(dt: datetime) -> str:
    return dt.astimezone(LOCAL).strftime("%Y-%m")


def _expense_lines(txn: Txn) -> list[tuple[str, int]]:
    if txn.status != "posted":
        return []
    return [
        (line.account.partition(":")[2], line.amount)
        for line in lines_for(txn)
        if line.account.startswith("expense:")
    ]


def spending(db: Session, period: Period) -> dict[str, Any]:
    is_cycle = period.kind == "cycle"
    credits = salary_credits(db) if is_cycle else []
    prev = _shift_cycle(credits, period, -1) if is_cycle else period.previous()
    nxt = _shift_cycle(credits, period, 1) if is_cycle else period.next()
    lo, hi = local_bounds(period.start, period.end)
    # A period still running is compared with the same number of days of the previous one: half
    # a cycle against a whole one would always look like a drop.
    today = datetime.now(LOCAL).date()
    compare_end = prev.end
    if period.start <= today < period.end:
        compare_end = min(prev.end, prev.start + timedelta(days=(today - period.start).days))
    plo, phi = local_bounds(prev.start, compare_end)

    # ---- the period: group → category → merchant → transactions
    tree: dict[str, dict[str, dict[str, list[dict[str, Any]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    period_txns = load_txns(db, lo, hi)
    # A refund tied to its payment shows under that payment's shop ("Myntra" paying back an
    # Ekart order nets the order to zero, rather than a shop with only a refund).
    links = {t.linked_key for t in period_txns if t.txn_type == "refund" and t.linked_key}
    paid_to = dict(db.execute(select(Txn.key, Txn.counterparty).where(Txn.key.in_(links))).all())
    for txn in period_txns:
        shop = txn.counterparty
        if txn.txn_type == "refund" and txn.linked_key in paid_to:
            shop = paid_to[txn.linked_key] or shop
        for category, amount in _expense_lines(txn):
            tree[cat.spend_group(category)][category][cat.merchant_name(shop)].append(
                {
                    "key": txn.key,
                    "date": txn.occurred_at.astimezone(LOCAL).date().isoformat(),
                    "amount": amount,
                    "counterparty": txn.counterparty,
                    "refund": amount < 0,
                }
            )

    prev_groups: dict[str, int] = defaultdict(int)
    prev_categories: dict[str, int] = defaultdict(int)
    for txn in load_txns(db, plo, phi):
        for category, amount in _expense_lines(txn):
            prev_groups[cat.spend_group(category)] += amount
            prev_categories[category] += amount

    groups: list[dict[str, Any]] = []
    for group, categories in tree.items():
        cat_rows: list[dict[str, Any]] = []
        for category, merchants in categories.items():
            merchant_rows: list[dict[str, Any]] = [
                {
                    "merchant": merchant,
                    "amount": sum(t["amount"] for t in items),
                    "count": sum(1 for t in items if not t["refund"]),
                    "transactions": sorted(items, key=lambda t: t["date"], reverse=True),
                }
                for merchant, items in merchants.items()
            ]
            merchant_rows.sort(key=lambda r: -r["amount"])
            cat_rows.append(
                {
                    "category": category,
                    "amount": sum(r["amount"] for r in merchant_rows),
                    "previous": prev_categories.get(category, 0),
                    "count": sum(r["count"] for r in merchant_rows),
                    "merchants": merchant_rows,
                }
            )
        cat_rows.sort(key=lambda r: -r["amount"])
        groups.append(
            {
                "group": group,
                "amount": sum(r["amount"] for r in cat_rows),
                "previous": prev_groups.get(group, 0),
                "count": sum(r["count"] for r in cat_rows),
                "categories": cat_rows,
            }
        )
    for group, amount in prev_groups.items():  # groups with spending only last period
        if group not in tree and amount:
            groups.append(
                {"group": group, "amount": 0, "previous": amount, "count": 0, "categories": []}
            )
    groups.sort(key=lambda g: (-g["amount"], -g["previous"]))

    # ---- trend: 12 months (or salary cycles) ending with the period, or the year's 12 months
    by_month: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    if is_cycle:
        # Keyed by the salary's month: "2026-09" is the cycle of September's salary.
        cycles = [_shift_cycle(credits, period, i - 11) for i in range(12)]
        cycles[-1] = period
        months = [_cycle_month(c).strftime("%Y-%m") for c in cycles]
        starts = [c.start for c in cycles]
        tlo, thi = local_bounds(cycles[0].start, cycles[-1].end)
        for txn in load_txns(db, tlo, thi):
            day = txn.occurred_at.astimezone(LOCAL).date()
            index = bisect_right(starts, day) - 1
            for category, amount in _expense_lines(txn):
                by_month[cat.spend_group(category)][months[index]] += amount
    else:
        first = add_months(month_start(period.end), -11) if period.kind == "month" else period.start
        months = [add_months(first, i).strftime("%Y-%m") for i in range(12)]
        tlo = datetime.combine(first, time.min, tzinfo=LOCAL)
        thi = datetime.combine(add_months(first, 12), time.min, tzinfo=LOCAL)
        for txn in load_txns(db, tlo, thi):
            for category, amount in _expense_lines(txn):
                by_month[cat.spend_group(category)][_month_key(txn.occurred_at)] += amount
    group_order = [g for g, _ in cat.SPEND_GROUPS] + sorted(
        g for g in by_month if g not in dict(cat.SPEND_GROUPS)
    )
    trend_groups = [
        {"group": g, "values": [by_month[g].get(m, 0) for m in months]}
        for g in group_order
        if any(by_month[g].values())
    ]

    t = totals(period_txns)
    first_txn, last_txn = db.execute(
        select(func.min(Txn.occurred_at), func.max(Txn.occurred_at))
    ).one()
    days = (min(period.end, datetime.now(LOCAL).date()) - period.start).days + 1
    return {
        "period": _period_json(period),
        "previous_period": _period_json(prev),
        "next_period": _period_json(nxt),
        "total": sum(g["amount"] for g in groups),
        "previous_total": sum(prev_groups.values()),
        "previous_compared_to": compare_end.isoformat(),
        "count": sum(g["count"] for g in groups),
        "days_elapsed": max(days, 0),
        "groups": groups,
        "group_order": [g for g, _ in cat.SPEND_GROUPS],
        "group_categories": {g: cats for g, cats in cat.SPEND_GROUPS},
        "trend": {
            "months": months,
            "groups": trend_groups,
            "totals": [sum(g["values"][i] for g in trend_groups) for i in range(12)],
        },
        # Money that left the account but isn't spending, for the bigger picture.
        "not_spending": {
            "income": t.income,
            "investments": t.investments,
            "family_out": t.family_out,
            "loans_out": t.loans_out,
            "own_transfers": t.own_transfers,
            "cash_withdrawn": t.cash_withdrawn,
            "loan_repayments": t.loan_repayments,
            "unresolved_amount": t.unresolved_amount,
            "unresolved_count": t.unresolved_count,
        },
        "data_range": {
            "first": first_txn.astimezone(LOCAL).date().isoformat() if first_txn else None,
            "last": last_txn.astimezone(LOCAL).date().isoformat() if last_txn else None,
        },
    }


def _period_json(p: Period) -> dict[str, str]:
    return {
        "kind": p.kind,
        "key": p.key,
        "label": p.label,
        "start": p.start.isoformat(),
        "end": p.end.isoformat(),
    }
