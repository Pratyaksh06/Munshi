"""Net worth from the evidence the app has, grouped into buckets a person thinks in.

Loans are netted per person (what you lent minus what came back, minus what you borrowed from
them). Positions that can't be right for the visible period, e.g. "repaid" more than the app
saw lent, almost always mean the money moved before the data starts. They are listed under
``checks`` and kept out of the totals instead of showing as a negative asset.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from munshi.domain.text import normalize_name
from munshi.domain.timeutil import LOCAL
from munshi.ledger import planning
from munshi.ledger import trail as trail_mod
from munshi.ledger.journal import lines_for
from munshi.ledger.loans import loan_entries
from munshi.ledger.reports import _inr, bank_balance, load_txns
from munshi.platform.models import Account, Holding, Person, Statement, Txn

BUCKETS = [
    # id, label, side, what it means
    (
        "bank",
        "Bank accounts",
        "asset",
        "Balances the bank reported, rolled forward by later alerts",
    ),
    (
        "investments",
        "Investments",
        "asset",
        "Holdings at the value you last entered (plus SIPs since); other investments at cost",
    ),
    (
        "family",
        "Still with family",
        "asset",
        "Your money that their statements show still sitting in their account or deposits",
    ),
    ("lent", "People owe you", "asset", "Loans you gave, minus what came back"),
    ("borrowed", "You owe", "liability", "Money you borrowed, minus what you repaid"),
    ("loans", "Bank loans", "liability", "Loans from banks, from the balance you entered"),
]


def holding_entry(h: Holding, txns: list[Txn]) -> dict[str, Any]:
    """A portfolio at the value last copied from the provider, plus SIPs paid since, at cost.

    ``sip`` compares this month's debits in the holding's category with the expected monthly
    SIP, so a missing debit (paid from another account, failed mandate) shows up."""
    today = datetime.now(LOCAL).date()
    since = 0
    this_month = 0
    for t in txns:
        if t.txn_type != "investment" or t.status != "posted" or t.category != h.category:
            continue
        day = t.occurred_at.astimezone(LOCAL).date()
        signed = t.amount_minor if t.direction == "debit" else -t.amount_minor
        if day > h.as_of:
            since += signed
        if (day.year, day.month) == (today.year, today.month):
            this_month += signed
    gain = h.value_minor - h.invested_minor
    basis = (
        f"Value {_rupees(h.value_minor)} on {h.as_of:%d %b %Y}"
        + (f" from {h.provider}" if h.provider else "")
        + f"; invested {_rupees(h.invested_minor)}"
        + (f"; plus {_rupees(since)} of SIPs since, at cost" if since else "")
    )
    return {
        "label": h.name,
        "amount": h.value_minor + since,
        "basis": basis,
        "holding": {
            "id": h.id,
            "provider": h.provider,
            "category": h.category,
            "invested": h.invested_minor,
            "value": h.value_minor,
            "as_of": h.as_of.isoformat(),
            "gain": gain,
            "gain_pct": round(gain / h.invested_minor * 100, 2) if h.invested_minor else None,
            "added_since": since,
            "monthly_sip": h.monthly_sip_minor,
            "sip_this_month": this_month,
        },
    }


def _rupees(minor: int) -> str:
    return _inr(minor)


def _person_key(name: str) -> int | None:
    return int(name) if name.isdigit() else None


def networth(db: Session) -> dict[str, Any]:
    txns = load_txns(db)
    balances: dict[str, int] = defaultdict(int)
    for txn in txns:
        for line in lines_for(txn):
            balances[line.account] += line.amount
    people = {p.id: p for p in db.scalars(select(Person))}
    first = db.scalar(select(func.min(Txn.occurred_at)))
    data_from = first.astimezone(LOCAL).date().isoformat() if first else None
    since = f"before {first.astimezone(LOCAL):%d %b %Y}" if first else "before the data starts"

    entries: dict[str, list[dict[str, Any]]] = defaultdict(list)
    checks: list[dict[str, Any]] = []
    unverified: list[dict[str, Any]] = []

    for acct in db.scalars(select(Account).order_by(Account.id)):
        owner = people.get(acct.person_id)
        if owner is None or owner.relationship != "self":
            continue
        bal, basis = bank_balance(db, acct, txns)
        entries["bank"].append(
            {
                "label": acct.label,
                "amount": bal,
                "basis": basis if bal is not None else "No balance yet. Upload a statement.",
                "tracked": acct.tracked,
            }
        )
    # Money sent to accounts in your name whose balance the app can't see. It may be savings
    # or a loan repayment, so it is kept OUT of the totals until a statement says which.
    if balances.get("asset:transit:own", 0) > 0:
        unverified.append(
            {
                "label": "Sent to your other accounts",
                "amount": balances["asset:transit:own"],
                "note": "Accounts in your name whose balance the app can't see (for example the "
                "loan account at another bank). Upload that account's statement, or mark the "
                "account as a loan, so this is counted as the asset or the repayment it is.",
            }
        )

    holdings = list(db.scalars(select(Holding).order_by(Holding.id)))
    covered = {h.category for h in holdings}
    for h in holdings:
        entries["investments"].append(holding_entry(h, txns))

    invested: dict[str, int] = defaultdict(int)
    for txn in txns:
        if txn.txn_type == "investment" and txn.status == "posted":
            if (txn.category or "Other investments") in covered:
                continue  # inside a holding's value, or added to it after its date
            sign = 1 if txn.direction == "debit" else -1
            invested[txn.category or "Other investments"] += sign * txn.amount_minor
    for category, amount in sorted(invested.items(), key=lambda kv: -kv[1]):
        if amount > 0:
            entries["investments"].append(
                {"label": category, "amount": amount, "basis": "Paid in, minus redemptions"}
            )
        elif amount < 0:
            checks.append(
                {
                    "label": category,
                    "amount": -amount,
                    "note": f"More came back than the app saw invested: invested {since}.",
                }
            )

    lent: dict[int, int] = defaultdict(int)
    borrowed: dict[int, int] = defaultdict(int)
    claim: dict[int, int] = {}
    for account, amount in balances.items():
        pid = _person_key(account.rsplit(":", 1)[1])
        if pid is None or not amount:
            continue
        person = people.get(pid)
        name = person.name if person else "Someone"
        if account.startswith("asset:custodial:"):
            if amount > 0:
                claim[pid] = amount
            else:
                checks.append(
                    {
                        "person_id": pid,
                        "label": f"Savings with {name}",
                        "amount": -amount,
                        "note": f"You took back more than the app saw you give. "
                        f"Probably saved with them {since}.",
                    }
                )
        elif account.startswith("asset:loan_to:"):
            lent[pid] += amount
        elif account.startswith("liability:loan_from:"):
            borrowed[pid] += -amount  # liability lines are negative while you owe

    for pid in sorted(set(lent) | set(borrowed)):
        person = people.get(pid)
        name = person.name if person else "Someone"
        given, owed = lent.get(pid, 0), borrowed.get(pid, 0)
        if given < 0:
            checks.append(
                {
                    "person_id": pid,
                    "label": f"Loan to {name}",
                    "amount": -given,
                    "note": "More came back as repayment than the app saw lent: probably "
                    f"lent {since}, or it was money you borrowed.",
                }
            )
            given = 0
        if owed < 0:
            checks.append(
                {
                    "person_id": pid,
                    "label": f"Borrowed from {name}",
                    "amount": -owed,
                    "note": "You repaid more than the app saw you borrow: probably "
                    f"borrowed {since}.",
                }
            )
            owed = 0
        net = given - owed
        if net > 0:
            entries["lent"].append(_person_entry(pid, person, net, _loan_basis(given, owed)))
        elif net < 0:
            entries["borrowed"].append(_person_entry(pid, person, -net, _loan_basis(given, owed)))

    family_in_account = _family(db, people, claim, entries, unverified)

    today = datetime.now(LOCAL).date()
    for entry in loan_entries(db, txns, today):
        entries["loans"].append(entry)
    if balances.get("liability:loans") and not entries["loans"]:
        checks.append(
            {
                "label": "Loan repayments (EMIs)",
                "amount": balances["liability:loans"],
                "note": "Repaid so far. Add the loan below with the balance your lender shows, "
                "and it is counted as what you owe.",
            }
        )

    buckets: list[dict[str, Any]] = []
    totals = {"asset": 0, "liability": 0}
    for bid, label, side, meaning in BUCKETS:
        items = sorted(entries.get(bid, []), key=lambda e: -(e["amount"] or 0))
        totals[side] += sum(e["amount"] or 0 for e in items)
        buckets.append(
            {
                "id": bid,
                "label": label,
                "side": side,
                "meaning": meaning,
                "total": sum(e["amount"] or 0 for e in items),
                "entries": items,
            }
        )
    assets, liabilities = totals["asset"], totals["liability"]
    own_liquid = sum(
        e["amount"] or 0 for e in entries.get("bank", []) if e.get("tracked") and e["amount"]
    )
    return {
        "cushion": planning.cushion(db, today, own_liquid, family_in_account),
        "net_worth": assets - liabilities,
        "total_assets": assets,
        "total_liabilities": liabilities,
        "buckets": buckets,
        "checks": checks,
        "unverified": unverified,
        "unverified_total": sum(u["amount"] for u in unverified),
        "similar_people": similar_people(list(people.values())),
        "data_from": data_from,
        "today": datetime.now(LOCAL).date().isoformat(),
    }


def _family(
    db: Session,
    people: dict[int, Person],
    claim: dict[int, int],
    entries: dict[str, list[dict[str, Any]]],
    unverified: list[dict[str, Any]],
) -> int:
    """What you sent family counts as yours only as far as their statements show it is still
    there (in the account or in FD/RD). The rest was spent, paid on or sent back, so it is not
    an asset, and a person with no statement can't be confirmed at all."""
    report = trail_mod.report(db)
    last_day = {
        pid: day
        for pid, day in db.execute(
            select(Statement.person_id, func.max(Statement.period_end)).group_by(
                Statement.person_id
            )
        )
    }
    traced: set[int] = set()
    cash_total = 0
    for holder in report["holders"]:
        pid = holder["person_id"]
        kinds = {k["kind"]: k["amount"] for k in holder["your_money"]["by_kind"]}
        in_account = kinds.get(trail_mod.IN_ACCOUNT, 0)
        in_deposit = kinds.get(trail_mod.IN_DEPOSIT, 0)
        if not holder["received_from_you"]:
            continue
        traced.add(pid)
        cash_total += in_account
        net = claim.get(pid, 0)
        if in_account + in_deposit:
            day = last_day.get(pid)
            entries["family"].append(
                _person_entry(
                    pid,
                    people.get(pid),
                    in_account + in_deposit,
                    f"Their statement{f' to {day:%d %b %Y}' if day else ''} shows "
                    f"{_rupees(in_account)} in the account and {_rupees(in_deposit)} in FD/RD "
                    f"of the money you sent. You sent {_rupees(net)} net; the rest was spent, "
                    "paid on, or sent back.",
                )
            )
    for pid, amount in claim.items():
        if pid in traced:
            continue
        person = people.get(pid)
        unverified.append(
            {
                "person_id": pid,
                "label": f"Sent to {person.name if person else 'someone'}",
                "amount": amount,
                "note": "No statement of theirs to confirm it is still there, so it is not "
                "counted. Upload their statement and it is traced.",
            }
        )
    return cash_total


