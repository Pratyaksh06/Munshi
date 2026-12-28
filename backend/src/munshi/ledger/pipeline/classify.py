"""Deciding what each transaction is: type, category, person, and what to ask the user."""

from __future__ import annotations

import re
from datetime import timedelta

from munshi.domain.text import normalize_name
from munshi.ledger import categories as cat
from munshi.ledger import manual
from munshi.ledger.pipeline.common import _display, _review
from munshi.ledger.pipeline.context import _Context, _Group
from munshi.platform.models import Observation, Txn
from munshi.sources import registry

# A small UPI credit from a merchant counts as a refund only if you paid them within this window.
REFUND_LOOKBACK = timedelta(days=60)


def _classify(txn: Txn, group: _Group, ctx: _Context, original: Txn | None) -> None:
    o = group.primary
    why = txn.explanation
    text = " ".join(filter(None, [o.counterparty_name, o.counterparty_vpa]))
    amount = txn.amount_minor

    if txn.status == "failed":
        txn.txn_type = "failed"
        why.append("The bank reported this payment as failed and refunded; no money moved.")
        return

    if o.template == manual.TEMPLATE:
        _classify_manual(txn, o, ctx)
        return

    if o.original_reference:
        txn.txn_type = "refund"
        if original is not None and original.status == "failed":
            txn.txn_type, txn.status = "failed", "failed"
            why.append(
                "Your bank statement shows this payment debited and reversed: it failed, and no "
                "money moved."
            )
            return
        if original is not None:
            txn.linked_key = original.key
            txn.category = original.category if original.txn_type == "expense" else "Uncategorized"
            txn.person_id = original.person_id
            txn.counterparty = txn.counterparty or original.counterparty
            why.append(
                "Reversal of an earlier payment (matched by its reference number); "
                "it reduces that spending instead of counting as income."
            )
        else:
            txn.category = "Uncategorized"
            why.append("A reversal/refund whose original payment isn't in the data yet.")
        return

    if o.extra.get("refund"):
        txn.txn_type = "refund"
        txn.category = cat.keyword_category(text) or "Uncategorized"
        why.append("Card refund from a merchant: it reduces that spending, not income.")
        return

    if o.rail == "atm":
        txn.txn_type = "cash_withdrawal"
        why.append(
            "ATM withdrawal: money moved to cash. Not counted as spending, because what "
            "the cash is spent on isn't visible."
        )
        return

    if txn.direction == "unknown":
        txn.txn_type = "unclassified"
        confirmation = registry.confirmation_for(o.template)
        why.append(
            (confirmation and confirmation.unknown_direction_note)
            or "This alert doesn't say whether money came in or went out."
        )
        _review(txn, "Direction unknown: was this money in or out, or a duplicate alert?")
        return

    if o.extra.get("kind") == "charge":
        # A fee row mentions what it was charged for ("ECS RETURN ... FIN NSE CLEARING"): it is
        # a bank charge, whatever rules match the mentioned payee.
        txn.txn_type, txn.category = "expense", "Bank charges"
        why.append("A charge the bank deducted.")
        return

    for rule in ctx.rules:
        if rule.pattern.lower() in text.lower() and rule.direction in (None, txn.direction):
            txn.txn_type = rule.txn_type or txn.txn_type
            txn.category = rule.category or _default_category(txn.txn_type, text)
            txn.person_id = rule.person_id
            txn.purpose = rule.purpose
            why.append(f'Your rule: counterparty contains "{rule.pattern}".')
            if txn.txn_type in ("family", "loan") and not txn.purpose:
                txn.purpose = "unclassified"
            return

    own = ctx.own_account_for(o.counterparty_account, o.counterparty_ifsc, o.currency)
    self_names = {
        n for n in (normalize_name(x) for x in [ctx.me.name, *ctx.me.bank_names]) if len(n) >= 6
    }
    name = normalize_name(o.counterparty_name or "")
    # Banks cut names short ("Arjun Kumar" for "Arjun Kumar Rao").
    is_self_name = name in self_names or (
        len(name) >= 10
        and len((o.counterparty_name or "").split()) >= 2
        and any(k.startswith(name) for k in self_names)
    )
    if own is not None and own.kind == "loan" and txn.direction == "debit":
        txn.txn_type, txn.category = "loan_repayment", "Loan repayment"
        why.append(
            f"Paid into your loan account ({own.label}): it reduces what you owe, so it is "
            "neither spending nor a transfer to money you still hold."
        )
        return
    if own is not None or is_self_name:
        txn.txn_type = "transfer_own"
        if own is None and o.counterparty_account and o.counterparty_ifsc:
            ctx._create_own_account(
                _institution_from_ifsc(o.counterparty_ifsc),
                o.counterparty_account[-4:],
                number=o.counterparty_account,
                ifsc=o.counterparty_ifsc,
                tracked=False,
                currency=o.currency,
            )
        why.append(
            "Sent to/received from an account in your own name: a transfer, not spending or income."
        )
        return

    person, maybe = ctx.person_for(o)
    if person is not None and person.relationship == cat.CONTACT_RELATIONSHIP:
        txn.txn_type = "loan"
        txn.person_id = person.id
        txn.purpose = "unclassified"
        why.append(f"{person.name} is someone you track loans with.")
        hint = (
            "you lent more / you repaid"
            if txn.direction == "debit"
            else "they repaid / you borrowed"
        )
        _review(txn, f"Is this part of a loan with {person.name}? ({hint})")
        return
    if person is not None and person.relationship != "self":
        txn.txn_type = "family"
        txn.person_id = person.id
        txn.purpose = "unclassified"
        rel = person.relationship
        why.append(f"Counterparty matches {person.name} ({rel}).")
        if person.suggested:
            why.append(
                "This family member was suggested from your payee nickname and isn't confirmed yet."
            )
        _review(
            txn,
            f"Why did this money move {'to' if txn.direction == 'debit' else 'from'} "
            f"{person.name}? (savings, loan, household, gift…)",
        )
        return

    if o.rail == "deposit":
        txn.txn_type = "investment"
        txn.category = "Fixed & recurring deposits"
        why.append(
            "Money into (or back from) your own recurring/fixed deposit: savings, not spending "
            "or income."
        )
        return

    if o.rail == "nach" and cat.INVESTMENT_PATTERN.search(text):
        txn.txn_type = "investment"
        txn.category = "Mutual funds / SIP"
        why.append(
            "Auto-debit (NACH) to a clearing house used for mutual-fund SIPs: an "
            "investment, not spending."
        )
        return

    if txn.direction == "debit" and cat.LOAN_PATTERN.search(text):
        txn.txn_type = "loan_repayment"
        txn.category = "Loan repayment"
        why.append("Payment towards a loan: reduces what you owe, not spending.")
        return

    lesson = ctx.lesson_for(o)
    if lesson is not None:
        txn.txn_type, txn.category = lesson.txn_type, lesson.category
        where = f' under "{lesson.category}"' if lesson.category else ""
        why.append(
            f"Learned from your own answers: you filed {lesson.votes} of {lesson.of} payments "
            f"{'to' if txn.direction == 'debit' else 'from'} {_display(o.counterparty_name)} as "
            f"{cat.TXN_TYPES[lesson.txn_type].lower()}{where}."
        )
        return

    if txn.direction == "credit":
        _classify_credit(txn, o, text, amount, ctx)
    else:
        _classify_debit(txn, o, text, amount, ctx)
    if maybe is not None and not txn.needs_review:
        why.append(
            f'The payee name "{_display(o.counterparty_name)}" starts like {maybe.name}\'s, '
            "but not on a whole word, so it wasn't counted as family money."
        )
        _review(txn, f"Is {_display(o.counterparty_name)} the same person as {maybe.name}?")


