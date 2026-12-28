"""Synthetic alert emails of a made-up bank, "Example Bank", in common Indian alert wording.

All names, numbers and amounts are invented.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from munshi.domain.parsed import EmailMessage

IST = ZoneInfo("Asia/Kolkata")
ACCT = "1111"
CARD_A = "2222"
CARD_B = "3333"
HOLDER = "ARJUN KUMAR VERMA"

SENDER = "alerts@examplebank.test"
NACH_SENDER = "autodebit@examplebank.test"
# The sender entry a user would have saved: (address, bank name, institution).
SAVED = ("@examplebank.test", "Example Bank", "example")

FOOTER = "\n\nNever share your OTP, PIN or password with anyone."


def at(day: str, hm: str = "10:00") -> datetime:
    return datetime.strptime(f"{day} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=IST)


def msg(sender: str, subject: str, body: str, received: datetime) -> EmailMessage:
    return EmailMessage(sender, subject, body, received)


def upi_debit(amount: str, payee: str, vpa: str, ref: str, received: datetime) -> EmailMessage:
    d = received.strftime("%d-%b-%y")
    body = (
        f"Dear Customer,\n\nINR {amount} has been debited from your account XX{ACCT} towards "
        f"{payee} on {d}.\nUPI ID: {vpa}\nUPI Reference Number: {ref}" + FOOTER
    )
    return msg(SENDER, f"Payment of INR {amount} successful", body, received)


def upi_credit(amount: str, sender: str, ref: str, received: datetime) -> EmailMessage:
    d = received.strftime("%d-%b-%y")
    body = (
        f"Dear Customer,\n\nINR {amount} has been credited to your account XX{ACCT} by UPI.\n"
        f"Date: {d}\nSender: {sender}\nUPI Reference Number (RRN): {ref}" + FOOTER
    )
    return msg(SENDER, f"UPI credit of INR {amount}", body, received)


def upi_failed(
    amount: str, receiver: str, ref: str, received: datetime, variant: str = "a"
) -> EmailMessage:
    d = received.strftime("%d-%b-%y")
    lead = (
        "Your UPI payment failed."
        if variant == "a"
        else "Your UPI transaction could not be completed."
    )
    body = (
        f"Dear Customer,\n\n{lead}\nDate: {d}\nAmount: ₹{amount}\nAccount: XX{ACCT}\n"
        f"Receiver: {receiver}\nUPI Reference Number (RRN): {ref}\nThe amount has been credited "
        "back to your account." + FOOTER
    )
    return msg(SENDER, "UPI payment could not be processed", body, received)


def generic_success(amount: str, txn_id: str, received: datetime) -> EmailMessage:
    body = (
        f"Hello {HOLDER},\n\nYour transaction of ₹ {amount} has been processed successfully.\n"
        f"Transaction ID: {txn_id}\nStatus: SUCCESS"
    )
    return msg(SENDER, "Transaction Successful", body, received)


def nach(amount: str, beneficiary: str, umrn: str, received: datetime) -> EmailMessage:
    d = received.strftime("%d/%m/%Y")
    body = (
        f"Dear Customer,\n\nYour account XXXXXXXX{ACCT} has been debited towards a NACH/ECS auto "
        f"debit.\nBeneficiary: {beneficiary}\nUMRN: {umrn}\nAmount: Rs.{amount}\n"
        f"Transaction date: {d}" + FOOTER
    )
    return msg(NACH_SENDER, "Auto debit advice", body, received)


def card_online(
    amount: str, merchant: str, card: str, ref: str, balance: str, received: datetime
) -> EmailMessage:
    ts = received.strftime("%d/%m/%Y %H:%M:%S")
    body = (
        f"Dear Customer,\n\nYour Debit Card XX{card} was used for a transaction of Rs.{amount} at "
        f"{merchant} on {ts} from account XX{ACCT}.\nTransaction reference number {ref}. "
        f"Available balance is Rs.{balance}." + FOOTER
    )
    return msg(SENDER, "Card transaction successful", body, received)


def card_recurring(
    amount: str, merchant: str, card: str, ref: str, balance: str, received: datetime
) -> EmailMessage:
    ts = received.strftime("%d/%m/%Y %H:%M:%S")
    body = (
        f"Dear Customer,\n\nRs.{amount} was debited on {ts} from your Debit Card XX{card} under a "
        f"standing instruction to {merchant}. It was processed without OTP.\n"
        f"Transaction reference number {ref}. Available balance is Rs.{balance}."
    )
    return msg(SENDER, "Recurring card payment", body, received)


def atm(amount: str, card: str, ref: str, balance: str, received: datetime) -> EmailMessage:
    ts = received.strftime("%d/%m/%Y %H:%M:%S")
    body = (
        f"Dear Customer,\n\nRs.{amount} was withdrawn in cash using your Debit Card XX{card} at "
        f"ATMX0001 ATM on {ts}. Account XX{ACCT} has been debited.\nTransaction reference number "
        f"{ref}. Available balance is Rs.{balance}." + FOOTER
    )
    return msg(SENDER, "Cash withdrawal", body, received)


def card_credit(amount: str, rrn: str, received: datetime) -> EmailMessage:
    body = (
        f"Dear Customer,\n\nRs. {amount} has been credited to your account XXXXXX{ACCT} against a "
        f"recent Debit Card transaction, RRN {rrn}." + FOOTER
    )
    return msg(SENDER, "About your recent transaction", body, received)


def upi_reversal(amount: str, original_ref: str, received: datetime) -> EmailMessage:
    body = (
        f"Dear Customer,\n\nRs. {amount} is credited to your account XXXXXX{ACCT} for reversal of "
        f"UPI transaction {original_ref}." + FOOTER
    )
    return msg(SENDER, "About your recent UPI transaction", body, received)


def neft_credit(amount: str, sender: str, utr: str, received: datetime) -> EmailMessage:
    ts = received.strftime("%d-%b-%Y %H:%M:%S").upper()
    body = (
        f"Dear Customer,\n\nRs. {amount} has been credited to your a/c XX{ACCT} on {ts} via NEFT "
        f"from {sender}.\nUTR: {utr}\nSender IFSC: ABCD0123456" + FOOTER
    )
    return msg(SENDER, "Payment received", body, received)


def imps_debit(
    amount: str, name: str, account: str, ifsc: str, ref: str, received: datetime
) -> EmailMessage:
    d = received.strftime("%d-%b-%Y")
    body = (
        f"Dear {HOLDER},\n\nYour account XX{ACCT} is debited for Rs. {amount} on {d} towards "
        f"IMPS.\nBeneficiary Name: {name}\nBeneficiary Account No: {account}\n"
        f"Beneficiary IFSC: {ifsc}\nIMPS Reference No: {ref}" + FOOTER
    )
    return msg(SENDER, "IMPS debit successful", body, received)


def imps_credit(amount: str, name: str, ref: str, received: datetime) -> EmailMessage:
    d = received.strftime("%d-%b-%Y")
    body = (
        f"Dear ARJUN KUMAR,\n\nYour account XX{ACCT} is credited by Rs. {amount} on {d} for an "
        f"IMPS transaction.\nSender Name: {name}\nIMPS Reference No: {ref}" + FOOTER
    )
    return msg(SENDER, "IMPS credit", body, received)


def recharge(amount: str, provider: str, received: datetime) -> EmailMessage:
    body = (
        "Hello ARJUN,\n\nYour prepaid mobile recharge was successful.\nMobile no: 9000000000\n"
        f"Service provider: {provider}\nRecharge amount: ₹{amount}\nPack validity: 28 days\n"
        f"Paid on: {received.strftime('%d %B %Y')}"
    )
    return msg(SENDER, "Prepaid mobile recharge successful", body, received)


def weekly_balance(balance: str, received: datetime) -> EmailMessage:
    d = received.strftime("%d-%b-%Y").upper()
    body = (
        f"Dear {HOLDER},\n\nThe balance in your account XXXX{ACCT} as on {d} is\n\n"
        f"Available Balance: INR {balance}"
    )
    return msg(SENDER, "Account balance - weekly", body, received)
