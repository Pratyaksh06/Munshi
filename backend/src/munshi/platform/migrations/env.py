"""Alembic environment.

Migrations always run on a connection supplied by ``munshi.platform.migrate`` (the database is
encrypted, so Alembic cannot open it from a URL on its own).
"""

from alembic import context

from munshi.platform.models import Base

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations through `munshi migrate`, not the alembic CLI")

context.configure(
    connection=connection,
    target_metadata=Base.metadata,
    render_as_batch=True,  # SQLite cannot ALTER most things in place
    compare_type=True,
)
with context.begin_transaction():
    context.run_migrations()
