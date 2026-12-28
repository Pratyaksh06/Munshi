"""repair auto-created account labels

An earlier build wrote labels such as "BANK ??1234" (mis-encoded bullets). The ledger rebuild
used to repair them on every run; this does it once.

Revision ID: a3c9d2e7f104
Revises: 69f231752ce2
Create Date: 2026-10-15 00:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3c9d2e7f104"
down_revision: str | None = "69f231752ce2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE account SET label = upper(institution) || ' ••' || last4 "
            "WHERE auto_created = 1 AND last4 IS NOT NULL AND instr(label, '••') = 0"
        )
    )


def downgrade() -> None:
    pass  # the old labels were wrong; nothing to restore
