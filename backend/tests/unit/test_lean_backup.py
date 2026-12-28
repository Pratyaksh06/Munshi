"""Compact backups: only what can't be rebuilt; the restore drill proves the ledger comes back."""

from __future__ import annotations

from pathlib import Path

import bank_samples as s
import pytest
import statement_samples as ss
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.intake import lean_backup
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline
from munshi.platform import backup
from munshi.platform.config import Thresholds
from munshi.platform.db import make_engine
from munshi.platform.models import Artifact, Decision, Observation, Rule, Txn

WHEN = s.at("2026-09-21", "10:15")


def seed(db: Session) -> None:
    mails = [
        s.upi_debit("250.00", "ZOMATO", "zomato@upi", "800000000201", s.at("2026-09-12")),
        s.upi_debit("120.00", "TEA STALL", "tea@upi", "800000000202", s.at("2026-09-13")),
        s.upi_credit("500.00", "RAVI KUMAR", "800000000203", s.at("2026-09-14")),
    ]
    for i, m in enumerate([*mails, mails[0]]):  # the last one repeats a body: stored once
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id=f"e{i}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    intake.ingest_sms(
        db,
        external_id="sms:1",
        sender="VM-EXMPBK",
        received_at=WHEN,
        body="Sent Rs.99.00 From Example Bank A/C *4321 To SWIGGY On 21/09/26 Ref 612345670001",
    )
    intake_statements.upload(
        db,
        data=ss.to_pdf(ss.september()),
        file_name="sep.pdf",
        person_id=pipeline.self_person(db).id,
    )
    db.add(
        Rule(pattern="TEA STALL", direction="debit", txn_type="expense", category="Food & dining")
    )
    pipeline.rebuild(db)
    key = db.scalar(select(Txn.key).where(Txn.amount_minor == 500_00))
    assert key is not None
    db.add(Decision(txn_key=key, kind="txn_type", value="income"))
    db.add(Decision(txn_key=key, kind="category", value="Gifts received"))
    pipeline.rebuild(db)
    db.commit()


def ledger(db: Session) -> list[tuple[object, ...]]:
    return sorted(
        db.execute(
            select(Txn.key, Txn.amount_minor, Txn.txn_type, Txn.category, Txn.linked_key)
        ).all()
    )


@pytest.fixture
def seeded(session_factory: sessionmaker[Session]) -> list[tuple[object, ...]]:
    with session_factory() as db:
        seed(db)
        return ledger(db)


def test_compact_backup_restores_the_exact_ledger(
    engine: Engine, db_key: str, tmp_path: Path, seeded: list[tuple[object, ...]]
) -> None:
    summary = lean_backup.write(engine, db_key, tmp_path / "b.lean")
    assert summary["alerts_stored_once"] == 4  # 3 distinct emails + 1 SMS; the repeat is shared
    drill = lean_backup.verify(tmp_path / "b.lean", db_key, Thresholds())
    assert drill.ok, drill.detail

    restored = lean_backup.restore(
        tmp_path / "b.lean", db_key, tmp_path / "new" / "munshi.db", Thresholds()
    )
    assert restored["transactions"] == len(seeded)
    copy = make_engine(tmp_path / "new" / "munshi.db", db_key)
    try:
        with Session(copy) as db:
            assert ledger(db) == seeded
            gift = db.scalar(select(Txn).where(Txn.amount_minor == 500_00))
            assert gift is not None and gift.category == "Gifts received"  # your answer came back
            statement_art = db.scalar(select(Artifact).where(Artifact.source == "statement"))
            assert statement_art is not None and statement_art.body == ""  # layout not kept
            rows = db.scalar(
                select(func.count(Observation.id)).where(
                    Observation.artifact_id == statement_art.id
                )
            )
            assert rows and rows > 0  # its rows were
            intake.reparse_all(db)  # a later re-read keeps the rows-only statement intact
            pipeline.rebuild(db)
            assert ledger(db) == seeded
    finally:
        copy.dispose()


def test_compact_backup_is_much_smaller_than_a_full_copy(
    engine: Engine, db_key: str, tmp_path: Path, seeded: list[tuple[object, ...]]
) -> None:
    full = backup.write_backup(engine, db_key, tmp_path / "full.db")
    lean = lean_backup.write(engine, db_key, tmp_path / "b.lean")
    assert lean["bytes"] * 4 < full.stat().st_size


def test_restore_never_overwrites_and_damage_is_detected(
    engine: Engine, db_key: str, tmp_path: Path, seeded: list[tuple[object, ...]]
) -> None:
    lean_backup.write(engine, db_key, tmp_path / "b.lean")
    existing = tmp_path / "live.db"
    existing.write_bytes(b"x")
    with pytest.raises(FileExistsError):
        lean_backup.restore(tmp_path / "b.lean", db_key, existing, Thresholds())
    with pytest.raises(Exception):  # noqa: B017 (wrong key: unreadable)
        lean_backup.verify(tmp_path / "b.lean", "00" * 32, Thresholds())
    data = bytearray((tmp_path / "b.lean").read_bytes())
    data[len(data) // 2] ^= 0xFF
    (tmp_path / "bad.lean").write_bytes(bytes(data))
    with pytest.raises(Exception):  # noqa: B017 (tampered: SQLCipher's HMAC fails)
        lean_backup.verify(tmp_path / "bad.lean", db_key, Thresholds())
