"""The optional AI assistant: its settings, and asking it a question."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from munshi.api.deps import AppSettings, CurrentSession, DbSession
from munshi.assistant import service
from munshi.assistant import settings as store
from munshi.assistant.providers import ProviderError
from munshi.platform.bootstrap import open_database
from munshi.platform.db import make_session_factory
from munshi.platform.models.audit import record_audit

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


class ConfigIn(BaseModel):
    enabled: bool
    provider: str
    model: str = Field(default="", max_length=100)
    base_url: str = Field(default="", max_length=300)
    protect_identities: bool = True
    api_key: str | None = Field(default=None, max_length=500, repr=False)


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatIn(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=30)


def _allowed(settings: Any) -> None:
    if not getattr(settings, "assistant_allowed", True):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "The assistant is switched off on this server."
        )


def _public(request: Request, settings: Any) -> dict[str, Any]:
    cfg = store.load(settings.data_dir)
    return {
        "allowed": getattr(settings, "assistant_allowed", True),
        "enabled": cfg.enabled,
        "provider": cfg.provider,
        "model": cfg.model,
        "base_url": cfg.base_url,
        "protect_identities": cfg.protect_identities,
        "has_key": bool(store.load_key(request.app.state.store, cfg)),
        "default_models": store.DEFAULT_MODELS,
    }


@router.get("/config")
def get_config(request: Request, settings: AppSettings, _s: CurrentSession) -> dict[str, Any]:
    return _public(request, settings)


@router.put("/config")
def put_config(
    body: ConfigIn, request: Request, settings: AppSettings, db: DbSession, session: CurrentSession
) -> dict[str, Any]:
    _allowed(settings)
    previous = store.load(settings.data_dir)
    cfg = store.AssistantSettings(
        enabled=body.enabled,
        provider=body.provider,
        model=body.model.strip(),
        base_url=body.base_url.strip(),
        protect_identities=body.protect_identities,
    )
    if cfg.provider == "anthropic" and not cfg.model:
        cfg.model = store.DEFAULT_MODELS["anthropic"]
    try:
        cfg.validate()
        store.bind_old_key(request.app.state.store, previous)
        if body.api_key and body.api_key.strip():
            store.save_key(request.app.state.store, cfg, body.api_key.strip())
        if cfg.enabled and not _key(request, cfg) and cfg.provider != "openai_compatible":
            raise store.SettingsError("Paste your API key to turn the assistant on.")
        store.save(settings.data_dir, cfg)
    except store.SettingsError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="assistant.config",
        details={
            "enabled": cfg.enabled,
            "was_enabled": previous.enabled,
            "provider": cfg.provider,
            "model": cfg.model,
            "protect_identities": cfg.protect_identities,
            "key_changed": bool(body.api_key and body.api_key.strip()),
        },
    )
    db.commit()
    return _public(request, settings)


@router.delete("/key", status_code=status.HTTP_204_NO_CONTENT)
def delete_key(
    request: Request, settings: AppSettings, db: DbSession, session: CurrentSession
) -> None:
    request.app.state.store.delete(store.KEY_NAME)
    cfg = store.load(settings.data_dir)
    if cfg.enabled and cfg.provider != "openai_compatible":
        cfg.enabled = False
        store.save(settings.data_dir, cfg)
    record_audit(db, actor=f"user:{session.user_id}", action="assistant.key_removed")
    db.commit()


def _key(request: Request, cfg: store.AssistantSettings) -> str:
    return store.load_key(request.app.state.store, cfg)


def _tool_factory(request: Request, settings: Any) -> sessionmaker[Session]:
    state = request.app.state
    factory = getattr(state, "assistant_factory", None)
    if factory is None:
        # Its own pool, so the read-only pragma never touches the connections the app writes with.
        factory = make_session_factory(open_database(settings, state.store))
        state.assistant_factory = factory
    return factory


@router.post("/test")
def test(request: Request, settings: AppSettings, _s: CurrentSession) -> dict[str, str]:
    """Checks the key and model. The request carries no financial data."""
    _allowed(settings)
    cfg = store.load(settings.data_dir)
    try:
        reply = service.check_connection(cfg, _key(request, cfg))
    except (ProviderError, store.SettingsError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    return {"reply": reply}


@router.post("/chat")
def chat(
    body: ChatIn, request: Request, settings: AppSettings, db: DbSession, _s: CurrentSession
) -> dict[str, Any]:
    _allowed(settings)
    cfg = store.load(settings.data_dir)
    if not cfg.enabled:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The assistant is turned off. Turn it on in Settings."
        )
    if body.messages[-1].role != "user":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "The last message must be yours."
        )
    names = service.known_names(db)
    db.rollback()  # end the read transaction: the model call below can take a while
    try:
        result = service.ask(
            cfg,
            _key(request, cfg),
            [m.model_dump() for m in body.messages],
            _tool_factory(request, settings),
            names,
        )
    except (ProviderError, store.SettingsError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    record_audit(
        db,
        actor="assistant",
        action="assistant.ask",
        details={
            "provider": cfg.provider,
            "model": cfg.model,
            "tools": [t["name"] for t in result.tools],
            "chars_sent": result.sent_chars,
            "identities_protected": cfg.protect_identities,
        },
    )
    db.commit()
    return {
        "answer": result.text,
        "tools": [{"name": t["name"], "chars": t["chars"]} for t in result.tools],
        "chars_sent": result.sent_chars,
        "provider": cfg.provider,
        "model": cfg.model,
        "protected": cfg.protect_identities,
    }
