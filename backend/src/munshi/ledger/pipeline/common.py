"""Names every part of the pipeline shares."""

from __future__ import annotations

from munshi.platform.models import Txn

STATEMENT_SOURCE = "statement"

UNVERIFIED = "unverified"


def _review(txn: Txn, reason: str) -> None:
    txn.needs_review = True
    txn.review_reason = reason


def _display(name: str | None) -> str:
    """Bank names are upper case ("RAHUL MEHTA"); show them as the UI does ("Rahul Mehta")."""
    return (name or "").strip().title()
