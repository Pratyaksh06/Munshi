"""ORM models. Importing this package registers every table on ``Base.metadata``."""

from munshi.platform.models.audit import AuditLog
from munshi.platform.models.auth import AppUser, AuthSession, Device
from munshi.platform.models.base import Base
from munshi.platform.models.ledger import (
    Account,
    Artifact,
    BalanceCheckpoint,
    Budget,
    Decision,
    Holding,
    JobRun,
    LoanAccount,
    Observation,
    Person,
    Rule,
    Statement,
    SyncState,
    Txn,
    TxnEvidence,
    TxnGroup,
)

__all__ = [
    "Account",
    "AppUser",
    "Artifact",
    "AuditLog",
    "AuthSession",
    "BalanceCheckpoint",
    "Base",
    "Budget",
    "Decision",
    "Device",
    "Holding",
    "JobRun",
    "LoanAccount",
    "Observation",
    "Person",
    "Rule",
    "Statement",
    "SyncState",
    "Txn",
    "TxnEvidence",
    "TxnGroup",
]
