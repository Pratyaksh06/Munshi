"""Aggregations for the dashboard. Every figure is a sum over journal lines, so transfers,
family savings and loans can never leak into income or spending totals.

The parts: ``totals`` (the sums), ``summary`` (period views), ``people`` (family, loans, balances).
Callers use ``from munshi.ledger import reports``."""

from __future__ import annotations

from munshi.ledger.reports.people import (
    _LOAN_SIGN,
    bank_balance,
    coverage,
    family,
    loans,
)
from munshi.ledger.reports.summary import (
    _inr,
    flow,
    insights,
    monthly,
    summary,
)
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

__all__ = [
    "_LOAN_SIGN",
    "Totals",
    "_inr",
    "add_months",
    "bank_balance",
    "coverage",
    "family",
    "flow",
    "insights",
    "load_txns",
    "loans",
    "local_bounds",
    "month_start",
    "monthly",
    "previous_range",
    "summary",
    "totals",
    "totals_json",
]
