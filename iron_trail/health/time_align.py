"""Time-alignment utilities for the health package.

Samsung Health exports use UTC-offset-aware timestamps (e.g. ISO 8601 with
``+01:00``). Hevy CSV exports use locale-dependent **naive** local-time
strings ("23 May 2026 18:30:00") with no timezone information. Joining the
two requires deliberate conversion through a canonical timezone — pandas
will happily parse both formats but knows nothing about the user's intent.

This module is the single source of truth for:

- the canonical local timezone (``DEFAULT_LOCAL_TZ`` — overridable via the
  ``IRON_TRAIL_TZ`` env var or the ``tz`` argument on every parser),
- parsing Samsung tz-aware timestamps,
- parsing Hevy / Samsung naive locale strings via dateparser,
- DST-safe conversion between local and UTC,
- formatting workout-date boundaries.

This module is intentionally pure (no I/O, no globals beyond ``DEFAULT_LOCAL_TZ``)
so it is straightforward to unit-test in ``tests/health/test_time_align.py``.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Iterable
from zoneinfo import ZoneInfo

import pandas as pd

DEFAULT_LOCAL_TZ = os.environ.get("IRON_TRAIL_TZ", "Europe/Dublin")


def local_tz(tz: str | None = None) -> ZoneInfo:
    """Resolve the canonical local timezone for the running session."""
    return ZoneInfo(tz or DEFAULT_LOCAL_TZ)


def parse_iso_utc_series(s: pd.Series) -> pd.Series:
    """Parse a series of ISO-8601 strings with offsets into UTC-aware Timestamps.

    Samsung Health exports include the offset (``+01:00``). The returned
    Series is dtype ``datetime64[ns, UTC]`` so downstream code can convert
    to the local tz without any ambiguity.
    """
    out = pd.to_datetime(s, errors="coerce", utc=True)
    return out


def parse_naive_local_series(s: pd.Series, tz: str | None = None) -> pd.Series:
    """Parse a series of naive locale-tagged strings as local-tz timestamps.

    Used for both Hevy ``start_time`` / ``end_time`` (locale-dependent month
    names) and any Samsung field that lacks an offset. The string is parsed
    naively, then *localized* to the canonical tz — never *converted*.
    """
    parsed = pd.to_datetime(s, errors="coerce")
    # Fall back to dateparser for entries pandas cannot interpret (e.g.
    # localized month names like "23 mei 2026"). dateparser is intentionally
    # used per-element, not per-batch, to avoid corrupting bulk parsing for
    # the easy cases.
    if parsed.isna().any():
        try:
            import dateparser

            fallback = s[parsed.isna()].astype(str).map(
                lambda v: dateparser.parse(v) if v and v.lower() != "nan" else None
            )
            parsed.loc[parsed.isna()] = pd.to_datetime(fallback, errors="coerce")
        except ImportError:  # dateparser is a hard dep, but guard anyway
            pass
    tzinfo = local_tz(tz)
    return parsed.dt.tz_localize(tzinfo, ambiguous="NaT", nonexistent="shift_forward")


def to_local(s: pd.Series, tz: str | None = None) -> pd.Series:
    """Convert a tz-aware Series to the canonical local timezone."""
    return s.dt.tz_convert(local_tz(tz))


def to_utc(s: pd.Series) -> pd.Series:
    """Convert a tz-aware Series to UTC."""
    return s.dt.tz_convert("UTC")


def local_date(s: pd.Series, tz: str | None = None) -> pd.Series:
    """Return the local-tz calendar date for each timestamp.

    This handles the trickiest case: a workout that ends at 00:15 UTC may
    belong to the *previous* local date when the user is in Europe/Dublin
    during summer (UTC+1). The returned Series is dtype ``object`` (pure
    Python ``date`` instances) so it joins naturally with Hevy's
    ``workout_date`` column.
    """
    tzinfo = local_tz(tz)
    if s.empty:
        return pd.Series([], dtype="object")
    if pd.api.types.is_datetime64_any_dtype(s) and getattr(s.dt, "tz", None) is not None:
        return s.dt.tz_convert(tzinfo).dt.date
    if pd.api.types.is_datetime64_any_dtype(s):
        # Naive — assume already in local tz
        return s.dt.date
    return pd.to_datetime(s, errors="coerce", utc=True).dt.tz_convert(tzinfo).dt.date


def overlap_minutes(
    a_start: datetime,
    a_end: datetime,
    b_start: datetime,
    b_end: datetime,
) -> float:
    """Return the number of overlap minutes between two intervals.

    All inputs must be tz-aware (UTC or local — must match each other). Used
    by ``reconcile.py`` to score Samsung-workout ↔ Hevy-workout matches.
    """
    start = max(a_start, b_start)
    end = min(a_end, b_end)
    if end <= start:
        return 0.0
    return (end - start).total_seconds() / 60.0


def union_minutes(
    a_start: datetime,
    a_end: datetime,
    b_start: datetime,
    b_end: datetime,
) -> float:
    """Return the union duration in minutes (for Jaccard scoring)."""
    start = min(a_start, b_start)
    end = max(a_end, b_end)
    return max(0.0, (end - start).total_seconds() / 60.0)


def jaccard(a_start, a_end, b_start, b_end) -> float:
    """Interval Jaccard similarity: overlap / union, in ``[0, 1]``."""
    u = union_minutes(a_start, a_end, b_start, b_end)
    if u <= 0:
        return 0.0
    return overlap_minutes(a_start, a_end, b_start, b_end) / u


def daterange(start_date, end_date) -> Iterable[pd.Timestamp]:
    """Yield each local date between ``start_date`` and ``end_date`` inclusive."""
    return pd.date_range(start=start_date, end=end_date, freq="D")
