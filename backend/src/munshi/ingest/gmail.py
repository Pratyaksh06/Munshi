"""Read-only Gmail connector (OAuth ``gmail.readonly``; it cannot send, change or delete mail).

Only messages from the senders of installed sources are requested.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parseaddr
from pathlib import Path
from typing import Any

from munshi.domain.text import html_to_text
from munshi.platform.security.credentials import SecretStore
from munshi.sources import registry
from munshi.sources.base import sender_matches

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
TOKEN_NAME = "gmail-token"  # noqa: S105 (credential-store entry name, not a secret)


CONSENT_TIMEOUT_SECONDS = 300


class GmailNotConnectedError(Exception):
    pass


class ConsentTimeoutError(Exception):
    """The user didn't finish Google's consent page in time (e.g. closed the tab)."""


@dataclass(frozen=True)
class RawMail:
    message_id: str
    sender: str
    subject: str
    body: str
    received_at: datetime
    # Gmail's own check that the mail really comes from the sender's domain (DMARC pass).
    verified: bool = True
    # The trusted receiving server's Authentication-Results header, kept to re-check later.
    authentication_results: str | None = None


def is_connected(store: SecretStore) -> bool:
    return store.get(TOKEN_NAME) is not None


def connect(
    client_secret: Path, store: SecretStore, timeout_seconds: int = CONSENT_TIMEOUT_SECONDS
) -> None:
    """Run Google's consent flow in the user's browser (blocking) and store the token."""
    from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError

    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret), SCOPES)
    try:
        creds = flow.run_local_server(
            host="127.0.0.1",
            port=0,
            open_browser=True,
            authorization_prompt_message="",
            success_message=("Munshi is connected to Gmail (read-only). You can close this tab."),
            timeout_seconds=timeout_seconds,
        )
    except WSGITimeoutError as exc:
        raise ConsentTimeoutError from exc
    store.set(TOKEN_NAME, creds.to_json())


# Receiving servers whose Authentication-Results we trust. Gmail stamps its own verdict with this
# authserv-id; a header a sender wrote themselves carries some other name (or none we trust).
TRUSTED_AUTHSERV = frozenset({"mx.google.com"})

_DMARC = re.compile(r"^\s*dmarc\s*=", re.IGNORECASE)
_DMARC_PASS = re.compile(r"^\s*dmarc=pass\b", re.IGNORECASE)
_HEADER_FROM = re.compile(r"\bheader\.from=([\w.-]+)", re.IGNORECASE)


def authserv_id(header_value: str) -> str:
    """The server that wrote an ``Authentication-Results`` header (its text before the ``;``)."""
    words = header_value.split(";", 1)[0].split()
    return words[0].lower() if words else ""


def dmarc_passed(authentication_results: str | None, sender: str) -> bool:
    """Whether one ``Authentication-Results`` header records DMARC pass for the sender's domain.

    The header repeats text the sender chose (the envelope address), so it is read the way it is
    written, not just cut at every ";": quoted strings and comments are set aside, a header whose
    quoting doesn't add up is refused, and there must be exactly one DMARC result.

    Alerts are trusted by their From address; without this check a spoofed
    "alerts@yourbank.example" that reached the inbox would create transactions. The caller must pass
    only a header written by the receiving server (see ``trusted_results``): a sender can add an
    ``Authentication-Results`` header of their own claiming a pass.
    """
    if not authentication_results:
        return False
    domain = sender.rpartition("@")[2].lower()
    if not domain:
        return False
    parts = _result_parts(authentication_results)
    if parts is None:
        return False
    # The first part is the authserv-id; each later part is one method's result.
    verdicts = [p for p in parts[1:] if _DMARC.match(p)]
    if len(verdicts) != 1 or not _DMARC_PASS.match(verdicts[0]):
        return False
    found = _HEADER_FROM.search(verdicts[0])
    return found is not None and found.group(1).lower() == domain


def _result_parts(header: str) -> list[str] | None:
    """The header cut at each ";" that separates results, without its comments and with quoted
    strings emptied. None if it can't be read safely: a quote or comment left open, a stray ")",
    or a quote inside a comment (how a crafted address would try to end the comment early)."""
    parts = [""]
    depth = 0
    quoted = escaped = False
    for char in header:
        if escaped:
            escaped = False
        elif char == "\\" and (quoted or depth):
            escaped = True
        elif quoted:
            quoted = char != '"'
        elif depth:
            if char == '"':
                return None
            depth += (char == "(") - (char == ")")
        elif char == '"':
            quoted = True
            parts[-1] += '""'
        elif char == "(":
            depth = 1
            parts[-1] += " "
        elif char == ")":
            return None
        elif char == ";":
            parts.append("")
        else:
            parts[-1] += char
    return None if quoted or depth else parts


def trusted_results(headers: list[tuple[str, str]]) -> str | None:
    """The Authentication-Results value written by a trusted receiving server, or None.

    ``headers`` are (name, value) pairs in message order. Headers from any other server, which
    includes anything the sender put there, are ignored. So is one in Google's name below
    another server's ``Received`` line: every server adds its lines at the top, so that server
    took the message in afterwards (as when Gmail collects mail from another mailbox) and the
    header came with it.
    """
    for name, value in headers:
        if name.lower() == "authentication-results" and authserv_id(value) in TRUSTED_AUTHSERV:
            return value
        if name.lower() == "received" and not _stamped_by_google(value):
            return None
    return None


_COMMENT = re.compile(r"\([^()]*\)")
_BY = re.compile(r"\bby\s+([^\s;]+)", re.IGNORECASE)
# Gmail's own hops name themselves by a host under google.com or by an internal address.
_GOOGLE_HOP = re.compile(r".+\.google\.com|2002:[0-9a-f:]+|10(\.\d{1,3}){3}")


def _stamped_by_google(received: str) -> bool:
    found = _BY.search(_COMMENT.sub(" ", " ".join(received.split())))
    return found is not None and bool(_GOOGLE_HOP.fullmatch(found[1].lower().rstrip(".")))


def is_auth_failure(exc: BaseException) -> bool:
    """Whether Google refused the stored token (revoked, expired for good): only reconnecting
    helps, so retrying is pointless."""
    try:
        from google.auth.exceptions import RefreshError
    except ImportError:  # the Google libraries aren't installed: it can't be this
        return False
    return isinstance(exc, RefreshError)


def disconnect(store: SecretStore) -> None:
    store.delete(TOKEN_NAME)


def _credentials(store: SecretStore) -> Any:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    raw = store.get(TOKEN_NAME)
    if raw is None:
        raise GmailNotConnectedError
    creds = Credentials.from_authorized_user_info(json.loads(raw), SCOPES)
    if not creds.valid:
        creds.refresh(Request())
        store.set(TOKEN_NAME, creds.to_json())
    return creds


def build_query(senders: list[str], after: datetime | None) -> str:
    """The Gmail search for alerts. Needs at least one sender: ``from:()`` would not limit the
    search at all, and the whole mailbox would be downloaded."""
    if not senders:
        raise ValueError("no sender to search for")
    query = "from:(" + " OR ".join(senders) + ")"
    if after is not None:
        query += f" after:{int(after.timestamp())}"
    return query


def fetch(store: SecretStore, after: datetime | None) -> Iterator[RawMail]:
    """Alerts from the senders of the sources that are on; nothing at all when there are none."""
    from googleapiclient.discovery import build

    senders = registry.email_senders()  # read once: a bank may be switched while this runs
    if not senders:
        return
    query = build_query(senders, after)
    service = build("gmail", "v1", credentials=_credentials(store), cache_discovery=False)
    users = service.users()
    page_token: str | None = None
    while True:
        resp = (
            users.messages()
            .list(
                userId="me",
                q=query,
                pageToken=page_token,
                maxResults=100,
                includeSpamTrash=False,
            )
            .execute()
        )
        for ref in resp.get("messages", []):
            full = users.messages().get(userId="me", id=ref["id"], format="full").execute()
            mail = to_raw_mail(full)
            # Gmail's "from:" also matches display names, so check the address itself.
            if mail is not None and sender_matches(mail.sender, senders):
                yield mail
        page_token = resp.get("nextPageToken")
        if not page_token:
            return


def to_raw_mail(message: dict[str, Any]) -> RawMail | None:
    payload = message.get("payload", {})
    raw_headers = payload.get("headers", [])
    headers = {h["name"].lower(): h["value"] for h in raw_headers}
    sender = parseaddr(headers.get("from", ""))[1].lower()
    if not sender:
        return None
    received = datetime.fromtimestamp(int(message["internalDate"]) / 1000, tz=UTC)
    auth = trusted_results([(h["name"], h["value"]) for h in raw_headers])
    return RawMail(
        message_id=message["id"],
        sender=sender,
        subject=headers.get("subject", ""),
        body=_body_text(payload),
        received_at=received,
        verified=dmarc_passed(auth, sender),
        authentication_results=auth,
    )


def _body_text(payload: dict[str, Any]) -> str:
    plain: list[str] = []
    html: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data:
            text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode(
                "utf-8", errors="replace"
            )
            if mime == "text/plain":
                plain.append(text)
            elif mime == "text/html":
                html.append(text)
        for child in part.get("parts", []) or []:
            walk(child)

    walk(payload)
    if plain:
        return "\n".join(plain)
    return "\n".join(html_to_text(h) for h in html)