def _classify_manual(txn: Txn, o: Observation, ctx: _Context) -> None:
    """An entry the user added: it is what they said it is."""
    e = o.extra
    txn.txn_type = e.get("txn_type") or "expense"
    txn.category = e.get("category")
    txn.note = e.get("note")
    txn.knowledge = "user_confirmed"
    if o.rail == manual.ON_BEHALF:
        person = ctx._person(int(e["person_id"])) if e.get("person_id") is not None else None
        txn.person_id = person.id if person else None
        name = person.name if person else "someone"
        txn.explanation.append(
            f"Added by you: {name} paid this for you, so you owe {name} until you pay them "
            "back. Your repayment to them is then a loan repayment, not a second expense."
        )
    else:
        txn.explanation.append(
            "Added by you: paid in cash. It comes out of the cash you withdrew, so it counts "
            "as spending once."
        )


def _looks_like_refund(ctx: _Context, o: Observation, text: str) -> bool:
    """A merchant-keyword credit is a refund if the user paid that counterparty in the
    REFUND_LOOKBACK before it, or if the sender is plainly a business ("MEESHO TECHNOL...").
    A person whose name merely contains a shop word ("Coffee House") is not."""
    if cat.COMPANY_PATTERN.search(text) or _BUSINESS_HINT.search(text):
        return True
    days = ctx.debits_to.get(normalize_name(o.counterparty_name or ""), [])
    return any(timedelta(0) <= o.occurred_at - d <= REFUND_LOOKBACK for d in days)


# Business words banks often cut short ("TECHNOL" for Technologies), beyond COMPANY_PATTERN.
_BUSINESS_HINT = re.compile(r"\b(?:technol\w*|retail\w*|commerce|e-?com\w*|pvt\w*)", re.I)


