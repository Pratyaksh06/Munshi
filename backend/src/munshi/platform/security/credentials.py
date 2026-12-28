"""Secret storage.

Production uses the OS credential store through ``keyring`` (on Windows: Credential Manager,
protected by DPAPI under the user's login). Tests use ``MemorySecretStore``.
"""

from __future__ import annotations

import contextlib
import secrets
from typing import Protocol

import keyring
import keyring.errors

DB_KEY = "db-key"


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...

    def set(self, name: str, value: str) -> None: ...

    def delete(self, name: str) -> None: ...


class KeyringSecretStore:
    def __init__(self, service: str) -> None:
        self._service = service

    def get(self, name: str) -> str | None:
        value: str | None = keyring.get_password(self._service, name)
        return value

    def set(self, name: str, value: str) -> None:
        keyring.set_password(self._service, name, value)

    def delete(self, name: str) -> None:
        with contextlib.suppress(keyring.errors.PasswordDeleteError):
            keyring.delete_password(self._service, name)


class MemorySecretStore:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self._values.get(name)

    def set(self, name: str, value: str) -> None:
        self._values[name] = value

    def delete(self, name: str) -> None:
        self._values.pop(name, None)


def get_or_create_hex_key(store: SecretStore, name: str, nbytes: int = 32) -> str:
    """Return the hex key stored under ``name``, generating a random one on first use."""
    existing = store.get(name)
    if existing is not None:
        return existing
    key = secrets.token_hex(nbytes)
    store.set(name, key)
    return key
