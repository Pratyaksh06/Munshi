"""Preferences the user changes in the app: currencies, time zone and the amounts that decide what
needs a look. Kept in ``preferences.json`` in the data folder (nothing secret in it).

The environment settings in ``config.py`` stay the defaults: ``MUNSHI_REVIEW_THRESHOLD_RUPEES`` and
``MUNSHI_SALARY_MIN_RUPEES`` are the amounts for rupees; for any other currency the amounts
here apply (or a rough default, see ``money.default_amounts``).
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from munshi.domain.banks import sender_problem
from munshi.domain.money import DEFAULT_CURRENCY, is_supported

PREFS_FILE = "preferences.json"
DEFAULT_TIMEZONE = "Asia/Kolkata"


@dataclass(frozen=True)
class Preferences:
    # The currency the app opens in.
    currency: str = DEFAULT_CURRENCY
    # Currencies the user keeps money in; always includes ``currency``. The switcher lists these,
    # plus any other currency that has data.
    currencies: tuple[str, ...] = (DEFAULT_CURRENCY,)
    timezone: str = DEFAULT_TIMEZONE
    # Per currency, in whole units of that currency: a transfer to or from a person at or above
    # ``review`` needs a look; a company transfer at or above ``salary_min`` is salary.
    amounts: dict[str, dict[str, int]] = field(default_factory=dict)
    # Bank alert senders the user added: (address or "@domain", bank name, institution). None:
    # never settled, which is how an older install looks; ``intake.senders.adopt`` does it once.
    senders: tuple[tuple[str, str, str], ...] | None = None

    def to_json(self) -> dict[str, Any]:
        out = asdict(self)
        out["currencies"] = list(self.currencies)
        out["senders"] = (
            None
            if self.senders is None
            else [
                dict(zip(("address", "bank", "institution"), s, strict=True)) for s in self.senders
            ]
        )
        return out


def valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


def _clean(raw: dict[str, Any]) -> Preferences:
    """Whatever the file holds, a usable Preferences: a value of the wrong type is ignored
    (the file may have been edited by hand) rather than failing every request."""
    base = Preferences()
    currency = raw.get("currency")
    currency = currency if isinstance(currency, str) and is_supported(currency) else base.currency
    listed_raw = raw.get("currencies")
    listed = [
        c
        for c in (listed_raw if isinstance(listed_raw, list | tuple) else [])
        if isinstance(c, str) and is_supported(c)
    ]
    currencies = tuple(dict.fromkeys([currency, *listed]))
    tz = raw.get("timezone")
    tz = tz if isinstance(tz, str) and valid_timezone(tz) else base.timezone
    amounts: dict[str, dict[str, int]] = {}
    amounts_raw = raw.get("amounts")
    for code, pair in (amounts_raw if isinstance(amounts_raw, dict) else {}).items():
        if not (isinstance(code, str) and is_supported(code) and isinstance(pair, dict)):
            continue
        review, salary = pair.get("review"), pair.get("salary_min")
        if all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (review, salary)):
            amounts[code] = {"review": int(review), "salary_min": int(salary)}  # type: ignore[arg-type]
    return Preferences(currency, currencies, tz, amounts, _senders(raw.get("senders")))


def _senders(raw: Any) -> tuple[tuple[str, str, str], ...] | None:
    if not isinstance(raw, list | tuple):
        return None
    found: dict[str, tuple[str, str, str]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        address, bank, institution = (item.get(k) for k in ("address", "bank", "institution"))
        if not (
            isinstance(address, str) and isinstance(bank, str) and isinstance(institution, str)
        ):
            continue
        address = address.strip().lower()
        if institution and not sender_problem(address):  # the file may be edited by hand
            found[address] = (address, bank, institution)
    return tuple(found.values())


# The parsed file, keyed by its path and what the file system says about it: every request asks
# for the preferences, and nothing needs to read and check the file again until it changes.
_cache: dict[Path, tuple[tuple[int, int], Preferences]] = {}
_cache_lock = threading.Lock()


def load(data_dir: Path) -> Preferences:
    path = data_dir / PREFS_FILE
    try:
        info = path.stat()
        stamp = (info.st_mtime_ns, info.st_size)
    except OSError:
        return Preferences()
    with _cache_lock:
        hit = _cache.get(path)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Preferences()
    found = _clean(raw) if isinstance(raw, dict) else Preferences()
    with _cache_lock:
        _cache[path] = (stamp, found)
    return found


def save(data_dir: Path, prefs: Preferences) -> Preferences:
    """Write the preferences (cleaned: an unknown currency or time zone is dropped)."""
    prefs = _clean(prefs.to_json())
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / PREFS_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(prefs.to_json(), indent=2), encoding="utf-8")
    os.replace(tmp, path)
    with _cache_lock:
        _cache.pop(path, None)
    return prefs
