"""Bank SMS alerts in several common wordings (banks, names and numbers all made up)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from munshi.domain.timeutil import IST
from munshi.ingest import sms

AT = datetime(2026, 10, 15, 10, 15, tzinfo=IST)


def txn(sender: str, body: str) -> sms.ParsedTxn:
    result = sms.parse(sender, body, AT)
    assert result.kind == "transaction", (result.kind, result.detail)
    assert result.txn is not None
    return result.txn


@pytest.mark.parametrize(
    ("sender", "body", "inst", "direction", "amount", "acct", "ref", "name", "vpa", "rail"),
    [
        (
            "VM-EXMPBK",
            "Sent Rs.250.00 From Example Bank A/C *1234 To ZOMATO On 15/10/26 Ref 612345678901 "
            "Not you? Block UPI from the app.",
            "example",
            "debit",
            250_00,
            "1234",
            "612345678901",
            "ZOMATO",
            None,
            "upi",
        ),
        (
            "AD-EXMPBK-S",
            "Credit Alert! Rs.500.00 credited to Example Bank A/c XX1234 on 15-10-26 from VPA "
            "rahul.k@okexample (UPI 612345678902)",
            "example",
            "credit",
            500_00,
            "1234",
            "612345678902",
            None,
            "rahul.k@okexample",
            "upi",
        ),
        (
            "JD-SMPUPI",
            "Dear UPI user A/C X5678 debited by 250.0 on date 15Oct26 trf to SWIGGY Refno "
            "612345678903. If not you, report it.",
            "smp",
            "debit",
            250_00,
            "5678",
            "612345678903",
            "SWIGGY",
            None,
            "upi",
        ),
        (
            "BZ-SMPINB",
            "Dear Sample Bank user, your A/c X5678-credited by Rs.1500 on 15Oct26 transfer from "
            "MEGHA NAIR Ref No 612345678904 -Sample Bank",
            "smp",
            "credit",
            1500_00,
            "5678",
            "612345678904",
            "MEGHA NAIR",
            None,
            "ft",
        ),
        (
            "VK-DEMOBK",
            "Demo Bank Acct XX123 debited for Rs 1,250.00 on 15-Oct-26; AMAZON PAY credited. "
            "UPI:612345678905. Call us to dispute it.",
            "demo",
            "debit",
            1250_00,
            "123",
            "612345678905",
            "AMAZON PAY",
            None,
            "upi",
        ),
        (
            "AX-MOCKBK-T",
            "INR 250.00 debited A/c no. XX4321 15-10-26, 10:15:30 UPI/P2M/612345678906/BLINKIT "
            "Not you? Report it - Mock Bank",
            "mock",
            "debit",
            250_00,
            "4321",
            "612345678906",
            "BLINKIT",
            None,
            "upi",
        ),
        (
            "JM-EXAMPL",
            "Sent Rs.799.00 from Example Bank AC X9876 to netflix@upi on 15-10-26.UPI Ref "
            "612345678907. Not you, https://examplebank.test/fraud",
            "example",
            "debit",
            799_00,
            "9876",
            "612345678907",
            None,
            "netflix@upi",
            "upi",
        ),
        (
            "JM-EXAMPL-S",
            "Received Rs.2,000.00 in your Example Bank AC X9876 from priya@okexample on 15-10-26."
            "UPI Ref:612345678908.",
            "example",
            "credit",
            2000_00,
            "9876",
            "612345678908",
            None,
            "priya@okexample",
            "upi",
        ),
        (
            "VM-EXAMPL",
            "Rs.1,40,000.00 credited to A/c XX9876 on 31-10-26 by NEFT from ACME SOFTWARE "
            "PVT LTD. Avl Bal Rs.1,50,000.00",
            "example",
            "credit",
            140000_00,
            "9876",
            None,
            "ACME SOFTWARE PVT LTD",
            None,
            "neft",
        ),
        (
            "VM-TSTBSM",
            "Your a/c no. XXXXXXXX1122 is debited for Rs.300.00 on 15-10-2026 and credited to a/c "
            "no. XXXXXXXX3344 (UPI Ref no 612345678909). Bal Rs 4,000.00 -Test Bank",
            "tstb",
            "debit",
            300_00,
            "1122",
            "612345678909",
            None,
            None,
            "upi",
        ),
        (
            "BW-TRIALB",
            "Your A/C XXXXX6655 has been debited with INR 4,000.00 on 15/10/2026 towards NACH "
            "FIN NSE CLEARING. Avl Bal INR 10,000.00 - Trial Bank",
            "tria",
            "debit",
            4000_00,
            "6655",
            None,
            "NACH FIN NSE CLEARING",
            None,
            "nach",
        ),
        (
            "VM-DEMBNK",
            "INR 2,000.00 withdrawn at ATM MAINROAD from A/c XX7788 on 15-OCT-26. Avl Bal INR "
            "8,000.00",
            "dem",
            "debit",
            2000_00,
            "7788",
            None,
            None,
            None,
            "atm",  # an ATM is not a payee
        ),
    ],
)
def test_bank_alerts(
    sender: str,
    body: str,
    inst: str,
    direction: str,
    amount: int,
    acct: str,
    ref: str | None,
    name: str | None,
    vpa: str | None,
    rail: str,
) -> None:
    t = txn(sender, body)
    assert (t.institution, t.direction, t.amount_minor) == (inst, direction, amount)
    assert t.account_hint == acct
    assert t.reference == ref
    assert t.counterparty_name == name
    assert t.counterparty_vpa == vpa
    assert t.rail == rail
    assert t.occurred_at == AT and t.time_known
    assert t.status == "success"


def test_card_spend_uses_card_and_ignores_the_limit() -> None:
    t = txn(
        "VM-EXMPBK",
        "Rs.1,299.00 spent on Example Bank Card x4455 at AMAZON on 2026-10-15:10:15:30 "
        "Avl Lmt: Rs 50,000.00 Not you? Call us",
    )
    assert (t.amount_minor, t.card_last4, t.account_hint) == (1299_00, "4455", None)
    assert t.counterparty_name == "AMAZON"
    assert t.rail == "card"
    assert t.balance_after_minor is None  # a card limit is not a balance


def test_balance_is_read_and_not_mistaken_for_the_amount() -> None:
    t = txn(
        "VM-EXAMPL",
        "Rs.500.00 debited from A/c XX9876 on 15-10-26 to VPA shop@upi. Avl Bal Rs.9,500.25",
    )
    assert t.amount_minor == 500_00
    assert t.balance_after_minor == 9500_25


def test_failed_payment() -> None:
    t = txn("VM-EXMPBK", "UPI txn of Rs 250.00 from A/c XX1234 to ZOMATO failed. Ref 612345678910")
    assert t.status == "failed"


@pytest.mark.parametrize(
    "body",
    [
        "123456 is your OTP for txn of Rs.2,000.00 at AMAZON on Example Bank Card x4455. Do not share.",
        "Use OTP 4321 to authenticate Rs 500 payment from A/c XX1234. Never share it with anyone.",
    ],
)
def test_otps_are_ignored(body: str) -> None:
    assert sms.is_otp(body)
    assert sms.parse("VM-EXMPBK", body, AT).kind == "ignored"


@pytest.mark.parametrize(
    "body",
    [
        "RAHUL has requested money of Rs.500 from you on Google Pay. On approving, your A/c XX1234 will be debited.",
        "Your A/c XX1234 will be debited Rs 4,000 on 05-Nov-26 towards NACH mandate.",
        "Total amount due Rs 12,500 on your Card x4455 is due on 20-Oct-26.",
        "Get a pre-approved personal loan of Rs 5,00,000 credited instantly! Apply now.",
        "Your statement for Card x4455 has been generated. Total amount due Rs 3,000.",
    ],
)
def test_requests_dues_and_offers_are_not_transactions(body: str) -> None:
    assert sms.parse("VM-EXMPBK", body, AT).kind == "ignored"


@pytest.mark.parametrize(
    ("sender", "expected"),
    [
        ("VM-EXMPBK", "example"),  # short for the bank you added
        ("AD-SMPUPI-S", None),  # nothing says it is a bank
        ("JD-EXAMPL-T", "example"),
        ("BP-SMPLBK", "smpl"),
        ("VM-NEWBNK", "new"),  # an unknown bank keeps its own short code
        ("VM-SWIGGY", None),  # a shop is not a bank
        ("+919876543210", None),  # a phone number is never trusted as a bank
        ("EXMPBK", "example"),  # iPhone shows your banks' headers without the prefix
    ],
)
def test_senders(sender: str, expected: str | None) -> None:
    assert sms.institution_for(sender) == expected


def test_a_masked_account_marks_an_unknown_sender_as_a_bank() -> None:
    body = "Dear user A/C X5678 debited by 250.0 on 15Oct26 trf to SWIGGY Refno 612345678903"
    assert sms.institution_for("JD-SMPUPI", body) == "smp"
    assert sms.institution_for("JD-SMPUPI", "Your order of Rs 250 is on the way") is None


def test_personal_numbers_are_ignored_even_if_they_look_like_alerts() -> None:
    body = "Rs.5,000.00 credited to your A/c XX1234. UPI Ref 612345678911"
    assert sms.parse("+919876543210", body, AT).kind == "ignored"


@pytest.mark.parametrize(
    ("sender", "expected"),
    [("EXMPBK", "example"), ("exampl", "example"), ("NEWBNK", None), ("987654", None)],
)
def test_headers_without_prefix_only_for_known_banks(sender: str, expected: str | None) -> None:
    assert sms.institution_for(sender, "Bank alert") == expected


def test_bank_recharge_confirmation_is_a_debit() -> None:
    body = "Hi ARJUN, prepaid mobile recharge of Rs. 299  was successful! To learn more about your plan and its benefits, log into the Example Bank app. T&C"
    t = txn("JM-EXAMPL", body)
    assert (t.direction, t.amount_minor, t.rail, t.counterparty_name) == (
        "debit",
        299_00,
        "billpay",
        "Mobile recharge",
    )
    expiring = "Your prepaid recharge plan of Rs. 489 will expire soon. Recharge now in the Example Bank app."
    assert sms.parse("JM-EXAMPL", expiring, AT).kind == "ignored"


def _shared_cases() -> list[tuple[str, str, str]]:
    path = Path(__file__).parents[3] / "android/app/src/test/resources/sms_cases.tsv"
    rows = [ln.split("\t", 2) for ln in path.read_text(encoding="utf-8").splitlines()]
    return [(r[0], r[1], r[2]) for r in rows if len(r) == 3 and not r[0].startswith("#")]


@pytest.mark.parametrize(("expect", "sender", "body"), _shared_cases())
def test_the_phone_and_the_server_agree_on_the_shared_sms_cases(
    expect: str, sender: str, body: str
) -> None:
    """The phone app's filter (SmsFilterTest) runs the same list: what it sends, the server
    accepts, and what it holds back as a password or a non-bank sender the server refuses too."""
    if expect == "send":
        assert sms.institution_for(sender, body) is not None and not sms.is_otp(body)
    elif expect == "otp":
        assert sms.is_otp(body)
    elif expect == "sender":
        assert sms.institution_for(sender, body) is None
