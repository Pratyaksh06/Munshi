"""How large a request body may be, enforced while it arrives.

The framework reads a body into memory before it looks at who sent it, so without a limit any
process that reaches the port could fill the memory, signed in or not.
"""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from munshi.intake.statements import MAX_BYTES

DEFAULT_LIMIT = 2 * 1024 * 1024  # the longest assistant conversation is about half of this
SIGN_IN_LIMIT = 64 * 1024  # a name and a password, or a linking code
# 500 messages of 2000 characters, escaped.
SMS_LIMIT = 8 * 1024 * 1024
# The older upload form: the file as base64 inside JSON.
STATEMENT_LIMIT = MAX_BYTES * 4 // 3 + 64 * 1024

_LIMITS = {
    "/api/auth/login": SIGN_IN_LIMIT,
    "/api/auth/setup": SIGN_IN_LIMIT,
    "/api/devices/claim": SIGN_IN_LIMIT,
    "/api/v1/devices/claim": SIGN_IN_LIMIT,
    "/api/sms": SMS_LIMIT,
    "/api/v1/sms": SMS_LIMIT,
    "/api/statements": STATEMENT_LIMIT,
}
_TOO_LARGE = "The request is too large."


class BodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = _LIMITS.get(scope["path"], DEFAULT_LIMIT)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            refusal = JSONResponse({"detail": _TOO_LARGE}, status_code=413)
            await refusal(scope, receive, send)
            return
        arrived = 0
        too_large = started = False

        async def counted() -> Message:
            nonlocal arrived, too_large
            message = await receive()
            if message["type"] == "http.request":
                arrived += len(message.get("body", b""))
                if arrived > limit:  # sent in pieces, with no length declared
                    # Stop reading. Raising here would be reworded by the layers in between.
                    too_large = True
                    return {"type": "http.disconnect"}
            return message

        async def unless_refused(message: Message) -> None:
            nonlocal started
            if too_large and not started:
                return  # whatever the app makes of the cut-off body is replaced below
            started = True
            await send(message)

        try:
            await self.app(scope, counted, unless_refused)
        except Exception:
            if not too_large:
                raise
        if too_large and not started:
            refusal = JSONResponse({"detail": _TOO_LARGE}, status_code=413)
            await refusal(scope, receive, send)
