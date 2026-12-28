"""A cheap fingerprint of the stored data.

It changes whenever an email, SMS or statement arrives, a sync or import runs, anything is edited
(every edit is audited), or the ledger is rebuilt differently. The UI polls it to know when to
refresh, and results that are costly to compute are cached against it.
"""

from __future__ import annotations

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from munshi.platform.models import Artifact, AuditLog, Holding, JobRun, Txn


def data_version(db: Session) -> str:
    parts = [
        db.scalar(select(func.max(Artifact.id))),
        db.scalar(select(func.max(AuditLog.id))),
        db.scalar(select(func.max(JobRun.id))),
        db.scalar(select(func.max(Holding.updated_at))),
        *db.execute(
            select(
                func.count(Txn.id),
                func.coalesce(func.sum(Txn.amount_minor), 0),
                func.coalesce(func.sum(case((Txn.needs_review.is_(True), 1), else_=0)), 0),
            )
        ).one(),
    ]
    return "|".join(str(p) for p in parts)
