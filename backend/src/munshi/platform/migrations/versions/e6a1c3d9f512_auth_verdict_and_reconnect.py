"""keep the sender-authentication header; remember that Gmail needs reconnecting

Revision ID: e6a1c3d9f512
Revises: d5f2b3a9c801
Create Date: 2026-12-22 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e6a1c3d9f512"
down_revision: str | None = "d5f2b3a9c801"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("artifact", sa.Column("authentication_results", sa.Text(), nullable=True))
    op.add_column(
        "sync_state",
        sa.Column("needs_reconnect", sa.Boolean(), nullable=False, server_default="0"),
    )
    # What the scheduler used to read out of the error text.
    op.execute("UPDATE sync_state SET needs_reconnect = 1 WHERE last_error LIKE 'RefreshError%'")


def downgrade() -> None:
    op.drop_column("sync_state", "needs_reconnect")
    op.drop_column("artifact", "authentication_results")