def _classify_credit(txn: Txn, o: Observation, text: str, amount: int, ctx: _Context) -> None:
    why = txn.explanation
    limits = ctx.thresholds
    if cat.INTEREST_PATTERN.search(text):
        txn.txn_type, txn.category = "income", "Interest"
        why.append("Interest credit.")
        return
    if o.extra.get("kind") == "cashback":
        txn.txn_type, txn.category = "income", "Cashback & rewards"
        why.append("Cashback credited by the bank.")
        return
    merchant_category = cat.keyword_category(text)
    if (
        o.rail == "upi"
        and merchant_category
        and amount < limits.review(o.currency)
        and _looks_like_refund(ctx, o, text)
    ):
        txn.txn_type, txn.category = "refund", merchant_category
        why.append(
            f"Money back from a merchant ({merchant_category}): treated as a refund that "
            "reduces that spending, not as income."
        )
        return
    company = cat.COMPANY_PATTERN.search(text) is not None
    if (
        o.rail in ("imps", "neft", "rtgs")
        and company
        and merchant_category
        and amount < limits.salary_min(o.currency)
    ):
        # Online shops send refunds by bank transfer ("MYNTRA DESIGNS PRIVATE LIMITED", IMPS).
        txn.txn_type, txn.category = "refund", merchant_category
        why.append(
            f"Bank transfer from a shop ({merchant_category}): treated as a refund that "
            "reduces that spending, not as income. Correct it if it was something else."
        )
        return
    if o.rail in ("imps", "neft", "rtgs") and company:
        txn.txn_type = "income"
        if amount >= limits.salary_min(o.currency):
            txn.category = "Salary"
            why.append("Inferred as salary: a bank transfer from a company. Correct it if not.")
        else:
            txn.category = "Other income"
            why.append("Bank transfer from a company.")
        return
    if amount >= limits.review(o.currency):
        txn.txn_type = "unclassified"
        why.append(
            "Large amount received from a person: could be income, a gift, a loan, or "
            "your own money coming back."
        )
        _review(txn, f"What is this money from {_display(o.counterparty_name) or 'this sender'}?")
        return
    txn.txn_type, txn.category = "income", "Received from people"
    why.append("Small amount received from a person.")


def _classify_debit(txn: Txn, o: Observation, text: str, amount: int, ctx: _Context) -> None:
    why = txn.explanation
    review_minor = ctx.thresholds.review(o.currency)
    if o.rail == "billpay":
        txn.txn_type, txn.category = "expense", "Mobile & internet"
        why.append(f"Mobile recharge paid from the {o.institution.title()} app.")
        return
    category = cat.keyword_category(text)
    if category:
        txn.txn_type, txn.category = "expense", category
        why.append(f'Merchant name suggests "{category}".')
        if o.extra.get("recurring"):
            why.append("Recurring card payment (standing instruction).")
        return
    if o.rail in ("imps", "neft", "rtgs", "ft", "internal") or (
        o.rail == "upi" and amount >= review_minor
    ):
        if amount >= review_minor:
            txn.txn_type = "unclassified"
            why.append(
                "Large transfer to a person or account the app doesn't know: kept out of "
                "spending until you say what it was."
            )
            _review(
                txn, f"What was this transfer to {_display(o.counterparty_name) or 'this payee'}?"
            )
            return
        txn.txn_type, txn.category = "expense", "Payments to people"
        why.append("Small transfer to a person.")
        return
    if cat.looks_like_person(o.counterparty_name):
        txn.txn_type, txn.category = "expense", "Payments to people"
        why.append(
            "The payee's name reads like a private person, so it is filed under payments to "
            "people. Change it if this was a shop."
        )
        return
    txn.txn_type, txn.category = "expense", "Uncategorized"
    why.append("Payment to a merchant or person the app has no category for yet.")


def _institution_from_ifsc(ifsc: str) -> str:
    return registry.bank_for_ifsc(ifsc)


def _apply_decisions(txn: Txn, decisions: dict[str, str | None]) -> None:
    if not decisions:
        return
    changed = False
    new_type = decisions.get("txn_type")
    if new_type:
        txn.txn_type = new_type
        changed = True
    if "category" in decisions:
        txn.category = decisions["category"]
        changed = True
    if "person_id" in decisions:
        value = decisions["person_id"]
        txn.person_id = int(value) if value else None
        changed = True
    if "purpose" in decisions:
        txn.purpose = decisions["purpose"]
        changed = True
    if "note" in decisions:
        txn.note = decisions["note"]
    if decisions.get("counterparty"):
        # The user named who this was (e.g. a card refund the bank sent without the shop's name).
        txn.counterparty = decisions["counterparty"]
        changed = True
    if decisions.get("void"):
        txn.status = "void"
        txn.explanation.append("You marked this as a duplicate / not a real transaction.")
        changed = True
    if txn.txn_type in ("family", "loan") and not txn.purpose:
        txn.purpose = "unclassified"
    if changed or decisions.get("confirmed"):
        txn.knowledge = "user_confirmed"
        txn.explanation.append("Classified by you.")
        txn.needs_review = txn.txn_type in ("family", "loan") and txn.purpose == "unclassified"
        if txn.needs_review:
            txn.review_reason = "Choose what this loan / family transfer was for."
        else:
            txn.review_reason = None


def _default_category(txn_type: str, text: str) -> str | None:
    """Category for a rule that sets only the type (older rules were saved without one)."""
    if txn_type == "investment":
        return "Mutual funds / SIP" if cat.INVESTMENT_PATTERN.search(text) else "Other investments"
    if txn_type in ("expense", "refund"):
        return cat.keyword_category(text) or "Uncategorized"
    return None
