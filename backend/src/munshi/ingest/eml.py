"""Read saved emails (``.eml`` files) so mail from any provider can be imported.

Every mail client can save or drag out a message as ``.eml``. ``munshi import-emails FOLDER``
reads a folder of them (and ``.jsonl`` files, see the CLI help).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage as StdMessage
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any

from munshi.domain.text import html_to_text
from munshi.ingest import gmail


def read_eml(path: Path) -> dict[str, Any]:
    """One message as the dict ``import-emails`` takes: id, sender, subject, date, body."""
    raw = path.read_bytes()
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    when = parsedate_to_datetime(str(msg["date"])) if msg["date"] else None
    if when is None:
        when = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    elif when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    message_id = str(msg["message-id"] or "").strip() or hashlib.sha256(raw).hexdigest()
    item: dict[str, Any] = {
        "id": message_id,
        "sender": parseaddr(str(msg["from"] or ""))[1].lower(),
        "subject": str(msg["subject"] or ""),
        "date": when.isoformat(),
        "body": _body(msg),
    }
    # Only the topmost header: each server a message passes through adds its own above the
    # others, so the first is the receiving server's. Lower ones may be forged by the sender.
    auth = msg.get_all("authentication-results")
    if auth:
        top = str(auth[0])
        # One in Google's name counts only where the Gmail sync would believe it.
        claims_google = gmail.authserv_id(top) in gmail.TRUSTED_AUTHSERV
        if not claims_google or gmail.trusted_results(list(msg.raw_items())):
            item["authentication_results"] = top
    return item


def _body(msg: StdMessage) -> str:
    plain = msg.get_body(preferencelist=("plain",))
    if plain is not None:
        return str(plain.get_content())
    html = msg.get_body(preferencelist=("html",))
    return html_to_text(str(html.get_content())) if html is not None else ""
