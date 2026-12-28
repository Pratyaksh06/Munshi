"""Taking in what a bank sends: storing alerts and statements as evidence, reading them into
observations, and removing history.

It sits beside ``ledger``: intake calls the readers in ``ingest`` and the registry of bank sources,
then hands the rows to ``ledger.pipeline`` to turn into transactions. ``ledger`` never imports it.
"""

from __future__ import annotations

from munshi.intake.artifacts import (
    IngestOutcome,
    _store_result,
    accept_unverified,
    frozen_statement_ids,
    ingest_email,
    ingest_sms,
    reanchor_days,
    reparse_all,
    store_statement,
)

__all__ = [
    "IngestOutcome",
    "_store_result",
    "accept_unverified",
    "frozen_statement_ids",
    "ingest_email",
    "ingest_sms",
    "reanchor_days",
    "reparse_all",
    "store_statement",
]
