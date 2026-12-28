"""Registry, evidence and transaction tables.

Layering (see docs/architecture.md):
  Artifact (raw email, encrypted, immutable)
    -> Observation (one parsed claim, immutable per parser version)
      -> Txn (deduplicated, classified movement; *derived*, rebuilt from observations)
User decisions live in ``Decision`` keyed by the stable ``Txn.key`` so rebuilds never lose them.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from munshi.platform.models.base import Base, UTCDateTime, utcnow


class Person(Base):
    __tablename__ = "person"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    # self | mother | father | spouse | sibling | child | other
    relationship: Mapped[str] = mapped_column(String(32))
    # Names as banks print them, e.g. ["ASHA RAO", "ASHARAO"]; matched space-insensitively.
    bank_names: Mapped[list[str]] = mapped_column(JSON, default=list)
    # True when proposed from evidence (e.g. a payee nickname "Mother") and not yet confirmed.
    suggested: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Account(Base):
    __tablename__ = "account"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("person.id"), index=True)
    institution: Mapped[str] = mapped_column(String(32))  # the bank's id, e.g. example
    # savings | current | loan | credit_card | wallet | investment | other
    kind: Mapped[str] = mapped_column(String(32), default="savings")
    label: Mapped[str] = mapped_column(String(128))
    last4: Mapped[str | None] = mapped_column(String(4))
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")
    account_number: Mapped[str | None] = mapped_column(String(34))
    ifsc: Mapped[str | None] = mapped_column(String(11))
    vpas: Mapped[list[str]] = mapped_column(JSON, default=list)
    card_last4s: Mapped[list[str]] = mapped_column(JSON, default=list)
    # Alerts for this account reach the app (its own transactions are observed).
    tracked: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_created: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Artifact(Base):
    """A raw source document (an alert email), kept verbatim as evidence.

    The body lives in the SQLCipher-encrypted database; it is never rendered as HTML.
    """

    __tablename__ = "artifact"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(32))  # gmail_api | gmail_import | statement
    external_id: Mapped[str] = mapped_column(String(128), unique=True)
    sender: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(512))
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    sha256: Mapped[str] = mapped_column(String(64))
    body: Mapped[str] = mapped_column(Text)
    # new | parsed | ignored | unparsed | error | unverified (failed sender authentication)
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    template: Mapped[str | None] = mapped_column(String(32))
    parser_version: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[str | None] = mapped_column(String(255))
    imported_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # The receiving server's Authentication-Results header, kept so the sender check can be
    # run again when its rules change.
    authentication_results: Mapped[str | None] = mapped_column(Text)


class Observation(Base):
    """One transaction claim extracted from an artifact."""

    __tablename__ = "observation"
    __table_args__ = (UniqueConstraint("artifact_id", "seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    artifact_id: Mapped[int] = mapped_column(ForeignKey("artifact.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer, default=0)
    template: Mapped[str] = mapped_column(String(32))
    institution: Mapped[str] = mapped_column(String(32))
    account_hint: Mapped[str | None] = mapped_column(String(8))
    card_last4: Mapped[str | None] = mapped_column(String(4))
    direction: Mapped[str] = mapped_column(String(8))  # debit | credit | unknown
    amount_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    time_known: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16))  # success | failed
    rail: Mapped[str] = mapped_column(String(16))  # upi | imps | neft | card | atm | nach | ...
    reference: Mapped[str | None] = mapped_column(String(64), index=True)
    original_reference: Mapped[str | None] = mapped_column(String(64))
    counterparty_name: Mapped[str | None] = mapped_column(String(255))
    counterparty_vpa: Mapped[str | None] = mapped_column(String(255))
    counterparty_account: Mapped[str | None] = mapped_column(String(34))
    counterparty_ifsc: Mapped[str | None] = mapped_column(String(11))
    balance_after_minor: Mapped[int | None] = mapped_column(Integer)
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class Statement(Base):
    """An uploaded bank statement. Its artifact holds the PDF's positioned words, not the PDF.

    Statements of the user's own accounts feed the ledger; statements of family members' accounts
    are analysed on their own and only linked to the user's transfers, never counted as theirs.
    """

    __tablename__ = "statement"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    artifact_id: Mapped[int] = mapped_column(
        ForeignKey("artifact.id", ondelete="CASCADE"), unique=True
    )
    person_id: Mapped[int] = mapped_column(ForeignKey("person.id"), index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    institution: Mapped[str | None] = mapped_column(String(32))
    account_number: Mapped[str | None] = mapped_column(String(34))
    holder_name: Mapped[str | None] = mapped_column(String(128))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    opening_minor: Mapped[int | None] = mapped_column(Integer)
    closing_minor: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")
    rows: Mapped[int] = mapped_column(Integer, default=0)
    # Arithmetic checks on the statement itself (balance chain, totals); see ledger/statements.py.
    checks: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    uploaded_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class BalanceCheckpoint(Base):
    __tablename__ = "balance_checkpoint"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    artifact_id: Mapped[int] = mapped_column(ForeignKey("artifact.id", ondelete="CASCADE"))
    institution: Mapped[str] = mapped_column(String(32))
    account_hint: Mapped[str] = mapped_column(String(8))
    as_of: Mapped[date] = mapped_column(Date)
    balance_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")


class Txn(Base):
    """A deduplicated, classified movement on one account. Rebuilt from observations."""

    __tablename__ = "txn"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(40), unique=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("account.id"), index=True)
    direction: Mapped[str] = mapped_column(String(8))
    amount_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    time_known: Mapped[bool] = mapped_column(Boolean, default=False)
    rail: Mapped[str] = mapped_column(String(16))
    reference: Mapped[str | None] = mapped_column(String(64))
    counterparty: Mapped[str | None] = mapped_column(String(255))
    # posted | failed | void
    status: Mapped[str] = mapped_column(String(16), default="posted")
    txn_type: Mapped[str] = mapped_column(String(32), index=True)
    category: Mapped[str | None] = mapped_column(String(64), index=True)
    purpose: Mapped[str | None] = mapped_column(String(32))
    person_id: Mapped[int | None] = mapped_column(ForeignKey("person.id"))
    linked_key: Mapped[str | None] = mapped_column(String(40))
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    review_reason: Mapped[str | None] = mapped_column(String(255))
    # inferred | user_confirmed
    knowledge: Mapped[str] = mapped_column(String(16), default="inferred")
    explanation: Mapped[list[str]] = mapped_column(JSON, default=list)
    note: Mapped[str | None] = mapped_column(Text)


class TxnEvidence(Base):
    __tablename__ = "txn_evidence"

    txn_id: Mapped[int] = mapped_column(ForeignKey("txn.id", ondelete="CASCADE"), primary_key=True)
    observation_id: Mapped[int] = mapped_column(
        ForeignKey("observation.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16))  # primary | corroborating


class Decision(Base):
    """A user decision about a transaction, re-applied on every rebuild."""

    __tablename__ = "decision"
    __table_args__ = (UniqueConstraint("txn_key", "kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    txn_key: Mapped[str] = mapped_column(String(40), index=True)
    # txn_type | category | purpose | person_id | note | counterparty | refund_of |
    # not_duplicate | void | confirmed | group (a TxnGroup id)
    kind: Mapped[str] = mapped_column(String(32))
    value: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class TxnGroup(Base):
    """Transactions the user connected into one story (2-4 of them), e.g. "Standing desk: Dev
    paid on his card, I paid him back". Members are ``Decision`` rows of kind ``group`` whose
    value is this id, so membership survives rebuilds like any other answer."""

    __tablename__ = "txn_group"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Rule(Base):
    """User categorization rule: counterparty contains ``pattern`` -> set fields."""

    __tablename__ = "rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pattern: Mapped[str] = mapped_column(String(128))
    direction: Mapped[str | None] = mapped_column(String(8))  # debit | credit | None = both
    txn_type: Mapped[str | None] = mapped_column(String(32))
    category: Mapped[str | None] = mapped_column(String(64))
    person_id: Mapped[int | None] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"))
    purpose: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Holding(Base):
    """An investment portfolio whose value the user copies in from the provider's app (e.g. a
    mutual-fund account on Example Wealth). SIP debits in ``category`` after ``as_of`` are added on
    top, at cost, until the next update."""

    __tablename__ = "holding"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    provider: Mapped[str | None] = mapped_column(String(64))
    # The investment category its SIP debits are booked under.
    category: Mapped[str] = mapped_column(String(64), default="Mutual funds / SIP")
    invested_minor: Mapped[int] = mapped_column(Integer)
    value_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")
    as_of: Mapped[date] = mapped_column(Date)
    monthly_sip_minor: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class LoanAccount(Base):
    """A bank loan (e.g. an education or home loan): the outstanding balance the lender showed on
    ``as_of``. Repayments the ledger sees after that date reduce it; interest accrued since is
    estimated from ``rate_bps`` and labelled as an estimate."""

    __tablename__ = "loan_account"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    lender: Mapped[str | None] = mapped_column(String(64))
    outstanding_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")
    as_of: Mapped[date] = mapped_column(Date)
    rate_bps: Mapped[int | None] = mapped_column(Integer)  # annual rate, 1% = 100
    emi_minor: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Budget(Base):
    """A monthly limit for one spending category (or the pseudo-category "Total")."""

    __tablename__ = "budget"
    __table_args__ = (UniqueConstraint("category", "currency"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(64))
    monthly_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class SyncState(Base):
    __tablename__ = "sync_state"

    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(String(255))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    newest_message_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Google refused the stored token: stop retrying until the user connects again.
    needs_reconnect: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class JobRun(Base):
    __tablename__ = "job_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job: Mapped[str] = mapped_column(String(32))
    trigger: Mapped[str] = mapped_column(String(16))  # schedule | manual | catch_up | import
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | ok | error
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(String(255))
