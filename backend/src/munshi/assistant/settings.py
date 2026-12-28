"""The assistant's saved choices. The API key is in the credential store, never in this file."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlparse

from munshi.platform.config import is_loopback
from munshi.platform.security.credentials import SecretStore

KEY_NAME = "assistant-api-key"
PROVIDERS = ("anthropic", "openai", "openai_compatible")
DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "openai": "", "openai_compatible": ""}
OPENAI_URL = "https://api.openai.com/v1"


class SettingsError(ValueError):
    pass


@dataclass
class AssistantSettings:
    enabled: bool = False
    provider: str = "anthropic"
    model: str = DEFAULT_MODELS["anthropic"]
    base_url: str = ""  # openai_compatible only (Ollama, LM Studio, OpenRouter, ...)
    # Replace family and contact names, UPI ids and long numbers before anything is sent.
    protect_identities: bool = True

    def endpoint(self) -> str:
        """Where requests go; checked so a typo can't send financial data over plain http."""
        if self.provider == "anthropic":
            return "https://api.anthropic.com"
        url = OPENAI_URL if self.provider == "openai" else self.base_url.strip().rstrip("/")
        check_url(url)
        return url

    def validate(self) -> None:
        if self.provider not in PROVIDERS:
            raise SettingsError("Choose Anthropic, OpenAI or an OpenAI-compatible server.")
        if len(self.model) > 100:
            raise SettingsError("That model name is too long.")
        if self.provider != "anthropic" and not self.model.strip():
            raise SettingsError("Enter the model name to use.")
        if self.provider == "openai_compatible":
            check_url(self.base_url.strip().rstrip("/"))


def check_url(url: str) -> None:
    parts = urlparse(url)
    host = parts.hostname or ""
    if parts.scheme == "https" and host:
        return
    if parts.scheme == "http" and host and is_loopback(host):
        return  # a model running on this computer
    raise SettingsError(
        "The server address must start with https://, or http:// for a model on this computer "
        "(localhost)."
    )


def save_key(secrets: SecretStore, cfg: AssistantSettings, key: str) -> None:
    """Keep the key together with the address it was entered for."""
    secrets.set(KEY_NAME, json.dumps({"endpoint": cfg.endpoint(), "key": key}))


def load_key(secrets: SecretStore, cfg: AssistantSettings) -> str:
    """The stored key if it was entered for where ``cfg`` sends requests, else "". One
    provider's key is never handed to another because the settings changed."""
    raw = secrets.get(KEY_NAME) or ""
    if not raw.startswith("{"):
        return raw  # saved before keys carried an address: it goes with the saved settings
    try:
        saved = json.loads(raw)
        return str(saved["key"]) if saved["endpoint"] == cfg.endpoint() else ""
    except (ValueError, KeyError, TypeError):  # SettingsError is a ValueError
        return ""


def bind_old_key(secrets: SecretStore, cfg: AssistantSettings) -> None:
    """Give a key saved without an address the one in use now, before the settings change."""
    raw = secrets.get(KEY_NAME) or ""
    if raw and not raw.startswith("{"):
        try:
            save_key(secrets, cfg, raw)
        except SettingsError:  # the saved address is unusable: the key goes nowhere
            secrets.delete(KEY_NAME)


def path_for(data_dir: Path) -> Path:
    return data_dir / "assistant.json"


def load(data_dir: Path) -> AssistantSettings:
    try:
        raw = json.loads(path_for(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return AssistantSettings()
    fields = AssistantSettings.__dataclass_fields__
    return AssistantSettings(**{k: v for k, v in raw.items() if k in fields})


def save(data_dir: Path, value: AssistantSettings) -> None:
    value.validate()
    target = path_for(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(value), indent=2), encoding="utf-8")
    os.replace(tmp, target)
