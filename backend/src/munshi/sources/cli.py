# ruff: noqa: E501  (the starter file below is one long line per pattern on purpose)
"""``munshi sources ...``: list, check, try out and scaffold sources."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from munshi.domain.parsed import EmailMessage, ParseResult
from munshi.platform.config import Settings
from munshi.sources import declarative
from munshi.sources.registry import Registry, registry

SCAFFOLD = """\
# A Munshi source. Docs: docs/adding-a-source.md
# Put this file in the sources folder (`munshi sources list` prints where) and restart,
# or press "Reload sources" on the Sources page.

[source]
id = "{id}"                  # lowercase letters, digits, - and _
name = "{name}"
institution = "{id}"         # accounts are grouped by this
version = 1                  # raise it when you change a pattern: stored mail is read again

[email]
senders = ["alerts@{id}.example"]       # exact addresses, or "@domain.example" for a whole domain
ignore_subjects = ["otp", "statement"]  # mail you know isn't a transaction (regular expressions)

[[email.template]]
name = "debit"
subject = "^Debit alert"                # optional: only try this template when the subject fits
# Named groups say what each piece is: amount, date, time, account, card, reference,
# counterparty, vpa, ifsc, balance, dir
match = \'\'\'Rs\\.? ?(?P<amount>[\\d,]+(?:\\.\\d\\d)?) debited from account XX(?P<account>\\d{{4}}) on (?P<date>\\d\\d-\\d\\d-\\d{{4}}) to (?P<counterparty>.+?)\\. Ref (?P<reference>\\w+)\'\'\'
direction = "debit"                     # debit | credit | auto (auto needs a (?P<dir>...) group)
rail = "upi"                            # upi imps neft rtgs card atm nach cheque deposit billpay ft
date_format = "%d-%m-%Y"

# A sample and what it should give. `munshi sources check` runs these.
[[email.test]]
subject = "Debit alert"
body = "Rs. 250.00 debited from account XX1234 on 15-01-2026 to ZOMATO. Ref 123456789012"
expect = {{ direction = "debit", amount = "250.00", counterparty = "ZOMATO", account = "1234", reference = "123456789012" }}
"""


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("sources", help="list, check, try out and create transaction sources")
    s = p.add_subparsers(dest="sources_command", required=True)
    s.add_parser("list", help="what is installed, and anything that failed to load")
    chk = s.add_parser("check", help="run the samples written in source files")
    chk.add_argument("paths", nargs="*", type=Path, help="files to check (default: all installed)")
    tst = s.add_parser("test", help="try a source file on a pasted sample")
    tst.add_argument("file", type=Path)
    tst.add_argument("--email", type=Path, help="a text file with the email body")
    tst.add_argument("--subject", default="", help="the email's subject")
    tst.add_argument("--from", dest="sender", default="", help="the sender address or SMS header")
    tst.add_argument("--sms", help="an SMS text")
    new = s.add_parser("new", help="write a starter source file")
    new.add_argument("id", help="short lowercase name, e.g. mybank")
    new.add_argument("--out", type=Path, help="folder to write to (default: your sources folder)")


def run(args: argparse.Namespace, settings: Settings) -> int:
    registry.apply(settings.preferences.senders, settings.sources_dir)
    match args.sources_command:
        case "list":
            return _list(settings)
        case "check":
            return _check(args.paths, settings)
        case "test":
            return _test(args)
        case "new":
            return _new(args.id, args.out or settings.sources_dir)
    return 2


def _list(settings: Settings) -> int:
    print(f"Your sources folder: {settings.sources_dir}\n")
    for s in registry.summaries():
        where = ", ".join(s.senders + s.headers)
        print(f"{s.id:<18} {'+'.join(s.kinds):<22} v{s.version:<3} {s.origin}")
        if where:
            print(f"{'':<18} {where}")
    for prob in registry.problems:
        print(f"\nPROBLEM {prob.where}\n  {prob.message}")
    return 1 if registry.problems else 0


def _check(paths: list[Path], settings: Settings) -> int:
    files = paths or sorted(settings.sources_dir.glob("*.toml"))
    failed = tested = 0
    for path in files:
        try:
            objs = declarative.load(path)
        except declarative.SpecError as exc:
            print(f"FAIL {exc}")
            failed += 1
            continue
        count = 0
        for obj in objs:
            if isinstance(
                obj, declarative.DeclarativeEmailSource | declarative.DeclarativeSmsSource
            ):
                bad = declarative.run_tests(obj)
                count += len(obj.tests)
                for line in bad:
                    print(f"FAIL {line}")
                failed += len(bad)
        tested += count
        print(f"ok   {path.name}: {count} sample(s)" if not failed else f"     {path.name}")
    print(f"{tested} sample(s) run, {failed} problem(s)")
    return 1 if failed else 0


def _test(args: argparse.Namespace) -> int:
    reg = Registry()
    reg.load_defaults()
    try:
        objs = declarative.load(args.file)
    except declarative.SpecError as exc:
        print(exc, file=sys.stderr)
        return 1
    now = datetime.now(UTC)
    for obj in objs:
        if args.email and isinstance(obj, declarative.DeclarativeEmailSource):
            body = args.email.read_text(encoding="utf-8-sig")
            sender = args.sender or obj.senders[0].lstrip("@")
            res = obj.parse(EmailMessage(sender, args.subject, body, now))
        elif args.sms and isinstance(obj, declarative.DeclarativeSmsSource):
            sms_res = obj.parse(args.sender or obj.headers[0], args.sms, now)
            if sms_res is None:
                print("no SMS template matched (the generic SMS reader would try next)")
                return 1
            res = sms_res
        else:
            continue
        print(
            json.dumps(
                {
                    "kind": res.kind,
                    "template": res.template,
                    "detail": res.detail,
                    "txn": _txn(res),
                },
                indent=2,
                default=str,
            )
        )
        return 0 if res.kind in ("transaction", "balance") else 1
    print("nothing to try: give --email FILE (for [email]) or --sms TEXT (for [sms])")
    return 2


def _txn(res: ParseResult) -> dict[str, object] | None:
    t = res.txn
    if t is None:
        return None
    return {
        "direction": t.direction,
        "amount": f"{t.amount_minor / 100:.2f}",
        "rail": t.rail,
        "when": t.occurred_at.isoformat(),
        "reference": t.reference,
        "counterparty": t.counterparty_name,
        "account": t.account_hint,
        "balance_after": None if t.balance_after_minor is None else t.balance_after_minor / 100,
    }


def _new(sid: str, folder: Path) -> int:
    import re

    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", sid):
        print("the id must be lowercase letters, digits, - or _", file=sys.stderr)
        return 2
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{sid}.toml"
    if target.exists():
        print(f"{target} already exists", file=sys.stderr)
        return 1
    target.write_text(SCAFFOLD.format(id=sid, name=sid.title()), encoding="utf-8")
    print(f"Wrote {target}\nEdit it, then: munshi sources check {target}")
    return 0
