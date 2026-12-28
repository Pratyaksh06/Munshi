"""Wire settings, secrets and the database together."""

from __future__ import annotations

from sqlalchemy import Engine

from munshi.platform.config import Settings
from munshi.platform.db import make_engine
from munshi.platform.security.credentials import DB_KEY, SecretStore, get_or_create_hex_key


class MissingKeyError(Exception):
    """The database file exists but its key is not in the credential store."""


def open_database(settings: Settings, store: SecretStore) -> Engine:
    settings.ensure_dirs()
    if settings.db_path.exists():
        key = store.get(DB_KEY)
        if key is None:
            raise MissingKeyError(
                f"{settings.db_path} exists but its key is missing from the credential store "
                f"(service {settings.credential_service!r}). Restore it from your recovery kit "
                "with `munshi restore-key`."
            )
    else:
        key = get_or_create_hex_key(store, DB_KEY)
    return make_engine(settings.db_path, key)
