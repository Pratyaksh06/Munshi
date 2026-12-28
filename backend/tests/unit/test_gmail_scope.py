"""Gmail is only ever asked for, and only ever keeps, mail from the senders the user added."""

from __future__ import annotations

from typing import Any

import pytest

from munshi.ingest import gmail
from munshi.platform.security.credentials import MemorySecretStore
from munshi.sources import registry


class _Call:
    def __init__(self, result: Any) -> None:
        self.result = result

    def execute(self) -> Any:
        return self.result


class _Mailbox:
    """Stands in for the Gmail service; returns every message whatever was searched for."""

    def __init__(self, senders: list[str]) -> None:
        self.senders = senders
        self.queries: list[str] = []

    def users(self) -> _Mailbox:
        return self

    def messages(self) -> _Mailbox:
        return self

    def list(self, **kwargs: Any) -> _Call:
        self.queries.append(kwargs["q"])
        return _Call({"messages": [{"id": str(i)} for i in range(len(self.senders))]})

    def get(self, **kwargs: Any) -> _Call:
        headers = [{"name": "From", "value": self.senders[int(kwargs["id"])]}]
        return _Call({"id": kwargs["id"], "internalDate": "0", "payload": {"headers": headers}})


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> _Mailbox:
    box = _Mailbox(
        [
            "Bank <alerts@examplebank.test>",
            "friend@example.com",
            '"alerts@examplebank.test" <someone@elsewhere.example>',
        ]
    )
    monkeypatch.setattr("googleapiclient.discovery.build", lambda *a, **k: box)
    monkeypatch.setattr(gmail, "_credentials", lambda store: None)
    return box


def test_with_no_sender_added_gmail_is_not_asked_for_anything(mailbox: _Mailbox) -> None:
    registry.set_senders(())
    assert list(gmail.fetch(MemorySecretStore(), None)) == []
    assert mailbox.queries == []  # "from:()" would have matched the whole mailbox
    with pytest.raises(ValueError):
        gmail.build_query([], None)


def test_only_mail_from_an_added_sender_is_kept(mailbox: _Mailbox) -> None:
    assert [m.sender for m in gmail.fetch(MemorySecretStore(), None)] == ["alerts@examplebank.test"]
    assert mailbox.queries[0].startswith("from:(") and "examplebank.test" in mailbox.queries[0]
