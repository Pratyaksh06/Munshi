"""A tax-year pack for a chartered accountant: plain CSV files in one zip.

It organises what the bank data shows (income by head, investments, loan repayments, family and
gift flows, cash, statement checks) and says plainly what it cannot know: TDS, deductions that
need a receipt, the lender's interest split, capital gains. It is a working file, not a tax
computation or advice.
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections import defaultdict
from collections.abc import Sequence
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain import display
from munshi.domain.money import Money
from munshi.domain.timeutil import LOCAL
from munshi.ledger.loans import loan_entries
from munshi.ledger.reports import add_months, load_txns, local_bounds
from munshi.platform.models import Person, Statement, Txn

# How the app's income categories read to a tax professional (a starting label to confirm).
INCOME_HEADS = {
    "Salary": "Salary",
    "Freelance income": "Profession / business receipts (freelance)",
    "Interest": "Interest (other sources)",
    "Gifts received": "Gifts received",
    "Cashback & rewards": "Other income (cashback/rewards)",
    "Received from people": "Money received from individuals (nature to be confirmed)",
    "Other income": "Other income (nature to be confirmed)",
}


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _csv(header: list[str], rows: Sequence[Sequence[object]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(x) for x in row])
    return buf.getvalue()


def _rupees(minor: int) -> str:
    """A plain decimal in the current request's currency ("1234.50")."""
    return f"{Money(minor, display.currency()).to_decimal():f}"


def _day(t: Txn) -> str:
    return t.occurred_at.astimezone(LOCAL).date().isoformat()


def tax_year_bounds(start_year: int) -> tuple[date, date]:
    return date(start_year, 4, 1), date(start_year + 1, 3, 31)


