"""Double-entry view of transactions.

Every posted transaction becomes balanced lines (amounts in minor units, debit positive). Reports
are sums over these lines, which is what keeps transfers, savings with family and loans from ever
being counted as income or spending.

Ledger account names:
  asset:bank:<account_id>     a bank account you own
  asset:transit:own           money moving between your own accounts (nets to 0 when both legs
                              are seen; a balance means the other side isn't tracked)
  asset:cash                  cash withdrawn (spending from cash is not observed)
  asset:investments           money put into investments
  asset:custodial:<person>    your savings held by a family member
  asset:loan_to:<person>      money you lent to a family member
  liability:loan_from:<person> money you borrowed from a family member
  liability:loans             bank loans (education loan)
  income:<category>, expense:<category>
  suspense:unclassified       not yet understood; reported as "unresolved", never as income/expense
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Line:
    account: str
    amount: int


class _TxnLike(Protocol):
    status: str
    direction: str
    amount_minor: int
    txn_type: str
    category: str | None
    purpose: str | None
    person_id: int | None
    account_id: int | None
    rail: str


_FAMILY_COUNTER = {
    # purpose -> (debit-side account when money goes out, credit-side when money comes in)
    "savings_contribution": "asset:custodial:{p}",
    "savings_withdrawal": "asset:custodial:{p}",
    "loan_given": "asset:loan_to:{p}",
    "loan_repayment_received": "asset:loan_to:{p}",
    "borrowed": "liability:loan_from:{p}",
    "loan_repaid": "liability:loan_from:{p}",
    "household_contribution": "expense:Family support",
    "gift_given": "expense:Family support",
    "gift_received": "income:Gifts received",
    "unclassified": "suspense:unclassified",
}


_LOAN_KEYS = {"loan_given", "loan_repayment_received", "borrowed", "loan_repaid"}


def lines_for(txn: _TxnLike) -> list[Line]:
    if txn.status != "posted" or txn.direction not in ("debit", "credit"):
        return []
    amount = txn.amount_minor
    bank = _money_side(txn)
    counter = _counter_account(txn)
    if counter is None:
        return []
    if txn.direction == "debit":
        return [Line(counter, amount), Line(bank, -amount)]
    return [Line(bank, amount), Line(counter, -amount)]


def _money_side(txn: _TxnLike) -> str:
    """Where the money left from / arrived to: a bank account, or for entries you added by
    hand, your cash, or a debt to the person who paid for you (``ledger/manual.py``)."""
    if txn.rail == "cash":
        return "asset:cash"
    if txn.rail == "on_behalf":
        return f"liability:loan_from:{txn.person_id if txn.person_id is not None else 'unknown'}"
    return f"asset:bank:{txn.account_id if txn.account_id is not None else 'unknown'}"


def _counter_account(txn: _TxnLike) -> str | None:
    t = txn.txn_type
    if t in ("expense", "refund"):
        return f"expense:{txn.category or 'Uncategorized'}"
    if t == "income":
        return f"income:{txn.category or 'Other income'}"
    if t == "transfer_own":
        return "asset:transit:own"
    if t == "investment":
        return "asset:investments"
    if t == "cash_withdrawal":
        return "asset:cash"
    if t == "loan_repayment":
        return "liability:loans"
    if t in ("family", "loan"):
        # Loans with anyone use the same receivable/payable accounts as loans with family.
        template = _FAMILY_COUNTER.get(txn.purpose or "unclassified", "suspense:unclassified")
        if t == "loan" and txn.purpose not in _LOAN_KEYS:
            template = "suspense:unclassified"
        return template.format(p=txn.person_id if txn.person_id is not None else "unknown")
    if t == "unclassified":
        return "suspense:unclassified"
    return None  # failed / unknown types move no money
