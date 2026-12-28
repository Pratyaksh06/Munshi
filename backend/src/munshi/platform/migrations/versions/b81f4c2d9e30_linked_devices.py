"""linked devices (phone app sending bank SMS)

Revision ID: b81f4c2d9e30
Revises: 70122d7e251c
Create Date: 2026-10-16 01:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import munshi.platform.models.base

revision: str = "b81f4c2d9e30"
down_revision: str | None = "70122d7e251c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "device",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", munshi.platform.models.base.UTCDateTime(), nullable=False),
        sa.Column("last_seen_at", munshi.platform.models.base.UTCDateTime(), nullable=True),
        sa.Column("messages", sa.Integer(), nullable=False),
        sa.Column("revoked_at", munshi.platform.models.base.UTCDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_device_token_hash")),
    )


def downgrade() -> None:
    op.drop_table("device")