def build(db: Session, start_year: int, today: date) -> bytes:
    start, end = tax_year_bounds(start_year)
    lo, hi = local_bounds(start, end)
    txns = [t for t in load_txns(db, lo, hi) if t.status == "posted"]
    people = {p.id: p for p in db.scalars(select(Person))}

    def person_of(t: Txn) -> Person | None:
        return people.get(t.person_id) if t.person_id is not None else None

    def name(t: Txn) -> str:
        p = person_of(t)
        return p.name if p else ""

    label = f"{start_year}-{str(start_year + 1)[2:]}"
    files: dict[str, str] = {}

    # ---- income by head and month
    months = [add_months(start, i) for i in range(12)]
    heads: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    detail = []
    for t in txns:
        if t.txn_type != "income" or t.direction != "credit":
            continue
        head = INCOME_HEADS.get(t.category or "", t.category or "Other income")
        heads[head][f"{t.occurred_at.astimezone(LOCAL):%Y-%m}"] += t.amount_minor
        detail.append(
            [_day(t), head, t.category, _rupees(t.amount_minor), t.counterparty, t.reference]
        )
    keys = [m.strftime("%Y-%m") for m in months]
    files["1_income_by_head.csv"] = _csv(
        ["Head (to confirm)", *keys, "Total"],
        [
            [h, *[_rupees(v.get(k, 0)) for k in keys], _rupees(sum(v.values()))]
            for h, v in sorted(heads.items())
        ],
    )
    files["2_income_detail.csv"] = _csv(
        ["Date", "Head (to confirm)", "App category", "Amount INR", "From", "Reference"], detail
    )

    # ---- investments
    inv = [t for t in txns if t.txn_type == "investment"]
    files["3_investments.csv"] = _csv(
        ["Date", "Direction", "Category", "Amount INR", "Counterparty", "Reference"],
        [
            [
                _day(t),
                "paid in" if t.direction == "debit" else "came back",
                t.category,
                _rupees(t.amount_minor),
                t.counterparty,
                t.reference,
            ]
            for t in inv
        ],
    )

    # ---- loan repayments + loan accounts
    rep = [t for t in txns if t.txn_type == "loan_repayment"]
    files["4_loan_repayments.csv"] = _csv(
        ["Date", "Amount INR", "To", "Reference"],
        [[_day(t), _rupees(t.amount_minor), t.counterparty, t.reference] for t in rep],
    )
    files["4b_loan_accounts.csv"] = _csv(
        ["Loan", "Lender", "Outstanding now (estimate) INR", "Rate % p.a.", "EMI INR", "Basis"],
        [
            [
                e["label"],
                e["lender"],
                _rupees(e["amount"]),
                (e["loan"]["rate_bps"] or 0) / 100 if e["loan"]["rate_bps"] else "",
                _rupees(e["loan"]["emi"]) if e["loan"]["emi"] else "",
                e["basis"],
            ]
            for e in loan_entries(db, load_txns(db), today)
        ],
    )

    # ---- family and informal loans (gift / loan documentation)
    flows = [t for t in txns if t.txn_type in ("family", "loan")]
    files["5_family_and_loans.csv"] = _csv(
        ["Date", "Person", "Relationship", "Direction", "Amount INR", "Purpose", "Note"],
        [
            [
                _day(t),
                name(t),
                (p.relationship if (p := person_of(t)) else ""),
                "sent" if t.direction == "debit" else "received",
                _rupees(t.amount_minor),
                t.purpose,
                t.note,
            ]
            for t in flows
        ],
    )

    # ---- cash and spending
    files["6_cash_withdrawals.csv"] = _csv(
        ["Date", "Amount INR", "Where"],
        [
            [_day(t), _rupees(t.amount_minor), t.counterparty]
            for t in txns
            if t.txn_type == "cash_withdrawal"
        ],
    )
    spend: dict[str, int] = defaultdict(int)
    for t in txns:
        if t.txn_type == "expense":
            spend[t.category or "Uncategorized"] += (
                t.amount_minor if t.direction == "debit" else -t.amount_minor
            )
    files["7_spending_by_category.csv"] = _csv(
        ["Category", "Amount INR"],
        [[c, _rupees(a)] for c, a in sorted(spend.items(), key=lambda kv: -kv[1])],
    )
    files["8_needs_your_answer.csv"] = _csv(
        ["Date", "Direction", "Amount INR", "Counterparty", "Question"],
        [
            [_day(t), t.direction, _rupees(t.amount_minor), t.counterparty, t.review_reason]
            for t in txns
            if t.needs_review
        ],
    )

    # ---- statements that cover the year (the evidence the numbers rest on)
    stmts = [
        s
        for s in db.scalars(select(Statement).order_by(Statement.period_start))
        if s.period_end and s.period_start and s.period_end >= start and s.period_start <= end
    ]
    files["9_statement_checks.csv"] = _csv(
        ["Whose", "Bank", "Account", "From", "To", "Opening", "Closing", "Rows", "Arithmetic OK"],
        [
            [
                people[s.person_id].name if s.person_id in people else "",
                s.institution,
                s.account_number[-4:] if s.account_number else "",
                s.period_start,
                s.period_end,
                _rupees(s.opening_minor or 0),
                _rupees(s.closing_minor or 0),
                s.rows,
                bool(s.checks.get("balance_chain_ok") and s.checks.get("totals_ok")),
            ]
            for s in stmts
        ],
    )

    files["ledger.csv"] = _csv(
        ["Date", "Direction", "Amount INR", "Type", "Category", "Purpose", "Counterparty", "Ref"],
        [
            [
                _day(t),
                t.direction,
                _rupees(t.amount_minor),
                t.txn_type,
                t.category,
                t.purpose,
                t.counterparty,
                t.reference,
            ]
            for t in txns
        ],
    )

    first = min((t.occurred_at for t in txns), default=None)
    first_day = first.astimezone(LOCAL).date().isoformat() if first else "n/a"
    files["README.txt"] = (
        f"Tax year {label} (1 Apr {start_year} - 31 Mar {start_year + 1}), "
        f"prepared {today.isoformat()}\n\n"
        "WHAT THIS IS\n"
        "A working file built from the bank statements and alerts loaded into Munshi. It is "
        "not a tax computation and not advice. Heads and labels are starting points for your "
        "CA to confirm.\n\n"
        "WHAT IT COVERS\n"
        f"Data in this tax year starts {first_day}. Only accounts whose statements or alerts "
        "were loaded are included. Other banks, "
        "credit cards and accounts of family members are not part of your income or spending.\n\n"
        "WHAT IT CANNOT KNOW\n"
        "- TDS deducted (check Form 26AS / AIS against 1_income_by_head.csv)\n"
        "- Salary components, HRA, Form 16\n"
        "- Which investments qualify for a deduction, and receipts for insurance, medical "
        "bills or donations\n"
        "- Capital gains: it tracks amounts paid in and back, not units or purchase dates\n"
        "- The interest/principal split of loan repayments: use the lender's interest "
        "certificate (4b gives only an estimate)\n"
        "- Whether money sent to or received from family was a gift, a loan or savings kept "
        "for you: see 5_family_and_loans.csv and keep proof of the nature\n\n"
        "CHECK BEFORE RELYING\n"
        "8_needs_your_answer.csv lists transactions still unclassified; they are in no total.\n"
        "9_statement_checks.csv shows each statement's own arithmetic check.\n"
    )

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for fname, content in files.items():
            z.writestr(f"ca-pack-{label}/{fname}", content)
    return out.getvalue()
