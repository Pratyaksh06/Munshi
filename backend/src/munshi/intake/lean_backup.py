"""Compact backups: only what can't be rebuilt, packed tight, and restored daily to prove it.

A full copy of the database is mostly things the app can recreate: transactions, their evidence
links and parsed alert fields are rebuilt from the stored alerts and your answers every time the
ledger is rebuilt. A compact backup keeps only the irreplaceable rows:

- your answers, rules, people, accounts, holdings, linked phones and change history, as rows;
- each alert email or SMS once, stored by its SHA-256 (identical bodies are kept once and
  referenced by hash from every artifact row that has them);
- for bank statements, the rows read from them (dates, amounts, references), never the whole
  statement layout. A restored statement keeps its rows but can't be re-read by a future parser.

Everything is serialised as JSON, compressed with LZMA (alerts repeat the same bank wording, which
compresses to almost nothing), and stored in a small SQLCipher file encrypted with the database
key, like the full copies. It is a fraction of the size of a full copy.

``verify`` is a restore drill: it restores the file into a throwaway database, rebuilds the ledger
there and checks that every transaction comes out exactly as it was when the backup was made
(same keys, types, categories, amounts and links). The daily job runs it on every new file.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import lzma
import re
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import sqlcipher3
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from munshi import intake
from munshi.domain.timeutil import LOCAL
from munshi.ledger import pipeline
from munshi.platform import migrate
from munshi.platform.config import Thresholds
from munshi.platform.db import make_engine, make_session_factory, reader, session_scope
from munshi.platform.models import Artifact, Base, Txn

log = logging.getLogger(__name__)

FORMAT = 1
SUFFIX = ".lean"
DAILY_PATTERN = re.compile(r"^munshi-(\d{8})\.lean$")

# Rebuilt from evidence and answers on every rebuild, or short-lived: never stored.
DERIVED = frozenset({"txn", "txn_evidence", "auth_session", "job_run", "alembic_version"})
# Parsed from stored alerts again on restore; kept only for statements (whose layout isn't kept).
STATEMENT_ONLY = frozenset({"observation", "balance_checkpoint"})


@dataclass(frozen=True)
class Verification:
    ok: bool
    transactions: int
    detail: str


# ---------------------------------------------------------------- fingerprint


def fingerprint(db: Session) -> dict[str, Any]:
    """What the ledger looks like: compared after a restore drill."""
    lines = sorted(
        "|".join(str(v) for v in row)
        for row in db.execute(
            select(
                Txn.key,
                Txn.direction,
                Txn.amount_minor,
                Txn.status,
                Txn.txn_type,
                Txn.category,
                Txn.purpose,
                Txn.person_id,
                Txn.linked_key,
            )
        ).all()
    )
    return {
        "transactions": len(lines),
        "sha256": hashlib.sha256("\n".join(lines).encode()).hexdigest(),
    }


# ---------------------------------------------------------------- write


def _cell(value: Any) -> Any:
    if isinstance(value, bytes | memoryview):
        return {"b64": base64.b64encode(bytes(value)).decode()}
    return value


def _uncell(value: Any) -> Any:
    if isinstance(value, dict) and set(value) == {"b64"}:
        return base64.b64decode(value["b64"])
    return value


def _pack(engine: Engine) -> tuple[dict[str, Any], dict[str, Any]]:
    """(payload, fingerprint), read in one read transaction: a consistent snapshot even while the
    server writes. Values are read raw (as stored), so they go back exactly as they were."""
    tables: dict[str, Any] = {}
    blobs: dict[str, str] = {}
    with reader(make_session_factory(engine)) as db:
        statement_ids = set(
            db.scalars(select(Artifact.id).where(Artifact.source == pipeline.STATEMENT_SOURCE))
        )
        for table in Base.metadata.sorted_tables:
            if table.name in DERIVED:
                continue
            cols = [c.name for c in table.columns]
            listed = ", ".join(f'"{c}"' for c in cols)
            rows = []
            for row in db.execute(text(f'SELECT {listed} FROM "{table.name}"')):  # noqa: S608 (names from our own schema)
                record = dict(zip(cols, row, strict=True))
                if table.name in STATEMENT_ONLY and record["artifact_id"] not in statement_ids:
                    continue
                if table.name == "artifact":
                    if record["id"] in statement_ids:
                        record["body"] = ""  # the rows read from it are kept instead
                    else:
                        sha = hashlib.sha256(record["body"].encode()).hexdigest()
                        blobs.setdefault(sha, record["body"])
                        record["body"] = {"sha": sha}
                rows.append([_cell(record[c]) for c in cols])
            tables[table.name] = {"columns": cols, "rows": rows}
        print_ = fingerprint(db)
    return {"format": FORMAT, "tables": tables, "blobs": blobs}, print_


def write(engine: Engine, key_hex: str, dest: Path) -> dict[str, Any]:
    """Write a compact backup to ``dest``. Returns its summary (sizes, counts, fingerprint)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError(f"{dest} already exists")
    payload, print_ = _pack(engine)
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    packed = lzma.compress(raw, preset=9 | lzma.PRESET_EXTREME)
    revision = migrate.current_revision(engine)
    meta = {
        "format": str(FORMAT),
        "created": datetime.now(LOCAL).isoformat(timespec="seconds"),
        "schema": revision or "",
        "fingerprint": json.dumps(print_),
        "sha256": hashlib.sha256(packed).hexdigest(),
    }
    partial = dest.with_name(dest.name + ".partial")
    partial.unlink(missing_ok=True)
    con = sqlcipher3.connect(str(partial))
    try:
        con.execute(f"PRAGMA key = \"x'{key_hex}'\"")
        con.execute("PRAGMA cipher_page_size = 1024")
        con.execute("PRAGMA journal_mode = DELETE")
        con.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        con.execute("CREATE TABLE pack (id INTEGER PRIMARY KEY, data BLOB NOT NULL)")
        con.executemany("INSERT INTO meta VALUES (?, ?)", list(meta.items()))
        con.execute("INSERT INTO pack (id, data) VALUES (1, ?)", (packed,))
        con.commit()
        con.execute("VACUUM")
    finally:
        con.close()
    partial.replace(dest)
    return {
        "file": str(dest),
        "bytes": dest.stat().st_size,
        "json_bytes": len(raw),
        "alerts_stored_once": len(payload["blobs"]),
        **print_,
    }