def _person_entry(pid: int, person: Person | None, amount: int, basis: str) -> dict[str, Any]:
    return {
        "person_id": pid,
        "label": person.name if person else "Someone",
        "relationship": person.relationship if person else None,
        "amount": amount,
        "basis": basis,
    }


def _loan_basis(given: int, owed: int) -> str:
    parts = []
    if given:
        parts.append(f"lent {_inr(given)} net")
    if owed:
        parts.append(f"borrowed {_inr(owed)} net")
    return ", ".join(parts).capitalize()


def _tokens(person: Person) -> set[str]:
    words: set[str] = set()
    for name in [person.name, *person.bank_names]:
        for word in re.split(r"[^A-Za-z]+", name.upper()):
            if len(word) >= 4:
                words.add(word)
    return words


def similar_people(people: list[Person]) -> list[dict[str, Any]]:
    """Pairs whose names share two words (allowing bank-shortened words, CHAND ~ CHANDAN):
    probably one person recorded twice."""
    candidates = [p for p in people if p.relationship != "self"]
    out = []
    for i, a in enumerate(candidates):
        ta = _tokens(a)
        for b in candidates[i + 1 :]:
            tb = _tokens(b)
            shared = sum(
                1 for x in ta if any(x == y or x.startswith(y) or y.startswith(x) for y in tb)
            )
            # "Nandini" vs "Nandini Rao": every distinctive word of the shorter name is in the other
            short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
            contained = bool(short) and all(
                len(x) >= 5 and any(x == y or y.startswith(x) for y in long) for x in short
            )
            if shared >= 2 or contained or normalize_name(a.name) == normalize_name(b.name):
                out.append(
                    {
                        "a": {"id": a.id, "name": a.name, "relationship": a.relationship},
                        "b": {"id": b.id, "name": b.name, "relationship": b.relationship},
                    }
                )
    return out
