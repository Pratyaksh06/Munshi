"""connected transactions (stories of 2-4 linked transactions)

Revision ID: c4e8a1f0b7d2
Revises: b81f4c2d9e30
Create Date: 2026-10-20 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import munshi.platform.models.base

revision: str = "c4e8a1f0b7d2"
down_revision: str | None = "b81f4c2d9e30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "txn_group",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", munshi.platform.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_txn_group")),
    )


def downgrade() -> None:
    op.drop_table("txn_group")
