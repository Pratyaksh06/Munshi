"""Evidence → transactions.

``ingest_email`` stores a raw email (idempotent on its message id) and parses it.
``ingest_sms`` does the same for a bank alert SMS sent by the phone app.
``store_statement`` stores the rows of an uploaded bank statement as observations.
``rebuild`` derives every ``Txn`` from the observations, the registry (people, accounts, rules)
and the user's decisions. Because transactions are derived, re-running is always safe, and
correcting a classification never loses evidence.

Alerts are grouped first; rows of the user's own statements are then reconciled against them
(by reference, else by rail, amount and day). A matched row confirms the alert; an unmatched row
is a transaction no alert reported. Family members' statements never become the user's
transactions.

The parts, each a module here (they import downward only: ``common`` and ``identity`` first,
then ``context``, then the stages, ``rebuild`` last):

==========  ==================================================================================
common      shared constants and two tiny helpers
identity    the keys that make two observations one transaction
context     what a rebuild knows while it runs (people, accounts, rules, answers)
grouping    one candidate per payment, and statement reconciliation
refunds     tying a refund to the purchase it returns
classify    what each transaction is, and what to ask the user
rebuild     the entry point that runs the stages and keeps the user's answers
==========  ==================================================================================

Callers use ``from munshi.ledger import pipeline`` and the names below.
"""

from __future__ import annotations

from munshi.ledger.pipeline.common import STATEMENT_SOURCE, UNVERIFIED
from munshi.ledger.pipeline.context import RebuildStats, self_person
from munshi.ledger.pipeline.grouping import (
    SMS_DUPLICATE_NOTE,
    STATEMENT_ONLY_NOTE,
    _reconcile,
)
from munshi.ledger.pipeline.identity import identity, statement_identity, txn_key
from munshi.ledger.pipeline.rebuild import rebuild
from munshi.ledger.pipeline.refunds import (
    REFUND_MATCH_WINDOW,
    REFUND_QUESTION,
    refund_candidates,
)

__all__ = [
    "REFUND_MATCH_WINDOW",
    "REFUND_QUESTION",
    "SMS_DUPLICATE_NOTE",
    "STATEMENT_ONLY_NOTE",
    "STATEMENT_SOURCE",
    "UNVERIFIED",
    "RebuildStats",
    "_reconcile",
    "identity",
    "rebuild",
    "refund_candidates",
    "self_person",
    "statement_identity",
    "txn_key",
]
