# ruff: noqa: E501  (tip sentences stay whole on one line, as the user reads them)
"""Tips & tricks, computed only from the user's own transactions.

Every tip states something true about the user's money, with the figures, and at most a neutral
next step inside the app ("open Spending → Subscriptions"). Nothing generic, and no investment
advice: a tip may report that SIP debits are missing, never what to invest in.

A tip appears only when the data supports it (enough history, a large enough amount), ordered by
how much it matters now. ``kind`` drives the colour: ``watch`` (worth a look), ``good`` (going
well), ``fix`` (data the user can correct).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from munshi.domain import display
from munshi.domain.timeutil import LOCAL
from munshi.ledger import categories as cat
from munshi.ledger import reports
from munshi.ledger import spending as spend
from munshi.ledger.journal import lines_for
from munshi.platform.models import Holding, Txn


def _rs(minor: int | float) -> str:
    return reports._inr(round(minor))


def _expenses(txns: list[Txn]) -> list[tuple[Txn, str, int]]:
    """(txn, category, amount) for every expense journal line (refunds come in negative)."""
    out = []
    for t in txns:
        if t.status != "posted":
            continue
        for line in lines_for(t):
            if line.account.startswith("expense:"):
                out.append((t, line.account.partition(":")[2], line.amount))
    return out


def _between(db: Session, start: date, end: date) -> list[Txn]:
    lo, hi = reports.local_bounds(start, end)
    return reports.load_txns(db, lo, hi)


def tips(db: Session, today: date | None = None) -> list[dict[str, Any]]:
    today = today or datetime.now(LOCAL).date()
    out: list[tuple[int, dict[str, Any]]] = []  # (priority, tip); lower comes first

    def add(
        priority: int,
        tip_id: str,
        kind: str,
        title: str,
        body: str,
        link: str | None = None,
        params: dict[str, str] | None = None,
    ) -> None:
        out.append(
            (
                priority,
                {
                    "id": tip_id,
                    "kind": kind,
                    "title": title,
                    "body": body,
                    "link": link,
                    "params": params or {},
                },
            )
        )

    credits = spend.salary_credits(db)
    cycle = spend.cycle_containing(credits, today)
    prev = spend._shift_cycle(credits, cycle, -1)
    day_n = (today - cycle.start).days + 1
    cur_txns = _between(db, cycle.start, min(today, cycle.end))
    cur = _expenses(cur_txns)
    cur_total = sum(a for _, _, a in cur)

    # 1. Pace against the same days of the last cycle (anchoring on your own history).
    if credits and day_n >= 3:
        same_days = sum(
            a
            for _, _, a in _expenses(
                _between(db, prev.start, min(prev.end, prev.start + timedelta(days=day_n - 1)))
            )
        )
        if same_days > 0:
            diff = cur_total - same_days
            if abs(diff) >= max(display.scaled(50_000), same_days * 0.1):  # about ₹500 or 10%
                if diff > 0:
                    add(
                        10,
                        "pace",
                        "watch",
                        f"{_rs(diff)} ahead of last cycle's pace",
                        f"Day {day_n} of this salary cycle: {_rs(cur_total)} spent, against {_rs(same_days)} by day {day_n} last cycle.",
                        "spending",
                        {"period": "cycle"},
                    )
                else:
                    add(
                        30,
                        "pace",
                        "good",
                        f"{_rs(-diff)} under last cycle's pace",
                        f"Day {day_n} of this salary cycle: {_rs(cur_total)} spent, against {_rs(same_days)} by day {day_n} last cycle.",
                        "spending",
                        {"period": "cycle"},
                    )

    # 2. The first days after salary: how much of last cycle went in its first five days.
    prev_txns = _between(db, prev.start, prev.end)
    prev_exp = _expenses(prev_txns)
    prev_total = sum(a for _, _, a in prev_exp)
    if credits and prev_total > display.scaled(100_000):
        early = sum(
            a
            for t, _, a in prev_exp
            if (t.occurred_at.astimezone(LOCAL).date() - prev.start).days < 5
        )
        share = early / prev_total
        if share >= 0.35:
            add(
                20,
                "payday",
                "watch",
                f"{round(share * 100)}% of last cycle went in its first 5 days",
                f"{_rs(early)} of {_rs(prev_total)} was spent within five days of salary landing on {prev.start:%d %b}.",
                "spending",
                {"period": prev.key},
            )

    # 3. Subscriptions: recurring merchants in the last 90 days.
    since = today - timedelta(days=90)
    recent = _expenses(_between(db, since, today))
    subs: dict[str, list[int]] = defaultdict(list)
    months: dict[str, set[str]] = defaultdict(set)
    for t, category, amount in recent:
        if category == "Subscriptions & software" and amount > 0:
            name = cat.merchant_name(t.counterparty)
            subs[name].append(amount)
            months[name].add(t.occurred_at.astimezone(LOCAL).strftime("%Y-%m"))
    if subs:
        monthly = sum(subs[n][-1] for n in subs)
        names = sorted(subs, key=lambda n: -sum(subs[n]))
        repeat = [n for n in names if len(months[n]) >= 2]
        add(
            25,
            "subscriptions",
            "watch",
            f"About {_rs(monthly)} a month on {len(subs)} subscription{'s' if len(subs) != 1 else ''}",
            f"In the last 90 days: {', '.join(names[:4])}{'…' if len(names) > 4 else ''}."
            + (f" {', '.join(repeat[:3])} charged in more than one month." if repeat else ""),
            "spending",
            {"period": "cycle"},
        )

    # 4. Where this cycle's money is going: the biggest category, and eating out.
    by_cat: dict[str, int] = defaultdict(int)
    for _, category, amount in cur:
        by_cat[category] += amount
    if cur_total > display.scaled(200_000) and by_cat:
        top_cat, top_amt = max(by_cat.items(), key=lambda kv: kv[1])
        prev_by: dict[str, int] = defaultdict(int)
        for _, category, amount in prev_exp:
            prev_by[category] += amount
        before = prev_by.get(top_cat, 0)
        add(
            40,
            "top-category",
            "watch" if before and top_amt > before else "good",
            f"{top_cat}: {round(top_amt / cur_total * 100)}% of this cycle's spending",
            f"{_rs(top_amt)} so far"
            + (f", against {_rs(before)} in all of last cycle." if before else "."),
            "spending",
            {"period": "cycle"},
        )
    food = by_cat.get("Food & dining", 0)
    if food > display.scaled(100_000) and cur_total and food / cur_total >= 0.15:
        orders = sum(1 for _, c, a in cur if c == "Food & dining" and a > 0)
        add(
            35,
            "eating-out",
            "watch",
            f"Eating out is {round(food / cur_total * 100)}% of spending",
            f"{_rs(food)} across {orders} order{'s' if orders != 1 else ''} this cycle, about {_rs(food / max(orders, 1))} each.",
            "transactions",
            {"category": "Food & dining"},
        )

    # 5. The single largest purchase this cycle.
    biggest = max((x for x in cur if x[2] > 0), key=lambda x: x[2], default=None)
    if biggest and cur_total and biggest[2] >= max(display.scaled(200_000), cur_total * 0.2):
        t, category, amount = biggest
        add(
            45,
            "biggest",
            "watch",
            f"One payment was {round(amount / cur_total * 100)}% of this cycle",
            f"{_rs(amount)} to {cat.merchant_name(t.counterparty)} ({category}) on {t.occurred_at.astimezone(LOCAL):%d %b}.",
            "transactions",
            {"q": cat.merchant_name(t.counterparty)},
        )

    # 6. Late-night card spending (only payments with exact times).
    timed = [(t, a) for t, _, a in recent if t.time_known and a > 0]
    late = sum(
        a
        for t, a in timed
        if t.occurred_at.astimezone(LOCAL).hour >= 23 or t.occurred_at.astimezone(LOCAL).hour < 5
    )
    timed_total = sum(a for _, a in timed)
    if timed_total and late >= display.scaled(100_000) and late / timed_total >= 0.15:
        add(
            50,
            "late-night",
            "watch",
            f"{round(late / timed_total * 100)}% of timed spending happens 11 pm–5 am",
            f"{_rs(late)} in the last 90 days, by payments with an exact time.",
            "overview",
        )

    # 7. Weekends vs weekdays (per day, last 90 days).
    if recent:
        wk = sum(a for t, _, a in recent if t.occurred_at.astimezone(LOCAL).weekday() >= 5)
        days = (today - since).days + 1
        weekend_days = (
            sum(1 for i in range(days) if (since + timedelta(days=i)).weekday() >= 5) or 1
        )
        per_we, per_wd = (
            wk / weekend_days,
            (sum(a for _, _, a in recent) - wk) / max(1, days - weekend_days),
        )
        if per_wd > 0 and per_we >= per_wd * 1.6 and per_we - per_wd >= display.scaled(30_000):
            add(
                55,
                "weekends",
                "watch",
                f"Weekends cost {per_we / per_wd:.1f}× a weekday",
                f"About {_rs(per_we)} a day on Saturdays and Sundays against {_rs(per_wd)} on weekdays, last 90 days.",
                "overview",
            )

    # 8. Data the user can fix: uncategorised spending and the review queue.
    unc = by_cat.get("Uncategorized", 0)
    if cur_total and unc >= max(display.scaled(100_000), cur_total * 0.1):
        add(
            15,
            "uncategorized",
            "fix",
            f"{_rs(unc)} of this cycle's spending has no category",
            f"That's {round(unc / cur_total * 100)}% of the total; setting a category (and 'apply to every payment') makes the breakdown honest.",
            "transactions",
            {"category": "Uncategorized"},
        )
    review_n, review_amt = db.execute(
        select(func.count(Txn.id), func.coalesce(func.sum(Txn.amount_minor), 0)).where(
            Txn.needs_review.is_(True)
        )
    ).one()
    if review_n:
        add(
            12,
            "review",
            "fix",
            f"{review_n} payment{'s' if review_n != 1 else ''} ({_rs(review_amt)}) wait for your answer",
            "Until answered they count as neither income nor spending, so every total here is missing them.",
            "review",
        )

    # 9. SIP debits against what you said you invest each month.
    month_start = today.replace(day=1)
    for h in db.scalars(select(Holding).where(Holding.monthly_sip_minor.is_not(None))):
        seen = sum(
            t.amount_minor if t.direction == "debit" else -t.amount_minor
            for t in _between(db, month_start, today)
            if t.txn_type == "investment" and t.category == h.category and t.status == "posted"
        )
        expected = h.monthly_sip_minor or 0
        if expected and seen < expected:
            add(
                18,
                f"sip-{h.id}",
                "watch",
                f"{_rs(expected - seen)} of your {_rs(expected)} SIP not seen this month",
                f"{_rs(seen)} of {h.name} SIP debits have arrived since {month_start:%d %b}. The rest may debit later in the "
                "month, or from an account that sends no alerts here.",
                "assets",
            )
        elif expected:
            add(
                60,
                f"sip-{h.id}",
                "good",
                f"This month's {_rs(expected)} SIP is in",
                f"{_rs(seen)} of {h.name} SIP debits seen since {month_start:%d %b}.",
                "assets",
            )

    # 10. What you kept last cycle (income not spent or moved out).
    if credits and prev_txns:
        t_prev = reports.totals(prev_txns)
        if t_prev.income > 0:
            gone = (
                t_prev.expenses
                + t_prev.family_out
                + max(0, t_prev.investments)
                + t_prev.loans_out
                + t_prev.loan_repayments
                + t_prev.cash_withdrawn
            )
            kept = t_prev.income - gone
            pct = round(kept / t_prev.income * 100)
            add(
                65 if kept >= 0 else 22,
                "kept",
                "good" if kept >= 0 else "watch",
                f"Last cycle you kept {pct}% of income"
                if kept >= 0
                else f"Last cycle went {_rs(-kept)} past income",
                f"Income {_rs(t_prev.income)}; spending, family, investments, loans and cash came to {_rs(gone)} "
                f"({prev.start:%d %b} – {prev.end:%d %b}).",
                "spending",
                {"period": prev.key},
            )

    # 11. Cash you can't see into.
    cash = sum(
        t.amount_minor for t in cur_txns if t.txn_type == "cash_withdrawal" and t.status == "posted"
    )
    if cash >= display.scaled(200_000):
        add(
            58,
            "cash",
            "watch",
            f"{_rs(cash)} withdrawn as cash this cycle",
            "What cash is spent on never reaches the app; it shows only as 'Cash'.",
            "transactions",
            {"txn_type": "cash_withdrawal"},
        )

    # 12. Loans: who owes whom right now.
    loans = reports.loans(db)
    if loans["total_you_owe"] or loans["total_owed_to_you"]:
        owe = [p for p in loans["people"] if p["status"] == "you_owe"]
        owed = [p for p in loans["people"] if p["status"] == "owes_you"]
        parts = []
        if owe:
            parts.append(
                "you owe " + ", ".join(f"{p['name']} {_rs(p['you_owe'])}" for p in owe[:3])
            )
        if owed:
            parts.append(
                ", ".join(f"{p['name']} owes you {_rs(p['owed_to_you'])}" for p in owed[:3])
            )
        add(
            42,
            "loans",
            "watch",
            "Open loans: "
            + (
                f"you owe {_rs(loans['total_you_owe'])}"
                if loans["total_you_owe"]
                else f"{_rs(loans['total_owed_to_you'])} owed to you"
            ),
            "; ".join(parts).capitalize() + ".",
            "family",
        )

    return [tip for _, tip in sorted(out, key=lambda pt: pt[0])]
