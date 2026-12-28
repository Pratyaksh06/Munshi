"""a currency on every stored amount (existing rows are rupees)

Revision ID: f7b2d4e8a913
Revises: e6a1c3d9f512
Create Date: 2026-12-23 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f7b2d4e8a913"
down_revision: str | None = "e6a1c3d9f512"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# txn and observation already carry one; these tables held amounts without saying in what.
TABLES = ("account", "statement", "balance_checkpoint", "holding", "loan_account", "budget")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"),
        )
    # One budget per category *and currency*.
    with op.batch_alter_table("budget", recreate="always") as batch:
        batch.drop_constraint("uq_budget_category", type_="unique")
        batch.create_unique_constraint("uq_budget_category", ["category", "currency"])


def downgrade() -> None:
    with op.batch_alter_table("budget", recreate="always") as batch:
        batch.drop_constraint("uq_budget_category", type_="unique")
        batch.create_unique_constraint("uq_budget_category", ["category"])
    for table in reversed(TABLES):
        op.drop_column(table, "currency")
