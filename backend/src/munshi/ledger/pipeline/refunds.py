"""Tying a refund to the purchase it returns."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from munshi.domain.timeutil import LOCAL
from munshi.ledger import categories as cat
from munshi.ledger.pipeline.common import _display, _review
from munshi.ledger.pipeline.context import _Context
from munshi.platform.models import Txn

REFUND_MATCH_WINDOW = timedelta(days=45)


def _could_refund(refund: Txn, t: Txn, refunded: dict[str, int]) -> bool:
    """Whether ``t`` is spending this refund could be money back for: from the same account, in
    the 45 days before it, and not already refunded beyond its amount."""
    return (
        t.txn_type == "expense"
        and t.direction == "debit"
        and t.status == "posted"
        and t.currency == refund.currency
        and timedelta(0) <= refund.occurred_at - t.occurred_at <= REFUND_MATCH_WINDOW
        and refunded.get(t.key, 0) + refund.amount_minor <= t.amount_minor
        # Money goes back to the account it came from.
        and (refund.account_id is None or t.account_id in (None, refund.account_id))
    )


def refund_candidates(refund: Txn, pool: list[Txn], refunded: dict[str, int]) -> list[Txn]:
    """The purchases to offer when asking which one a refund belongs to, newest first: purchases
    from the same shop when the bank named one (else payments of the very same amount); for a
    nameless card refund, card payments it could be part of."""
    possible = [t for t in pool if _could_refund(refund, t, refunded)]
    if refund.counterparty:
        shop = cat.merchant_name(refund.counterparty)
        found = [t for t in possible if cat.merchant_name(t.counterparty) == shop]
        if not found:
            found = [t for t in possible if t.amount_minor == refund.amount_minor]
    else:
        found = [t for t in possible if refund.rail != "card" or t.rail == "card"]
    return sorted(found, key=lambda t: t.occurred_at, reverse=True)


REFUND_QUESTION = "Which purchase was this money back for?"


def _match_refunds(txns: list[Txn], ctx: _Context) -> None:
    """Tie a refund that carries no reference to the payment it returns.

    Card refunds ("credited against your recent Debit Card transaction") and shops paying back by
    bank transfer don't name the original payment. In order: your own answer; the only earlier
    payment of the very same amount; the only purchase from the same shop it can be part of.
    Otherwise, when there are purchases it could belong to, you are asked (Review); a refund
    nothing fits stays as it is.
    """
    by_key = {t.key: t for t in txns}
    refunded: dict[str, int] = defaultdict(int)
    for t in txns:
        if t.txn_type == "refund" and t.linked_key:
            refunded[t.linked_key] += t.amount_minor

    def link(refund: Txn, original: Txn, why: str) -> None:
        refunded[original.key] += refund.amount_minor
        refund.linked_key = original.key
        if refund.category in (None, "Uncategorized"):
            refund.category = original.category
        when = original.occurred_at.astimezone(LOCAL)
        name = _display(original.counterparty) or "a shop"
        refund.explanation.append(f"{why} your payment to {name} on {when:%d %b}.")

    refunds = [
        t for t in txns if t.txn_type == "refund" and t.status == "posted" and not t.linked_key
    ]
    for refund in refunds:
        choice = ctx.decisions.get(refund.key, {}).get("refund_of")
        if choice == "none":
            refund.explanation.append("You said this refund isn't for any purchase listed here.")
        elif choice and choice in by_key:
            link(refund, by_key[choice], "You said this is money back for")
    for refund in refunds:
        if refund.linked_key or ctx.decisions.get(refund.key, {}).get("refund_of"):
            continue
        open_category = refund.category in (None, "Uncategorized")
        possible = [t for t in txns if _could_refund(refund, t, refunded)]
        exact = [
            t
            for t in possible
            if t.amount_minor == refund.amount_minor
            and (open_category or t.category == refund.category)
        ]
        shop = cat.merchant_name(refund.counterparty) if refund.counterparty else None
        same_shop = [t for t in possible if shop and cat.merchant_name(t.counterparty) == shop]
        if len(exact) == 1:
            link(refund, exact[0], "The same amount, paid back: matched to")
        elif not exact and len(same_shop) == 1:
            link(refund, same_shop[0], "Part of a purchase from the same shop: matched to")
        elif refund_candidates(refund, txns, refunded):
            _review(refund, REFUND_QUESTION)
