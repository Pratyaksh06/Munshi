"""Uploaded statements: reconciliation with alerts, analysis, family statements, API."""

from __future__ import annotations

import base64
import itertools
from collections.abc import Iterator
from datetime import date

import bank_samples as s
import pytest
import statement_samples as ss
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.deps import CSRF_HEADER
from munshi.domain.parsed import EmailMessage
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline, reports
from munshi.ledger import statements as stm
from munshi.ledger.networth import networth
from munshi.platform.models import Person, Rule, Statement, Txn

_ids = itertools.count()
IST = s.IST


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def feed(db: Session, *messages: EmailMessage) -> None:
    for m in messages:
        intake.ingest_email(
            db,
            source="test",
            external_id=f"s{next(_ids)}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    pipeline.rebuild(db)


NACH = s.nach(
    "2000.00", "FIN NSE Clearing Limited", "EXBK0000000000000001", s.at("2026-09-05", "07:00")
)
ALERTS = [
    s.upi_debit("120.00", "Tea Stall", "tea@upi", "800000000003", s.at("2026-09-02")),
    NACH,
    NACH,  # an auto-debit advice sent twice: one debit or two?
    s.recharge("39", "Jio Prepaid", s.at("2026-09-06", "20:00")),
    s.upi_failed("302.00", "EKART", "800000000030", s.at("2026-09-10")),
    s.neft_credit(
        "50000.00",
        "EXAMPLE TECH SERVICES PRIVATE LIMITED",
        "EXMPN00000000001",
        s.at("2026-09-20", "09:00"),
    ),
]


def upload(
    db: Session, cells: list[list[ss.Cell]], person: Person | None = None
) -> tuple[Statement, bool]:
    owner = person or pipeline.self_person(db)
    result = intake_statements.upload(
        db, data=ss.to_pdf(cells), file_name="sep.pdf", person_id=owner.id
    )
    pipeline.rebuild(db)
    db.commit()
    return result


def txns(db: Session) -> list[Txn]:
    return list(db.scalars(select(Txn).order_by(Txn.occurred_at)))


def on(db: Session, day: int, amount: int) -> list[Txn]:
    return [
        t
        for t in txns(db)
        if t.occurred_at.astimezone(IST).date() == date(2026, 9, day) and t.amount_minor == amount
    ]


def test_statement_confirms_alerts_and_adds_what_they_missed(db: Session) -> None:
    feed(db, *ALERTS)
    assert len(txns(db)) == 5
    (nach,) = on(db, 5, 2_000_00)
    assert nach.needs_review  # identical alerts: the app can't tell yet

    statement, created = upload(db, ss.september())
    assert created
    assert len(txns(db)) == 14  # 5 from alerts + 9 rows no alert reported

    (tea,) = on(db, 2, 120_00)
    assert "Confirmed by your bank statement." in tea.explanation
    # The statement lists two separate NACH debits: both count, nothing left to ask.
    nachs = on(db, 5, 2_000_00)
    assert [(t.txn_type, t.needs_review) for t in nachs] == [("investment", False)] * 2
    # Debited and reversed the same day: failed, no money moved.
    assert {t.status for t in on(db, 10, 302_00)} == {"failed"}
    (card,) = on(db, 7, 1_500_00)
    assert card.counterparty == "Example Store"
    (cashback,) = on(db, 12, 39)
    assert (cashback.txn_type, cashback.category) == ("income", "Cashback & rewards")
    (interest,) = on(db, 25, 131_00)
    assert interest.category == "Interest"
    (fee,) = on(db, 28, 99_08)
    assert fee.category == "Bank charges"
    (transfer,) = on(db, 15, 10_000_00)
    assert transfer.needs_review  # a large transfer only the statement shows
    assert pipeline.STATEMENT_ONLY_NOTE in transfer.explanation

    totals = reports.summary(db, date(2026, 9, 1), date(2026, 9, 30))["totals"]
    assert totals["income"] == 50_000_00 + 131_00 + 39
    assert totals["investments"] == 4_000_00
    banks = next(b for b in networth(db)["buckets"] if b["id"] == "bank")["entries"]
    bank = next(e for e in banks if e["tracked"])
    assert bank["amount"] == statement.closing_minor

    detail = stm.detail(db, statement)
    assert detail["checks"]["balance_chain_ok"]
    rec = detail["reconciliation"]
    assert (rec["matched"], rec["statement_only"], rec["alerts_not_in_statement"]) == (5, 9, [])


def test_reuploads_and_overlapping_statements_never_double_count(db: Session) -> None:
    feed(db, *ALERTS)
    first, _ = upload(db, ss.september())
    count = len(txns(db))
    again, created = upload(db, ss.september())
    assert (again.id, created) == (first.id, False)

    before = ss.OPENING + sum(r.amount for r in ss.SEPTEMBER[:11])
    overlap = ss.statement_cells(
        ss.SEPTEMBER[11:],
        opening=before,
        start=ss.d(20),
        end=ss.d(30),
        generated="01 Oct 2026, 10:00",
    )
    second, created = upload(db, overlap)
    assert created
    assert len(txns(db)) == count

    intake_statements.delete_statement(db, second)
    pipeline.rebuild(db)
    assert len(txns(db)) == count
    intake_statements.delete_statement(db, first)
    pipeline.rebuild(db)
    assert len(txns(db)) == 5


def test_family_statement_is_analysed_but_never_counted_as_yours(db: Session) -> None:
    mother = Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"])
    db.add(mother)
    feed(
        db,
        s.imps_debit(
            "50000.00",
            "ASHA VERMA",
            "99990000123",
            "TSTB0000001",
            "800000000002",
            s.at("2026-09-04"),
        ),
    )
    mine = len(txns(db))
    rows = [
        ss.Row(ss.d(4), "Recd:IMPS/800000000002/ARJUNKUMARVERMA/EXBK/X1111/IMPS", 50_000_00),
        ss.Row(ss.d(6), "UPI/Fresh Sabji/SMPL/800000000050/UPI", -300_00, "UPI-9"),
        ss.Row(ss.d(9), "UPI/Corner Pharmacy/SMPL/800000000051/UPI", -1_200_00, "UPI-8"),
    ]
    cells = ss.statement_cells(
        rows,
        opening=1_000_00,
        start=ss.d(1),
        end=ss.d(30),
        account="9000002222",
        holder="Asha Verma",
    )
    sources = reports.coverage(db)["institutions"]
    statement, created = upload(db, cells, person=mother)
    assert created
    assert len(txns(db)) == mine
    assert reports.coverage(db)["institutions"] == sources  # their bank isn't your source

    detail = stm.detail(db, statement)
    assert not detail["is_own"]
    view = detail["family_view"]
    assert view["linked_to_you"] == 1
    assert view["spending"] == 1_500_00
    assert {c["category"] for c in view["by_category"]} == {"Groceries", "Healthcare"}
    assert detail["rows_detail"][0]["category"] == "With you"
    totals = reports.summary(db, date(2026, 9, 1), date(2026, 9, 30))["totals"]
    assert totals["expenses"] == 0

    # Her account can't then be uploaded as yours.
    with pytest.raises(intake_statements.StatementError):
        upload(db, cells)


def test_statement_api_round_trip(client: TestClient) -> None:
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    csrf = client.post("/api/auth/login", json=user).json()["csrf_token"]
    listing = client.get("/api/statements").json()
    me = next(p for p in listing["people"] if p["relationship"] == "self")
    body = {
        "person_id": me["id"],
        "file_name": "sep.pdf",
        "data": base64.b64encode(ss.to_pdf(ss.september())).decode(),
    }
    resp = client.post("/api/statements", json=body, headers={CSRF_HEADER: csrf})
    assert resp.status_code == 201, resp.text
    created = resp.json()
    assert created["created"]
    assert created["rows"] == len(ss.SEPTEMBER)
    assert created["account"] == "••1111"
    assert ss.ACCOUNT not in resp.text  # the full account number never leaves the server

    assert [i["id"] for i in client.get("/api/statements").json()["items"]] == [created["id"]]
    detail = client.get(f"/api/statements/{created['id']}").json()
    assert detail["reconciliation"]["statement_only"] == len(ss.SEPTEMBER)

    key = detail["rows_detail"][0]["key"]
    evidence = client.get(f"/api/transactions/{key}").json()["evidence"]
    assert evidence[0]["body"].startswith("Bank statement row")

    other = base64.b64encode(ss.to_pdf([[ss.Cell("Other Bank", 36, 60)]])).decode()
    resp = client.post("/api/statements", json=dict(body, data=other), headers={CSRF_HEADER: csrf})
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "unsupported"

    url = f"/api/statements/{created['id']}"
    assert client.delete(url, headers={CSRF_HEADER: csrf}).status_code == 204
    assert client.get("/api/statements").json()["items"] == []
    assert client.get("/api/transactions").json()["total"] == 0


def test_atm_cash_and_deposits_are_not_spending(db: Session) -> None:
    rows = [
        ss.Row(ss.d(4), "ATL/2222/600001/SOME CHOWK\nCITY040926/07:18", -10_000_00, "700000000070"),
        ss.Row(ss.d(5), "App:From Acct 9000001111 to RD 7000000985", -12_000_00),
        ss.Row(ss.d(20), "RD PREMAT PROCEEDS: 7000000985", 12_100_00),
    ]
    upload(db, ss.statement_cells(rows, opening=30_000_00, start=ss.d(1), end=ss.d(30)))
    totals = reports.summary(db, date(2026, 9, 1), date(2026, 9, 30))["totals"]
    assert totals["expenses"] == 0 and totals["income"] == 0
    assert totals["cash_withdrawn"] == 10_000_00
    assert totals["investments"] == 12_000_00 - 12_100_00
    (atm,) = on(db, 4, 10_000_00)
    assert atm.txn_type == "cash_withdrawal"


def test_type_only_rule_gets_a_category_and_never_captures_fees(db: Session) -> None:
    db.add(Rule(pattern="FIN NSE Clearing Lim", txn_type="investment"))  # saved without category
    rows = [
        ss.Row(ss.d(15), "NACH-MUT-DR-FIN NSE CLEARING LIM-\n100000001 01", -2_000_00, "NACHDR1"),
        ss.Row(ss.d(17), "CHRG: ECS RETURN ON 20260917 FIN NSE\nCLEARING LIM", -649_00),
    ]
    upload(db, ss.statement_cells(rows, opening=10_000_00, start=ss.d(1), end=ss.d(30)))
    (sip,) = on(db, 15, 2_000_00)
    assert (sip.txn_type, sip.category) == ("investment", "Mutual funds / SIP")
    (fee,) = on(db, 17, 649_00)
    assert (fee.txn_type, fee.category) == ("expense", "Bank charges")


@pytest.mark.parametrize(
    "alert",
    [
        # Same reference as the statement's Rs 120 Tea Stall row, but another amount...
        s.upi_debit("640.00", "Fresh Mart", "fresh@upi", "800000000003", s.at("2026-09-11")),
        # ...and as much money going the other way.
        s.upi_credit("120.00", "ASHA VERMA", "800000000003", s.at("2026-09-02")),
    ],
    ids=["other-amount", "other-direction"],
)
def test_a_shared_reference_alone_never_swallows_a_statement_row(
    db: Session, alert: EmailMessage
) -> None:
    feed(db, alert)
    statement, _ = upload(db, ss.september())

    assert len(txns(db)) == 15  # the alert, and all 14 rows the statement lists
    (tea,) = [t for t in on(db, 2, 120_00) if t.direction == "debit"]
    assert pipeline.STATEMENT_ONLY_NOTE in tea.explanation
    assert stm.detail(db, statement)["reconciliation"]["matched"] == 0


def test_a_transfer_the_bank_names_two_ways_is_counted_once(db: Session) -> None:
    # The alert says IMPS, the statement says "FT", and neither shares a reference: the same
    # account, amount and day make them one transfer.
    feed(
        db,
        s.imps_debit(
            "10000.00",
            "ASHA VERMA",
            "0099887766",
            "EXBK0000000",
            "800000000777",
            s.at("2026-09-15"),
        ),
    )
    upload(db, ss.september())
    (transfer,) = on(db, 15, 10_000_00)
    assert "Confirmed by your bank statement." in transfer.explanation
