"""loan accounts and budgets

Revision ID: d5f2b3a9c801
Revises: c4e8a1f0b7d2
Create Date: 2026-12-21 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import munshi.platform.models.base

revision: str = "d5f2b3a9c801"
down_revision: str | None = "c4e8a1f0b7d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "loan_account",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("lender", sa.String(length=64), nullable=True),
        sa.Column("outstanding_minor", sa.Integer(), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("rate_bps", sa.Integer(), nullable=True),
        sa.Column("emi_minor", sa.Integer(), nullable=True),
        sa.Column("created_at", munshi.platform.models.base.UTCDateTime(), nullable=False),
        sa.Column("updated_at", munshi.platform.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_loan_account")),
    )
    op.create_table(
        "budget",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("monthly_minor", sa.Integer(), nullable=False),
        sa.Column("created_at", munshi.platform.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_budget")),
        sa.UniqueConstraint("category", name=op.f("uq_budget_category")),
    )


def downgrade() -> None:
    op.drop_table("budget")
    op.drop_table("loan_account")
