"""Talking to a model provider over HTTPS, with tool calls. Standard library only."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol

TIMEOUT_SECONDS = 120
MAX_OUTPUT_TOKENS = 2048


class ProviderError(Exception):
    """A failure worth showing to the user, worded without any secret in it."""


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Step:
    text: str
    calls: list[ToolCall] = field(default_factory=list)


class Chat(Protocol):
    def step(self) -> Step: ...

    def answer_tools(self, results: list[tuple[ToolCall, str]]) -> None: ...


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the API key to whatever address the server names."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def _post(url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(  # noqa: S310  (scheme checked in settings.check_url)
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "munshi", **headers},
        method="POST",
    )
    try:
        with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise ProviderError(_http_message(exc)) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ProviderError(f"Could not reach the provider ({reason}).") from None
    except ValueError:
        raise ProviderError("The provider sent a reply this app could not read.") from None
    if not isinstance(data, dict):
        raise ProviderError("The provider sent a reply this app could not read.")
    return data


def _http_message(exc: urllib.error.HTTPError) -> str:
    detail = ""
    try:
        body = json.loads(exc.read())
        err = body.get("error", body) if isinstance(body, dict) else {}
        detail = err.get("message", "") if isinstance(err, dict) else str(err)
    except (ValueError, OSError):
        pass
    if 300 <= exc.code < 400:
        return "The server address redirects somewhere else. Enter the final address in Settings."
    if exc.code in (401, 403):
        return "The provider rejected the API key. Check it in Settings."
    if exc.code == 404:
        return f"The provider does not know that model or address. {detail}".strip()
    if exc.code == 429:
        return "The provider says you have sent too many requests or used up your credit."
    return f"The provider returned an error ({exc.code}). {detail}".strip()[:400]


class AnthropicChat:
    def __init__(
        self,
        *,
        key: str,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> None:
        self._headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        self._body: dict[str, Any] = {
            "model": model,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "system": system,
            "messages": list(messages),
        }
        if tools:
            self._body["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["schema"]}
                for t in tools
            ]
        self._url = "https://api.anthropic.com/v1/messages"

    def step(self) -> Step:
        data = _post(self._url, self._headers, self._body)
        blocks = data.get("content") or []
        self._body["messages"].append({"role": "assistant", "content": blocks})
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        calls = [
            ToolCall(b["id"], b["name"], b.get("input") or {})
            for b in blocks
            if b.get("type") == "tool_use"
        ]
        return Step(text, calls)

    def answer_tools(self, results: list[tuple[ToolCall, str]]) -> None:
        self._body["messages"].append(
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": c.id, "content": out}
                    for c, out in results
                ],
            }
        )


class OpenAIChat:
    """OpenAI, and any server that speaks the same chat API (Ollama, LM Studio, OpenRouter)."""

    def __init__(
        self,
        *,
        base_url: str,
        key: str,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> None:
        self._headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "system", "content": system}, *messages],
        }
        if tools:
            self._body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["schema"],
                    },
                }
                for t in tools
            ]
        self._url = f"{base_url}/chat/completions"

    def step(self) -> Step:
        data = _post(self._url, self._headers, self._body)
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("The provider sent an empty reply.")
        message = choices[0].get("message") or {}
        self._body["messages"].append({k: v for k, v in message.items() if v is not None})
        calls: list[ToolCall] = []
        for c in message.get("tool_calls") or []:
            fn = c.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            calls.append(
                ToolCall(
                    c.get("id", ""), fn.get("name", ""), args if isinstance(args, dict) else {}
                )
            )
        return Step(message.get("content") or "", calls)

    def answer_tools(self, results: list[tuple[ToolCall, str]]) -> None:
        for call, out in results:
            self._body["messages"].append({"role": "tool", "tool_call_id": call.id, "content": out})
