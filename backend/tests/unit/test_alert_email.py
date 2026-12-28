"""The generic alert reader: what it takes from each kind of mail a bank sends, on made-up
mails. No bank's wording is special-cased; these are the shapes alerts commonly take."""

from __future__ import annotations

from typing import Any

import bank_samples as s
import pytest

from munshi.domain.parsed import EmailMessage, ParseResult
from munshi.ingest import alert_email
from munshi.ingest.csv_statement import describe

WHEN = s.at("2026-09-05", "13:27")


def read(m: EmailMessage) -> ParseResult:
    return alert_email.parse(m, "example")


def fields(m: EmailMessage, *names: str) -> tuple[Any, ...]:
    result = read(m)
    assert result.txn is not None, result.detail
    return tuple(getattr(result.txn, name) for name in names)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            s.upi_debit("120.00", "Tea Stall", "tea@upi", "800000000003", WHEN),
            ("debit", 120_00, "success", "upi", "800000000003", "Tea Stall"),
        ),
        (
            s.upi_credit("2500.00", "ASHA VERMA", "800000000006", WHEN),
            ("credit", 2500_00, "success", "upi", "800000000006", "ASHA VERMA"),
        ),
        (
            s.upi_failed("410.00", "Book Shop", "800000000040", WHEN),
            ("debit", 410_00, "failed", "upi", "800000000040", "Book Shop"),
        ),
        (
            s.nach("2000.00", "FIN NSE Clearing Limited", "EXBK0000000000000001", WHEN),
            ("debit", 2000_00, "success", "nach", None, "FIN NSE Clearing Limited"),
        ),
        (
            s.atm("3000.00", s.CARD_B, "700000000004", "6,000.00", WHEN),
            ("debit", 3000_00, "success", "atm", "700000000004", "ATM cash withdrawal"),
        ),
        (
            s.upi_reversal("302.00", "800000000030", WHEN),
            ("credit", 302_00, "success", "upi", "reversal:800000000030", None),
        ),
        (
            s.recharge("39", "Jio Prepaid", WHEN),
            ("debit", 39_00, "success", "billpay", None, "Jio Prepaid recharge"),
        ),
    ],
    ids=["upi-out", "upi-in", "upi-failed", "auto-debit", "atm", "reversal", "recharge"],
)
def test_what_is_read_from_an_alert(message: EmailMessage, expected: tuple[Any, ...]) -> None:
    names = ("direction", "amount_minor", "status", "rail", "reference", "counterparty_name")
    assert fields(message, *names) == expected


def test_a_card_payment_keeps_the_card_and_the_time_printed() -> None:
    m = s.card_online("1500.00", "Example Store", s.CARD_A, "700000000001", "10,000.00", WHEN)
    assert fields(m, "rail", "card_last4", "occurred_at", "time_known") == (
        "card",
        s.CARD_A,
        WHEN,
        True,
    )


def test_a_transfer_names_the_account_it_went_to() -> None:
    m = s.imps_debit("10000.00", "ASHA VERMA", "0099887766", "EXBK0000000", "800000000009", WHEN)
    assert fields(m, "rail", "reference", "counterparty_account", "counterparty_ifsc") == (
        "imps",
        "800000000009",
        "0099887766",
        "EXBK0000000",
    )


def test_a_receipt_that_names_no_direction_is_left_for_the_user() -> None:
    m = s.generic_success("75.00", "900000000001", WHEN)
    assert fields(m, "template", "direction") == ("mail.generic_success", "unknown")


def test_a_weekly_balance_is_a_checkpoint_not_a_payment() -> None:
    result = read(s.weekly_balance("52,400.00", WHEN))
    assert result.txn is None and result.balance is not None
    assert result.balance.balance_minor == 52_400_00


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Your OTP", "482910 is the OTP for your payment of Rs.500.00 from a/c XX1111."),
        ("Festive offer", "Get up to Rs.5,000 cashback when you spend with us this week."),
        ("Statement ready", "Your monthly statement is attached."),
    ],
)
def test_mail_that_moved_no_money_is_not_counted(subject: str, body: str) -> None:
    result = read(s.msg(s.SENDER, subject, body, WHEN))
    assert result.txn is None and result.balance is None


@pytest.mark.parametrize(
    ("description", "rail", "name"),
    [
        ("NACH-MUT-DR-EXAMPLE FUNDS 100000001 01", "nach", "EXAMPLE FUNDS"),
        ("POS/2222/Example Store/MUMBAI070926/13:27", "card", "Example Store"),
        ("MB:SENT FT ASHA 0099887766", "ft", "ASHA"),
        ("BD/260000000001/JIO PREPAID", "billpay", "JIO PREPAID"),
        ("CHRG: DCC FEE FOR 2222", "other", "Bank charges: DCC FEE FOR 2222"),
        ("App:From Acct 9000001111 to RD 7000000985", "deposit", "Recurring deposit ••0985"),
        ("FD PREMAT PROCEEDS: 7000000985", "deposit", "Fixed deposit ••0985"),
    ],
)
def test_common_statement_narrations(description: str, rail: str, name: str) -> None:
    out = describe(description, None)
    assert (out["rail"], out["counterparty_name"]) == (rail, name)
