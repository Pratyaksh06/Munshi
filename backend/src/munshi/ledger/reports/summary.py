"""The dashboard's period views: summary, month-by-month, insights and the money-flow diagram."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from munshi.domain import display
from munshi.domain.timeutil import LOCAL
from munshi.ledger.reports.people import coverage
from munshi.ledger.reports.totals import (
    Totals,
    add_months,
    load_txns,
    local_bounds,
    month_start,
    previous_range,
    totals,
    totals_json,
)


def summary(db: Session, start: date, end: date) -> dict[str, Any]:
    lo, hi = local_bounds(start, end)
    period = load_txns(db, lo, hi)
    t = totals(period)

    prev_start, prev_end = previous_range(start, end)
    prev_lo, prev_hi = local_bounds(prev_start, prev_end)
    prev = totals(load_txns(db, prev_lo, prev_hi))

    top_merchants: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    daily: dict[str, int] = defaultdict(int)
    weekday_hour = [[0] * 24 for _ in range(7)]
    for txn in period:
        if txn.status == "posted" and txn.txn_type == "expense" and txn.direction == "debit":
            name = (txn.counterparty or "Unknown").strip().title()
            top_merchants[name][0] += txn.amount_minor
            top_merchants[name][1] += 1
            local = txn.occurred_at.astimezone(LOCAL)
            daily[local.date().isoformat()] += txn.amount_minor
            if txn.time_known:
                weekday_hour[local.weekday()][local.hour] += txn.amount_minor

    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "totals": totals_json(t),
        "previous": totals_json(prev),
        "previous_start": prev_start.isoformat(),
        "previous_end": prev_end.isoformat(),
        "top_merchants": [
            {"name": k, "amount": v[0], "count": v[1]}
            for k, v in sorted(top_merchants.items(), key=lambda kv: -kv[1][0])[:10]
        ],
        "daily_spend": [{"date": k, "amount": v} for k, v in sorted(daily.items())],
        "weekday_hour": weekday_hour,
        "insights": insights(db, start, end, t, prev),
        "coverage": coverage(db),
    }


def monthly(db: Session, months: int, today: date) -> dict[str, Any]:
    """Income / expenses / investments per month, plus a category × month spending matrix."""
    first = add_months(month_start(today), -(months - 1))
    rows: list[dict[str, Any]] = []
    labels: list[str] = []
    matrix: dict[str, dict[str, int]] = defaultdict(dict)
    for i in range(months):
        m_start = add_months(first, i)
        m_end = add_months(m_start, 1) - timedelta(days=1)
        lo, hi = local_bounds(m_start, m_end)
        t = totals(load_txns(db, lo, hi))
        label = m_start.strftime("%Y-%m")
        labels.append(label)
        rows.append(
            {
                "month": label,
                "income": t.income,
                "expenses": t.expenses,
                "investments": t.investments,
                "family_out": t.family_out,
                "family_in": t.family_in,
                "cash_withdrawn": t.cash_withdrawn,
            }
        )
        for category, amount in t.by_category.items():
            matrix[category][label] = amount
    order = sorted(matrix, key=lambda c: -sum(matrix[c].values()))
    return {
        "months": rows,
        "matrix": {
            "months": labels,
            "rows": [
                {"category": c, "values": [matrix[c].get(label, 0) for label in labels]}
                for c in order
            ],
        },
    }


def insights(db: Session, start: date, end: date, t: Totals, prev: Totals) -> list[dict[str, Any]]:
    """Factual observations about the period. Descriptive only: no financial advice."""
    out: list[dict[str, Any]] = []

    def add(kind: str, title: str, detail: str, tone: str = "neutral") -> None:
        out.append({"kind": kind, "title": title, "detail": detail, "tone": tone})

    if t.unresolved_count:
        add(
            "review",
            f"{t.unresolved_count} "
            f"{'transaction needs' if t.unresolved_count == 1 else 'transactions need'} your input",
            "Large transfers and unclear payments are kept out of income and spending until you "
            "classify them in the Review inbox.",
            "attention",
        )

    if prev.expenses and t.expenses:
        change = (t.expenses - prev.expenses) / prev.expenses
        if abs(change) >= 0.15:
            direction = "higher" if change > 0 else "lower"
            add(
                "trend",
                f"Spending is {abs(change):.0%} {direction} than the previous period",
                f"{_inr(t.expenses)} vs {_inr(prev.expenses)}.",
                "attention" if change > 0 else "positive",
            )

    for category, amount in list(t.by_category.items())[:6]:
        before = prev.by_category.get(category, 0)
        if before and amount - before >= display.scaled(1_000_00) and amount / before >= 1.3:
            add(
                "category",
                f"{category} up {amount / before - 1:.0%}",
                f"{_inr(amount)} this period vs {_inr(before)} before.",
                "attention",
            )

    unknown = t.by_category.get("Uncategorized", 0)
    if t.expenses and unknown / t.expenses >= 0.2:
        add(
            "uncategorized",
            f"{unknown / t.expenses:.0%} of spending ({_inr(unknown)}) has no category yet",
            "Open Spending, pick the largest uncategorized payees and set a rule: later payments "
            "to them file themselves, and every other figure here gets more reliable.",
            "attention",
        )
    known = [(c, a) for c, a in t.by_category.items() if c != "Uncategorized"]
    if known and t.expenses:
        top, amount = known[0]
        add(
            "top",
            f"Biggest known spending category: {top}",
            f"{_inr(amount)}, {amount / t.expenses:.0%} of all spending.",
        )

    subs = t.by_category.get("Subscriptions & software", 0)
    if subs:
        add(
            "subscriptions",
            f"{_inr(subs)} on subscriptions & software",
            "Recurring card payments and software services in this period.",
        )

    lo, hi = local_bounds(start, end)
    small = [
        x
        for x in load_txns(db, lo, hi)
        if x.status == "posted"
        and x.txn_type == "expense"
        and x.direction == "debit"
        and x.amount_minor < display.scaled(200_00)
    ]
    if len(small) >= 10:
        total_small = sum(x.amount_minor for x in small)
        add(
            "small",
            f"{len(small)} small payments under {_inr(display.scaled(200_00))} add up to "
            f"{_inr(total_small)}",
            "Tea, snacks and quick UPI payments are easy to miss individually.",
        )

    spend = sorted(
        (
            x
            for x in load_txns(db, lo, hi)
            if x.status == "posted" and x.txn_type == "expense" and x.direction == "debit"
        ),
        key=lambda x: -x.amount_minor,
    )
    if len(spend) >= 8:
        amounts = sorted(x.amount_minor for x in spend)
        median = amounts[len(amounts) // 2]
        for big in spend[:2]:
            if big.amount_minor >= max(display.scaled(25_000_00), 10 * median):
                add(
                    "large",
                    f"Largest single payment: {_inr(big.amount_minor)} to "
                    f"{big.counterparty or 'an unnamed payee'}",
                    f"On {big.occurred_at.astimezone(LOCAL):%d %b}, about "
                    f"{big.amount_minor / max(median, 1):.0f}x a typical payment. If this isn't "
                    "right (a gift, a loan, a shared bill), reclassify it from Transactions.",
                    "attention",
                )

    if t.cash_withdrawn:
        add(
            "cash",
            f"{_inr(t.cash_withdrawn)} withdrawn as cash",
            "Cash spending isn't visible to the app, so it's shown separately, not as spending.",
        )

    if t.savings_rate is not None and t.savings_rate >= 0:
        family_net = t.family_out - t.family_in
        loans_net = t.loans_out - t.loans_in + t.loan_repayments
        left = t.income - t.expenses
        unaccounted = (
            left - t.investments - family_net - loans_net - t.cash_withdrawn - t.own_transfers
        )
        parts = [
            f"{_inr(t.investments)} invested",
            f"{_inr(family_net)} net to family" if family_net else "",
            f"{_inr(loans_net)} net to loans" if loans_net else "",
            f"{_inr(t.cash_withdrawn)} as cash" if t.cash_withdrawn else "",
            f"{_inr(t.own_transfers)} to your own accounts" if t.own_transfers else "",
        ]
        detail = (
            f"Income {_inr(t.income)} minus spending {_inr(t.expenses)} left {_inr(left)}. "
            f"It went: {', '.join(p for p in parts if p)}"
            + (
                f"; {_inr(unaccounted)} stayed in the bank or isn't traced."
                if unaccounted > 0
                else "."
            )
        )
        invested_share = t.investments / t.income if t.income else 0
        add(
            "savings_rate",
            f"{invested_share:.0%} of your income went into investments",
            detail + " Money sent to family is not counted as saved: see Net worth for what "
            "is verifiably still there.",
            "positive" if invested_share >= 0.1 else "neutral",
        )
    elif t.expenses > t.income:
        add(
            "savings_rate",
            "Spending is ahead of income in this period",
            f"{_inr(t.expenses)} spent vs {_inr(t.income)} received. If salary for this period "
            "hasn't arrived yet, this evens out once it does.",
            "attention",
        )

    if t.investments:
        add(
            "investments",
            f"{_inr(t.investments)} went into investments",
            "SIP auto-debits and similar; counted as saving, not spending.",
            "positive",
        )
    return out


def _inr(minor: int) -> str:
    """An amount in the current request's currency, in whole units ("₹1,234", "$1,234")."""
    return display.text(minor)


def flow(db: Session, start: date, end: date) -> dict[str, Any]:
    """Sankey data for a period: money sources → your accounts → where it went."""
    t = summary(db, start, end)["totals"]
    links: list[dict[str, Any]] = []
    for row in t["income_by_category"]:
        if row["amount"] > 0:
            links.append(
                {"source": row["category"], "target": "Your accounts", "value": row["amount"]}
            )
    if t["family_in"]:
        links.append({"source": "From family", "target": "Your accounts", "value": t["family_in"]})
    if t["loans_in"]:
        links.append(
            {"source": "Loans received", "target": "Your accounts", "value": t["loans_in"]}
        )
    for row in t["by_category"]:
        if row["amount"] > 0:
            links.append(
                {"source": "Your accounts", "target": row["category"], "value": row["amount"]}
            )
    for label, key in (
        ("Investments", "investments"),
        ("Cash", "cash_withdrawn"),
        ("To family", "family_out"),
        ("Loan repayments", "loan_repayments"),
        ("Lent to people", "loans_out"),
        ("Own accounts", "own_transfers"),
    ):
        if t[key] > 0:
            links.append({"source": "Your accounts", "target": label, "value": t[key]})
    return {"links": links}