# ---------------------------------------------------------------- read / restore


def _read(path: Path, key_hex: str) -> tuple[dict[str, str], dict[str, Any]]:
    con = sqlcipher3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        con.execute(f"PRAGMA key = \"x'{key_hex}'\"")
        con.execute("PRAGMA cipher_page_size = 1024")
        meta = dict(con.execute("SELECT k, v FROM meta").fetchall())
        (packed,) = con.execute("SELECT data FROM pack WHERE id = 1").fetchone()
    finally:
        con.close()
    if hashlib.sha256(packed).hexdigest() != meta.get("sha256"):
        raise ValueError("backup is damaged: its contents don't match their checksum")
    if int(meta.get("format", "0")) > FORMAT:
        raise ValueError("backup was written by a newer version of the app")
    payload: dict[str, Any] = json.loads(lzma.decompress(packed))
    return meta, payload


def restore_into(engine: Engine, payload: dict[str, Any], thresholds: Thresholds) -> None:
    """Fill an empty, migrated database from a compact backup, then rebuild the ledger.

    Rows go in as raw stored values (no type conversion), so dates and JSON come back unchanged.
    """
    blobs: dict[str, str] = payload["blobs"]
    with session_scope(make_session_factory(engine)) as db:
        for table in Base.metadata.sorted_tables:
            data = payload["tables"].get(table.name)
            if not data or not data["rows"]:
                continue
            wanted = [c for c in data["columns"] if c in table.c]  # columns since dropped: skip
            index = [data["columns"].index(c) for c in wanted]
            listed = ", ".join(f'"{c}"' for c in wanted)
            marks = ", ".join(f":p{i}" for i in range(len(wanted)))
            sql = text(f'INSERT INTO "{table.name}" ({listed}) VALUES ({marks})')  # noqa: S608 (names from our own schema)
            rows = []
            for row in data["rows"]:
                values = [_uncell(row[i]) for i in index]
                if table.name == "artifact":
                    body = values[wanted.index("body")]
                    if isinstance(body, dict):
                        values[wanted.index("body")] = blobs[body["sha"]]
                rows.append({f"p{i}": v for i, v in enumerate(values)})
            db.execute(sql, rows)
        db.flush()
        intake.reparse_all(db)
        pipeline.rebuild(db, thresholds)


def restore(path: Path, key_hex: str, target_db: Path, thresholds: Thresholds) -> dict[str, Any]:
    """Restore a compact backup into a new database file (which must not exist yet)."""
    if target_db.exists():
        raise FileExistsError(f"{target_db} already exists; restore into an empty folder")
    meta, payload = _read(path, key_hex)
    target_db.parent.mkdir(parents=True, exist_ok=True)
    engine = make_engine(target_db, key_hex)
    try:
        migrate.upgrade(engine)
        restore_into(engine, payload, thresholds)
        with Session(engine) as db:
            return {
                "restored_to": str(target_db),
                "backup_made": meta["created"],
                **fingerprint(db),
            }
    finally:
        engine.dispose()


def verify(path: Path, key_hex: str, thresholds: Thresholds) -> Verification:
    """Restore drill: restore into a throwaway database and compare the rebuilt ledger."""
    meta, _ = _read(path, key_hex)
    expected = json.loads(meta["fingerprint"])
    with tempfile.TemporaryDirectory(prefix="munshi-drill-") as tmp:
        got = restore(path, key_hex, Path(tmp) / "drill.db", thresholds)
    if got["sha256"] == expected["sha256"] and got["transactions"] == expected["transactions"]:
        return Verification(True, got["transactions"], "restored and rebuilt exactly")
    return Verification(
        False,
        got["transactions"],
        f"rebuilt {got['transactions']} transactions, expected {expected['transactions']}; "
        "the restored ledger differs",
    )


# ---------------------------------------------------------------- daily


def _day(digits: str) -> date:
    return date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))


def daily(
    engine: Engine,
    key_hex: str,
    folder: Path,
    retention_days: int,
    thresholds: Thresholds,
    today: date | None = None,
) -> Verification | None:
    """Write and verify today's ``munshi-YYYYMMDD.lean`` unless it exists; prune old ones."""
    today = today or datetime.now(LOCAL).date()
    dest = folder / f"munshi-{today:%Y%m%d}{SUFFIX}"
    result = None
    if not dest.exists():
        summary = write(engine, key_hex, dest)
        result = verify(dest, key_hex, thresholds)
        level = logging.INFO if result.ok else logging.ERROR
        log.log(
            level, "compact backup %s (%d bytes): %s", dest.name, summary["bytes"], result.detail
        )
    cutoff = today - timedelta(days=retention_days)
    for path in folder.glob(f"munshi-*{SUFFIX}"):
        match = DAILY_PATTERN.match(path.name)
        if match and _day(match.group(1)) < cutoff:
            path.unlink()
    return result
