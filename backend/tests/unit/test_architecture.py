"""Guard rails for how the packages may depend on each other.

Each package lists the packages it is allowed to import. A new import between packages that is
not listed fails here, so a dependency is added on purpose (edit this table in the same change,
and say why), never by accident. The layering is explained in docs/system-design.md.

Packages sit in rings, and an import may only point to a ring below (or into its own):

    0  domain      plain values and rules, no I/O
    1  platform    settings, encrypted database, models, secrets, backups, logging
    2  sources     the registry of bank sources and what each says about its alerts
    3  ingest      readers: Gmail, SMS, PDF and CSV text into parsed rows
    4  ledger      what the rows mean: transactions, classification, reports
    5  intake      storing evidence, reading it with ``ingest``, handing it to ``ledger``
    6  mcp, jobs  use cases that run on top of those
    7  assistant  the built-in assistant, which calls the MCP tools
    8  api        delivery over HTTP
    9  cli        delivery on the command line (it also starts the server, so it knows ``api``)
    10 __main__

``KNOWN_DEBT`` marks allowed imports we would rather not have; each one has a way out written next
to it. Removing the import and the entry together is always a good change.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "munshi"

RING: dict[str, int] = {
    "domain": 0,
    "platform": 1,
    "sources": 2,
    "ingest": 3,
    "ledger": 4,
    "intake": 5,
    "mcp": 6,
    "jobs": 6,
    "assistant": 7,
    "api": 8,
    "cli": 9,
    "__main__": 10,
}

ALLOWED: dict[str, set[str]] = {
    "domain": set(),
    "platform": {"domain"},
    # A bank source describes its alerts with domain types; its CLI reads the settings.
    "sources": {"domain", "platform"},
    # Readers parse text into domain types, ask the registry which bank a sender is, and the Gmail
    # reader takes its token from the credential store.
    "ingest": {"domain", "platform", "sources"},
    # The ledger asks the registry how a bank's alerts repeat each other (``AlertQuirks``); it
    # never reads a file, an email or a PDF.
    "ledger": {"domain", "platform", "sources"},
    "intake": {"domain", "ingest", "ledger", "platform", "sources"},
    "mcp": {"domain", "ledger", "platform"},
    # The built-in assistant calls the same tool functions the MCP server offers.
    "assistant": {"mcp", "platform"},
    "jobs": {"domain", "ingest", "intake", "ledger", "platform"},
    # delivery: the only places allowed to know about everything
    "api": {"assistant", "domain", "ingest", "intake", "jobs", "ledger", "platform", "sources"},
    "cli": {
        "api",
        "domain",
        "ingest",
        "intake",
        "jobs",
        "ledger",
        "mcp",
        "platform",
        "sources",
    },
    "__main__": {"cli"},
}

# Allowed imports we would rather not have, each with its way out. Empty is the goal.
KNOWN_DEBT: set[tuple[str, str]] = set()


def _package(path: Path) -> str:
    rel = path.relative_to(SRC)
    return rel.parts[0] if len(rel.parts) > 1 else rel.stem


def _imports() -> dict[str, dict[str, set[str]]]:
    """package -> imported package -> files that do it (function-local imports count too)."""
    found: dict[str, dict[str, set[str]]] = {}
    for path in SRC.rglob("*.py"):
        if "migrations" in path.parts or "__pycache__" in path.parts:
            continue
        me = _package(path)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
                if node.module == "munshi":
                    names = [f"munshi.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            for name in names:
                parts = name.split(".")
                if parts[0] != "munshi" or len(parts) < 2 or parts[1] in {me, "__version__"}:
                    continue
                found.setdefault(me, {}).setdefault(parts[1], set()).add(path.name)
    return found


def test_every_package_is_in_the_table() -> None:
    packages = {_package(p) for p in SRC.rglob("*.py") if "migrations" not in p.parts}
    packages -= {"__init__", "__pycache__"}
    assert packages <= set(ALLOWED), f"add to ALLOWED: {sorted(packages - set(ALLOWED))}"
    assert set(RING) == set(ALLOWED), "every package needs a ring"


def test_packages_only_import_what_the_table_allows() -> None:
    problems = [
        f"{me} imports {dep} ({', '.join(sorted(files))})"
        for me, deps in _imports().items()
        for dep, files in deps.items()
        if dep not in ALLOWED.get(me, set())
    ]
    assert not problems, (
        "new dependency between packages; if it is right, update ALLOWED:\n" + "\n".join(problems)
    )


def test_imports_only_point_to_a_ring_below() -> None:
    """No cycles, and no inner package reaching out to the layer that uses it."""
    for me, allowed in ALLOWED.items():
        for dep in allowed:
            assert RING[dep] < RING[me], (
                f"{me} (ring {RING[me]}) may not import {dep} (ring {RING[dep]})"
            )


def test_modules_stay_readable() -> None:
    """A module past 500 lines is two modules; split it before adding to it."""
    limit = 500
    big = {
        f"{p.relative_to(SRC)} ({n} lines)": n
        for p in SRC.rglob("*.py")
        if "migrations" not in p.parts
        and "__pycache__" not in p.parts
        and p.relative_to(SRC).parts[0] in {"ledger", "intake", "domain", "platform", "mcp"}
        and (n := len(p.read_text(encoding="utf-8").splitlines())) > limit
    }
    assert not big, f"over {limit} lines: {sorted(big)}"


def test_known_debt_is_still_debt() -> None:
    """An entry that no longer matches an import is stale: delete it."""
    seen = {(me, dep) for me, deps in _imports().items() for dep in deps}
    stale = sorted(KNOWN_DEBT - seen)
    assert not stale, f"no longer imported, remove from KNOWN_DEBT: {stale}"
