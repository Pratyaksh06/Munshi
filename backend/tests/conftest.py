from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from munshi.api.app import create_app
from munshi.platform import migrate
from munshi.platform.config import Settings
from munshi.platform.db import make_engine, make_session_factory
from munshi.platform.security.auth import SETUP_CODE as SETUP_CODE_ENTRY
from munshi.platform.security.credentials import MemorySecretStore

# Tests never read the real settings file in %APPDATA%.
Settings.model_config["env_file"] = None

BASE_URL = "http://127.0.0.1:8765"
# The code `munshi init` would print; first-run setup requires it.
SETUP = {"setup_code": "TESTC-ODE01"}


def seeded_store() -> MemorySecretStore:
    """A credential store holding the setup code that ``SETUP`` carries."""
    store = MemorySecretStore()
    store.set(SETUP_CODE_ENTRY, hashlib.sha256(b"TESTCODE01").hexdigest())
    return store


@pytest.fixture
def db_key() -> str:
    return secrets.token_hex(32)


@pytest.fixture
def engine(tmp_path: Path, db_key: str) -> Iterator[Engine]:
    eng = make_engine(tmp_path / "test.db", db_key)
    migrate.upgrade(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return make_session_factory(engine)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        port=8765,
        frontend_dist=tmp_path / "no-ui",
        google_client_secret=tmp_path / "google" / "client.json",  # never the real AppData path
    )


@pytest.fixture
def client(settings: Settings, session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app = create_app(settings, session_factory, store=seeded_store())
    with TestClient(app, base_url=BASE_URL) as c:
        yield c


@pytest.fixture(autouse=True)
def _the_example_bank_is_added() -> Iterator[None]:
    """The registry is process-wide: each test begins (and leaves it) with only the made-up
    bank's alert address saved, as if the user had added it."""
    from bank_samples import SAVED

    from munshi.sources import registry

    registry.set_senders((SAVED,))
    yield
    registry.set_senders(())
