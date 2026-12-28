"""Time zones.

``LOCAL`` is the user's own time zone (Settings → Currency and time zone; Asia/Kolkata until
they choose): which day a payment falls on, what "this month" is, the dates shown and exported.
It is a stand-in that always follows the current choice, so a change applies at once without
re-importing anything.

``IST`` is Indian Standard Time, for reading Indian banks' own alerts and statements, whose
times are in it whatever zone the user lives in.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MIDDAY = time(12, 0)

_zone: ZoneInfo = IST


class _LocalZone(tzinfo):
    """The configured zone, looked up each time it is used."""

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return _zone.utcoffset(dt)

    def dst(self, dt: datetime | None) -> timedelta | None:
        return _zone.dst(dt)

    def tzname(self, dt: datetime | None) -> str | None:
        return _zone.tzname(dt)

    def fromutc(self, dt: datetime) -> datetime:
        return _zone.fromutc(dt.replace(tzinfo=_zone)).replace(tzinfo=self)

    def __repr__(self) -> str:
        return f"LOCAL({_zone.key})"


LOCAL = _LocalZone()


def midday(day: date, n: int = 0) -> datetime:
    """A calendar day that comes with no time (a statement row, a manual entry), as midday in the
    user's zone, so the day reads the same to them. ``n`` seconds later keeps a day's rows in
    their order. See ``intake.reanchor_days`` for when the zone changes."""
    return datetime.combine(day, MIDDAY, tzinfo=LOCAL) + timedelta(seconds=n)


def set_zone(name: str) -> None:
    """Make ``name`` (an IANA zone such as "Europe/Berlin") the user's zone."""
    global _zone
    _zone = ZoneInfo(name)


def zone_name() -> str:
    return _zone.key
