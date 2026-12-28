"""How tool results are written: amounts as plain decimal strings in whole units of the
currency being read, never as integer minor units."""

from __future__ import annotations

import json
from typing import Any

from munshi.domain import display
from munshi.domain.money import Money

_PAISE_KEYS = frozenset(
    {
        "income", "expenses", "investments", "cash_withdrawn", "own_transfers", "family_out",
        "family_in", "loans_out", "loans_in", "loan_repayments", "unresolved_amount",
        "net_cash_flow", "amount", "sent", "received", "net_sent", "savings_held",
        "loan_given_outstanding", "borrowed_outstanding", "household", "gifts_given", "lent",
        "repaid_to_you", "borrowed", "you_repaid", "owed_to_you", "you_owe", "net",
        "repaid_to_you_before_data", "you_repaid_before_data", "repaid_before_data",
        "total_owed_to_you", "total_you_owe", "known_assets", "known_liabilities",
        "net_worth_known", "net_worth", "total_assets", "total_liabilities", "opening", "closing",
        "debits", "credits", "spending", "balance", "spent_so_far", "previous_spent",
        "invested", "value", "gain", "added_since", "monthly_sip", "sip_this_month",
        "total", "previous_total", "previous", "totals",
        "last_amount", "usual_amount", "previous_amount", "monthly_cost", "monthly_total",
    }
)  # fmt: skip


def _rupees(minor: int) -> str:
    """An amount as a plain decimal string in the currency being read (name kept: many callers)."""
    return str(Money(minor, display.currency()).to_decimal())


def _convert(value: Any, key: str | None = None) -> Any:
    """Turn integer paise into rupee strings for every known amount field."""
    if isinstance(value, dict):
        if key == "by_purpose":
            return {k: _rupees(v) for k, v in value.items()}
        return {k: _convert(v, k) for k, v in value.items() if k != "weekday_hour"}
    if isinstance(value, list):
        if key in ("values", "totals") and all(isinstance(v, int) for v in value):
            return [_rupees(v) for v in value]
        return [_convert(v) for v in value]
    if key in _PAISE_KEYS and isinstance(value, int) and not isinstance(value, bool):
        return _rupees(value)
    return value


def _json(data: Any) -> str:
    return json.dumps(_convert(data), ensure_ascii=False, indent=1, default=str)
