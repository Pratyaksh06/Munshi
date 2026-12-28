"""Encrypted copies of the database.

Copies are made with SQLite's online backup API, so they are consistent even while the server is
writing, and need no ``-wal``/``-shm`` files next to them. Each copy is encrypted with the same
key as the database: keep the recovery kit (``munshi recovery-kit``) or the copies are useless.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import sqlcipher3
from sqlalchemy import Engine, text

from munshi.domain.timeutil import LOCAL
from munshi.platform.db import make_engine

log = logging.getLogger(__name__)

DAILY_PATTERN = re.compile(r"^munshi-(\d{8})\.db$")


def _day(digits: str) -> date:
    return date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))


def write_backup(engine: Engine, key_hex: str, dest: Path) -> Path:
    """Copy the live database to ``dest`` (encrypted with ``key_hex``) and verify the copy."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError(f"{dest} already exists")
    partial = dest.with_name(dest.name + ".partial")
    partial.unlink(missing_ok=True)
    raw = engine.raw_connection()
    try:
        target = sqlcipher3.connect(str(partial))
        try:
            target.execute(f"PRAGMA key = \"x'{key_hex}'\"")
            raw.driver_connection.backup(target)  # type: ignore[union-attr]
        finally:
            target.close()
    finally:
        raw.close()
    _verify(partial, key_hex)
    partial.replace(dest)
    return dest


def _verify(path: Path, key_hex: str) -> None:
    copy = make_engine(path, key_hex)
    try:
        with copy.connect() as conn:
            result = conn.execute(text("PRAGMA quick_check")).scalar_one()
        if result != "ok":
            raise RuntimeError(f"backup copy failed its integrity check: {result}")
    finally:
        copy.dispose()


def daily_backup(
    engine: Engine, key_hex: str, folder: Path, retention_days: int, today: date | None = None
) -> Path | None:
    """Write today's ``munshi-YYYYMMDD.db`` unless it exists; delete copies past retention.

    Returns the new file, or None when today's copy was already there.
    """
    today = today or datetime.now(LOCAL).date()
    dest = folder / f"munshi-{today:%Y%m%d}.db"
    created = None
    if not dest.exists():
        created = write_backup(engine, key_hex, dest)
        log.info("daily backup written: %s", dest.name)
    prune(folder, retention_days, today)
    return created


def prune(folder: Path, retention_days: int, today: date) -> list[Path]:
    """Delete daily copies older than ``retention_days``. Other files are never touched."""
    cutoff = today - timedelta(days=retention_days)
    removed = []
    for path in folder.glob("munshi-*.db"):
        match = DAILY_PATTERN.match(path.name)
        if match and _day(match.group(1)) < cutoff:
            path.unlink()
            removed.append(path)
    return removed


def snapshot(engine: Engine, key_hex: str, folder: Path, label: str) -> Path:
    """A one-off copy before a risky change, e.g. ``pre-migrate-<rev>-<timestamp>.db``."""
    stamp = datetime.now(LOCAL).strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", label)
    return write_backup(engine, key_hex, folder / f"{safe}-{stamp}.db")


OFFSITE_MARKER = "offsite.json"


def record_offsite(backups_dir: Path, out: Path, now: datetime | None = None) -> bool:
    """Remember a backup written to ``out`` if that is a different disk from the data folder,
    so the app can warn when no copy has ever left this disk. Returns whether it counted."""
    try:
        if os.stat(out).st_dev == os.stat(backups_dir).st_dev:
            return False
        stamp = (now or datetime.now(LOCAL)).isoformat()
        (backups_dir / OFFSITE_MARKER).write_text(
            json.dumps({"at": stamp, "drive": out.resolve().drive or str(out)}), encoding="utf-8"
        )
    except OSError:
        return False
    return True


def last_offsite(backups_dir: Path) -> datetime | None:
    try:
        data = json.loads((backups_dir / OFFSITE_MARKER).read_text(encoding="utf-8"))
        return datetime.fromisoformat(data["at"])
    except (OSError, ValueError, KeyError):
        return None


def missing_daily_backups(backups_dir: Path, today: date, days: int = 14) -> list[date]:
    """Days in the last ``days`` (after the first compact backup) with no daily compact backup:
    the days the computer was off or the server wasn't running."""
    found = {
        _day(m.group(1))
        for p in backups_dir.glob("munshi-*.lean")
        if (m := re.fullmatch(r"munshi-(\d{8})\.lean", p.name))
    }
    if not found:
        return []
    first = min(found)
    return [
        d
        for i in range(1, days + 1)
        if (d := today - timedelta(days=i)) >= first and d not in found
    ]
