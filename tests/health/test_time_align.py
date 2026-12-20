"""Tests for ``iron_trail.health.time_align``.

These tests pin the contract that the rest of the health package depends on:

- Samsung UTC-offset strings round-trip into UTC and back to local without drift.
- Hevy naive locale strings are *localized*, not *converted*.
- ``local_date`` returns the correct local calendar day even when the UTC
  timestamp is on a different date (the late-night-in-UTC, early-morning-in-
  -local case).
- DST spring-forward (nonexistent local times) and fall-back (ambiguous local
  times) don't crash; they degrade gracefully.
- Jaccard / overlap math is correct on simple cases including degenerate ones.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from iron_trail.health import time_align


# ---------------------------------------------------------------------------
# Local-tz resolution
# ---------------------------------------------------------------------------


def test_local_tz_default_is_dublin():
    assert time_align.local_tz().key == "Europe/Dublin"


def test_local_tz_override():
    tz = time_align.local_tz("Asia/Tokyo")
    assert tz.key == "Asia/Tokyo"


# ---------------------------------------------------------------------------
# parse_iso_utc_series
# ---------------------------------------------------------------------------


def test_parse_iso_utc_series_keeps_utc_tz():
    s = pd.Series([
        "2026-05-23T10:00:00+01:00",
        "2026-05-23T12:30:00+00:00",
    ])
    out = time_align.parse_iso_utc_series(s)
    assert str(out.dt.tz) == "UTC"
    # +01:00 local at 10:00 == 09:00 UTC.
    assert out.iloc[0] == pd.Timestamp("2026-05-23T09:00:00", tz="UTC")
    assert out.iloc[1] == pd.Timestamp("2026-05-23T12:30:00", tz="UTC")


def test_parse_iso_utc_series_handles_garbage():
    s = pd.Series(["not a date", None, ""])
    out = time_align.parse_iso_utc_series(s)
    assert out.isna().all()


# ---------------------------------------------------------------------------
# parse_naive_local_series
# ---------------------------------------------------------------------------


def test_parse_naive_local_series_localizes_to_default_tz():
    """A naive Hevy-style timestamp becomes tz-aware in Europe/Dublin."""
    s = pd.Series(["2026-05-23 18:30:00"])
    out = time_align.parse_naive_local_series(s)
    assert str(out.dt.tz) == "Europe/Dublin"
    # Same wall clock, different offset (BST = UTC+1 in May).
    assert out.iloc[0].hour == 18
    assert out.iloc[0].minute == 30


def test_parse_naive_local_series_override_tz():
    s = pd.Series(["2026-01-15 09:00:00"])  # winter — UTC offset varies
    out = time_align.parse_naive_local_series(s, tz="Asia/Tokyo")
    assert str(out.dt.tz) == "Asia/Tokyo"
    assert out.iloc[0].hour == 9


def test_parse_naive_local_series_handles_dst_nonexistent():
    """Spring-forward: 01:30 on 2026-03-29 in Europe/Dublin does not exist."""
    s = pd.Series(["2026-03-29 01:30:00"])
    # Should shift forward, not raise.
    out = time_align.parse_naive_local_series(s)
    # The result is tz-aware and points into 02:00+ local.
    assert pd.notna(out.iloc[0])
    assert out.iloc[0].hour >= 2


def test_parse_naive_local_series_handles_dst_ambiguous():
    """Fall-back: 01:30 on 2026-10-25 in Europe/Dublin is ambiguous."""
    s = pd.Series(["2026-10-25 01:30:00"])
    # Configured to map ambiguous to NaT — must not raise.
    out = time_align.parse_naive_local_series(s)
    # Either NaT (configured) or one of the two interpretations — must be a
    # value of compatible type either way.
    assert out.dtype.kind == "M"


# ---------------------------------------------------------------------------
# to_local / to_utc
# ---------------------------------------------------------------------------


def test_to_local_converts_from_utc_to_dublin():
    s = pd.Series([pd.Timestamp("2026-05-23T00:30:00", tz="UTC")])
    out = time_align.to_local(s)
    # 00:30 UTC in May == 01:30 IST (Dublin summer time).
    assert out.iloc[0].hour == 1
    assert out.iloc[0].minute == 30
    assert str(out.dt.tz) == "Europe/Dublin"


def test_to_utc_round_trips():
    s = pd.Series([pd.Timestamp("2026-05-23T01:30:00", tz="Europe/Dublin")])
    out = time_align.to_utc(s)
    assert str(out.dt.tz) == "UTC"
    assert out.iloc[0].hour == 0
    assert out.iloc[0].minute == 30


# ---------------------------------------------------------------------------
# local_date — the cross-midnight case is critical
# ---------------------------------------------------------------------------


def test_local_date_for_utc_late_night_is_next_local_day():
    """23:30 UTC in May → 00:30 next-day local in Dublin (UTC+1)."""
    s = pd.Series([pd.Timestamp("2026-05-23T23:30:00", tz="UTC")])
    out = time_align.local_date(s)
    assert out.iloc[0].day == 24
    assert out.iloc[0].month == 5


def test_local_date_for_naive_local_is_same_day():
    s = pd.Series([pd.Timestamp("2026-05-23T18:00:00")])  # naive
    out = time_align.local_date(s)
    assert out.iloc[0].day == 23


def test_local_date_empty_series():
    out = time_align.local_date(pd.Series([], dtype="datetime64[ns]"))
    assert out.empty


# ---------------------------------------------------------------------------
# Interval math (overlap / union / jaccard)
# ---------------------------------------------------------------------------


def _utc(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


def test_overlap_minutes_basic():
    a = (_utc(2026, 5, 23, 18, 0), _utc(2026, 5, 23, 19, 0))
    b = (_utc(2026, 5, 23, 18, 30), _utc(2026, 5, 23, 19, 30))
    assert time_align.overlap_minutes(*a, *b) == pytest.approx(30.0)


def test_overlap_minutes_no_overlap():
    a = (_utc(2026, 5, 23, 10, 0), _utc(2026, 5, 23, 11, 0))
    b = (_utc(2026, 5, 23, 12, 0), _utc(2026, 5, 23, 13, 0))
    assert time_align.overlap_minutes(*a, *b) == 0.0


def test_overlap_minutes_touching_is_zero():
    a = (_utc(2026, 5, 23, 10, 0), _utc(2026, 5, 23, 11, 0))
    b = (_utc(2026, 5, 23, 11, 0), _utc(2026, 5, 23, 12, 0))
    assert time_align.overlap_minutes(*a, *b) == 0.0


def test_jaccard_full_overlap_is_one():
    a = (_utc(2026, 5, 23, 18, 0), _utc(2026, 5, 23, 19, 0))
    assert time_align.jaccard(*a, *a) == pytest.approx(1.0)


def test_jaccard_no_overlap_is_zero():
    a = (_utc(2026, 5, 23, 10, 0), _utc(2026, 5, 23, 11, 0))
    b = (_utc(2026, 5, 23, 14, 0), _utc(2026, 5, 23, 15, 0))
    assert time_align.jaccard(*a, *b) == 0.0


def test_jaccard_half_overlap():
    a = (_utc(2026, 5, 23, 10, 0), _utc(2026, 5, 23, 11, 0))
    b = (_utc(2026, 5, 23, 10, 30), _utc(2026, 5, 23, 11, 30))
    # overlap = 30 min, union = 90 min -> 1/3
    assert time_align.jaccard(*a, *b) == pytest.approx(1 / 3)


# ---------------------------------------------------------------------------
# daterange
# ---------------------------------------------------------------------------


def test_daterange_inclusive():
    out = list(time_align.daterange("2026-05-20", "2026-05-23"))
    assert len(out) == 4
    assert out[0].date().day == 20
    assert out[-1].date().day == 23
