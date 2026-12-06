"""Time parsing and full-disk slot rounding.

Both Himawari-9 (AHI) and GOES-18 (ABI, mode 6) start a full-disk scan every
10 minutes on the :x0 minute.  Users may give any time (or just a date) in any
time zone; we convert to UTC and snap to the nearest 10-minute slot.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Pacific/Honolulu"
SLOT_MINUTES = 10
#: Longitude midway between Himawari-9 (140.7E) and GOES-18 (137.2W).
DEFAULT_CENTER_LON = -178.25

UTC = dt.timezone.utc


def local_solar_noon_utc(date: dt.date, lon: float = DEFAULT_CENTER_LON) -> dt.datetime:
    """Approximate UTC time of local solar noon at ``lon`` (ignores equation of time)."""
    noon = dt.datetime(date.year, date.month, date.day, 12, tzinfo=UTC)
    return noon - dt.timedelta(hours=lon / 15.0)


def parse_when(when, tz: str | None = DEFAULT_TZ, center_lon: float = DEFAULT_CENTER_LON) -> dt.datetime:
    """Turn ``when`` into an aware UTC datetime.

    ``when`` may be a :class:`datetime.datetime` (naive or aware), a
    :class:`datetime.date`, or an ISO-8601-ish string such as ``"2025-07-29"``,
    ``"2025-07-29 14:43"`` or ``"2025-07-30T00:43Z"``.

    * Naive times are interpreted in ``tz`` (default ``Pacific/Honolulu``).
    * A date with no time means local solar noon at ``center_lon`` – the
      moment the composite is best lit (about 22:00 UTC for the Pacific).
    """
    zone = ZoneInfo(tz) if tz else UTC

    if isinstance(when, str):
        text = when.strip()
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            when = dt.date.fromisoformat(text)
        else:
            text = text.replace(" ", "T", 1)
            if text.endswith(("Z", "z")):
                text = text[:-1] + "+00:00"
            when = dt.datetime.fromisoformat(text)

    if isinstance(when, dt.datetime):
        if when.tzinfo is None:
            when = when.replace(tzinfo=zone)
        return when.astimezone(UTC)
    if isinstance(when, dt.date):
        return local_solar_noon_utc(when, center_lon)
    raise TypeError(f"Cannot interpret {when!r} as a date/time")


def round_to_slot(t: dt.datetime, minutes: int = SLOT_MINUTES) -> dt.datetime:
    """Round an aware datetime to the nearest ``minutes`` slot (half rounds up)."""
    if t.tzinfo is None:
        raise ValueError("round_to_slot needs an aware datetime")
    t = t.astimezone(UTC)
    epoch = dt.datetime(1970, 1, 1, tzinfo=UTC)
    secs = (t - epoch).total_seconds()
    step = minutes * 60
    rounded = int((secs + step / 2) // step) * step
    return epoch + dt.timedelta(seconds=rounded)


def candidate_slots(t: dt.datetime, search_minutes: int = 30, minutes: int = SLOT_MINUTES):
    """Yield slots ordered by distance from ``t``: t, t+10, t-10, t+20, ..."""
    base = round_to_slot(t, minutes)
    yield base
    for k in range(1, search_minutes // minutes + 1):
        yield base + dt.timedelta(minutes=k * minutes)
        yield base - dt.timedelta(minutes=k * minutes)


def to_hst(t: dt.datetime) -> dt.datetime:
    return t.astimezone(ZoneInfo("Pacific/Honolulu"))
