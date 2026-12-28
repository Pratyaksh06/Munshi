import json
from collections.abc import Iterator

import bank_samples as s
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from munshi import intake
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline
from munshi.mcp import server as mcp_server


@pytest.fixture
def mcp_db(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    with Session(engine) as db:
        for i, m in enumerate(
            [
                s.weekly_balance("1000.00", s.at("2026-09-01")),
                s.neft_credit("150000", "ACME SERVICES PRIVATE LIM", "ABCDN9", s.at("2026-09-30")),
                s.upi_debit("120.00", "Tea Stall", "t@upi", "900000000001", s.at("2026-10-01")),
                s.upi_debit("12000.00", "Some Person", "p@upi", "900000000002", s.at("2026-10-02")),
            ]
        ):
            intake.ingest_email(
                db,
                source="test",
                external_id=f"m{i}",
                sender=m.sender,
                subject=m.subject,
                body=m.body,
                received_at=m.received_at,
            )
        pipeline.rebuild(db)
        db.commit()
    monkeypatch.setattr(mcp_server, "_engine", engine)
    yield


def test_overview_reports_rupees_not_paise(mcp_db: None) -> None:
    data = json.loads(mcp_server.munshi_overview("2026-09-01", "2026-09-30"))
    assert data["totals"]["income"] == "150000.00"
    assert "weekday_hour" not in data


def test_search_and_detail(mcp_db: None) -> None:
    found = json.loads(mcp_server.munshi_search_transactions(query="tea"))
    assert found["total_matches"] == 1
    row = found["transactions"][0]
    assert row["amount"] == "120.00" and row["display"] == "₹120.00"
    detail = json.loads(mcp_server.munshi_transaction_detail(row["key"]))
    assert detail["evidence"][0]["email_subject"].startswith("Payment of INR")
    assert "body" not in detail["evidence"][0]  # raw email text is not exposed


def test_amount_filters_and_review_queue(mcp_db: None) -> None:
    big = json.loads(mcp_server.munshi_search_transactions(min_amount=10000, direction="debit"))
    assert [t["counterparty"] for t in big["transactions"]] == ["Some Person"]
    queue = json.loads(mcp_server.munshi_review_queue())
    assert queue and queue[0]["question"]


def test_bad_date_is_explained(mcp_db: None) -> None:
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        mcp_server.munshi_overview("13/10/2026")


def test_every_tool_is_marked_read_only() -> None:
    import asyncio

    tools = asyncio.run(mcp_server.mcp.list_tools())
    assert tools, "no tools registered"
    for tool in tools:
        assert tool.annotations is not None and tool.annotations.read_only_hint is True, tool.name


def test_statements_tool_reports_rupees(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    import statement_samples as ss

    with Session(engine) as db:
        me = pipeline.self_person(db)
        statement, _ = intake_statements.upload(
            db, data=ss.to_pdf(ss.september()), file_name="sep.pdf", person_id=me.id
        )
        pipeline.rebuild(db)
        db.commit()
        statement_id = statement.id
    monkeypatch.setattr(mcp_server, "_engine", engine)
    listing = json.loads(mcp_server.munshi_statements())
    assert listing[0]["opening"] == "50000.00"
    detail = json.loads(mcp_server.munshi_statements(statement_id))
    assert detail["reconciliation"]["statement_only"] == len(ss.SEPTEMBER)
    assert detail["checks"]["balance_chain_ok"] is True


def test_connector_connection_cannot_write(mcp_db: None) -> None:
    """Read-only is enforced by SQLite itself, not only by which tools exist."""
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    with pytest.raises(OperationalError, match="readonly"), mcp_server._db() as session:
        session.execute(text("DELETE FROM txn"))
