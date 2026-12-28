"""Application settings.

Values come from environment variables prefixed ``MUNSHI_`` (for example ``MUNSHI_DATA_DIR``).
Secrets never live here: they are kept in the operating system's credential store (see
``munshi.platform.security.credentials``).
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from platformdirs import user_config_dir, user_data_dir
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from munshi.domain import timeutil
from munshi.domain.money import DEFAULT_CURRENCY, default_amounts, minor_exponent
from munshi.platform import prefs

LOOPBACK_NAMES = frozenset({"127.0.0.1", "localhost", "::1"})

# src/munshi/config.py -> repository root is four levels up.
_REPO_ROOT = Path(__file__).resolve().parents[4]


@dataclass(frozen=True)
class Thresholds:
    """Classification amounts. The two ``_minor`` fields are for rupees (in paise); ``others``
    holds the amounts for each other currency, in that currency's minor units."""

    review_minor: int = 5_000_00  # transfers to/from people at or above this need a look
    salary_min_minor: int = 10_000_00  # a company transfer at or above this is salary
    others: Mapping[str, tuple[int, int]] = field(default_factory=dict)  # code -> (review, salary)

    def _pair(self, currency: str) -> tuple[int, int]:
        if currency == DEFAULT_CURRENCY:
            return self.review_minor, self.salary_min_minor
        if currency in self.others:
            return self.others[currency]
        review, salary = default_amounts(currency)
        scale = 10 ** minor_exponent(currency)
        return review * scale, salary * scale

    def review(self, currency: str = DEFAULT_CURRENCY) -> int:
        return self._pair(currency)[0]

    def salary_min(self, currency: str = DEFAULT_CURRENCY) -> int:
        return self._pair(currency)[1]


# Per-user folders (platformdirs picks the right place on Windows, macOS and Linux).
CONFIG_DIR = Path(user_config_dir("munshi", appauthor=False))
DEFAULT_DATA_DIR = Path(user_data_dir("munshi", appauthor=False))

# Optional settings files, same MUNSHI_ names as the environment (the environment wins). They let a
# background service pick up a setting without a system-wide variable. The one in the data
# folder is read last, so it wins over the one in the config folder.
SETTINGS_FILES = (
    CONFIG_DIR / "settings.env",
    Path(os.environ.get("MUNSHI_DATA_DIR") or DEFAULT_DATA_DIR) / "settings.env",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MUNSHI_", extra="ignore", env_file=SETTINGS_FILES, env_file_encoding="utf-8"
    )

    data_dir: Path = Field(default=DEFAULT_DATA_DIR)
    host: str = "127.0.0.1"
    port: int = Field(default=8787, ge=1024, le=65535)
    # Binding to anything other than loopback exposes financial data on the network.
    allow_non_loopback: bool = False
    # Extra host names that reach this server through a private HTTPS proxy on this computer,
    # such as `tailscale serve` ("my-pc.tail1234.ts.net"), comma-separated. The server still
    # binds to loopback; this only lets requests carrying those names (from your phone) in.
    remote_hosts: str = ""
    # Name under which secrets are stored in the OS credential store.
    credential_service: str = "Munshi"
    # Built web UI (``npm run build`` in frontend/). Not served if the folder is missing.
    frontend_dist: Path = Field(default=_REPO_ROOT / "frontend" / "dist")
    # OAuth "Desktop app" client downloaded from Google Cloud (not a secret in the strict sense,
    # but kept outside the repo).
    google_client_secret: Path = Field(default=CONFIG_DIR / "google_client_secret.json")
    # Off switch for the optional AI assistant: false removes it from the app entirely.
    assistant_allowed: bool = True
    sync_interval_hours: float = Field(default=3.0, gt=0)

    session_idle_minutes: int = Field(default=30, ge=1)
    session_absolute_hours: int = Field(default=12, ge=1)

    review_threshold_rupees: int = Field(default=5_000, ge=0)
    salary_min_rupees: int = Field(default=10_000, ge=0)
    # Daily encrypted copies of the database kept in backups/; older ones are deleted.
    backup_retention_days: int = Field(default=14, ge=1)

    @field_validator("host")
    @classmethod
    def _strip_host(cls, value: str) -> str:
        return value.strip()

    def apply_time_zone(self) -> None:
        """Make the zone chosen in Settings the process's own, so a day always means the same
        day. Called once by each entry point (server, command line, MCP) and not on building a
        ``Settings``: that would change a process-wide value as a side effect."""
        timeutil.set_zone(prefs.load(self.data_dir).timezone)

    @model_validator(mode="after")
    def _enforce_loopback(self) -> Settings:
        if not self.allow_non_loopback and not is_loopback(self.host):
            raise ValueError(
                f"refusing to bind to non-loopback host {self.host!r}; "
                "set MUNSHI_ALLOW_NON_LOOPBACK=true only if you understand the exposure"
            )
        return self

    @property
    def thresholds(self) -> Thresholds:
        others = {
            code: (
                pair["review"] * 10 ** minor_exponent(code),
                pair["salary_min"] * 10 ** minor_exponent(code),
            )
            for code, pair in self.preferences.amounts.items()
        }
        return Thresholds(
            review_minor=self.review_threshold_rupees * 100,
            salary_min_minor=self.salary_min_rupees * 100,
            others=others,
        )

    @property
    def preferences(self) -> prefs.Preferences:
        """What the user chose in Settings (read each time: it can change while running)."""
        return prefs.load(self.data_dir)

    # Where your own source files live (default: <data dir>/sources).
    sources_dir_override: Path | None = Field(default=None, alias="sources_dir")

    @property
    def sources_dir(self) -> Path:
        return self.sources_dir_override or self.data_dir / "sources"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "munshi.db"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def start_error_file(self) -> Path:
        """Why the server last failed to start (shown by scripts/windows/status.ps1)."""
        return self.data_dir / "last-start-error.txt"

    @field_validator("remote_hosts")
    @classmethod
    def _check_remote_hosts(cls, value: str) -> str:
        for name in _split(value):
            if not _HOSTNAME.fullmatch(name) or is_loopback(name):
                raise ValueError(f"not a host name: {name!r}")
        return value

    @property
    def remote_host_names(self) -> list[str]:
        return _split(self.remote_hosts)

    @property
    def allowed_hosts(self) -> list[str]:
        local = ["127.0.0.1", "localhost"] if is_loopback(self.host) else [self.host]
        return [*local, *self.remote_host_names]

    @property
    def allowed_origins(self) -> set[str]:
        local = {f"http://{h}:{self.port}" for h in self.allowed_hosts}
        return local | {f"https://{h}" for h in self.remote_host_names}

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.backups_dir,
            self.logs_dir,
            self.sources_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


_HOSTNAME = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def _split(value: str) -> list[str]:
    return [h.strip().lower() for h in value.split(",") if h.strip()]


def is_loopback(host: str) -> bool:
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
