"""Tests for ``iron_trail.health.analytics``.

These tests pin the recovery-flag thresholds and the coverage/confidence
contract. The Coach summary block relies on this being deterministic.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from iron_trail.health import analytics
from iron_trail.health import schema as hsch


def _daily_from_rows(rows: list[dict]) -> hsch.HealthDailySummary:
    """Build a HealthDailySummary from a list of dict rows.

    Fills missing canonical columns with NA so callers only have to specify
    the metrics under test.
    """
    df = pd.DataFrame(rows)
    for col in hsch.DAILY_SUMMARY_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA
    # Coverage flags follow from data presence — derive them here.
    df["has_rhr"] = df["rhr_bpm"].notna()
    df["has_hrv"] = df["hrv_ms"].notna()
    df["has_sleep"] = df["sleep_hours"].notna()
    df["has_steps"] = df["steps"].notna()
    df["has_stress"] = df["stress_avg"].notna()
    df["has_weight"] = df["weight_kg"].notna()
    return hsch.HealthDailySummary(df=df[hsch.DAILY_SUMMARY_COLUMNS])


def _row(d: date, **values) -> dict:
    return {"date_local": d, **values}


def test_empty_daily_returns_low_confidence_snapshot():
    snap = analytics.recovery_snapshot(
        hsch.HealthDailySummary.empty(),
        date(2026, 5, 17),
        date(2026, 5, 23),
    )
    assert snap.rhr_avg_bpm is None
    assert snap.recovery_flags == []
    assert snap.confidence == "low"


def test_rhr_status_elevated_when_delta_exceeds_threshold():
    """Baseline of 56, current 60 → +4 bpm → elevated."""
    rows = []
    # Baseline window: 28 prior days at ~56 bpm.
    base = date(2026, 4, 15)
    for d in range(28):
        rows.append(_row(base + timedelta(days=d), rhr_bpm=56.0))
    # Current window: 7 days at ~60 bpm.
    window_start = base + timedelta(days=28)
    for d in range(7):
        rows.append(_row(window_start + timedelta(days=d), rhr_bpm=60.0))

    daily = _daily_from_rows(rows)
    snap = analytics.recovery_snapshot(
        daily, window_start, window_start + timedelta(days=6),
    )
    assert snap.rhr_status == "elevated"
    assert snap.rhr_delta_bpm == 4.0
    assert "RHR elevated" in snap.recovery_flags


def test_rhr_status_very_elevated_at_extreme_delta():
    rows = []
    base = date(2026, 4, 15)
    for d in range(28):
        rows.append(_row(base + timedelta(days=d), rhr_bpm=56.0))
    window_start = base + timedelta(days=28)
    for d in range(7):
        rows.append(_row(window_start + timedelta(days=d), rhr_bpm=66.0))

    daily = _daily_from_rows(rows)
    snap = analytics.recovery_snapshot(
        daily, window_start, window_start + timedelta(days=6),
    )
    assert snap.rhr_status == "very_elevated"
    assert "RHR very elevated" in snap.recovery_flags


def test_hrv_status_below_baseline_on_pct_drop():
    """Baseline 50 ms, current 42 ms → −16% → below_baseline."""
    rows = []
    base = date(2026, 4, 15)
    for d in range(28):
        rows.append(_row(base + timedelta(days=d), hrv_ms=50.0))
    window_start = base + timedelta(days=28)
    for d in range(7):
        rows.append(_row(window_start + timedelta(days=d), hrv_ms=42.0))

    daily = _daily_from_rows(rows)
    snap = analytics.recovery_snapshot(
        daily, window_start, window_start + timedelta(days=6),
    )
    assert snap.hrv_status == "below_baseline"
    assert snap.hrv_delta_pct < 0
    assert "HRV below baseline" in snap.recovery_flags


def test_sleep_status_short_under_threshold():
    rows = [_row(date(2026, 5, 17) + timedelta(days=d), sleep_hours=6.0)
            for d in range(7)]
    daily = _daily_from_rows(rows)
    snap = analytics.recovery_snapshot(daily, date(2026, 5, 17), date(2026, 5, 23))
    assert snap.sleep_status == "short"
    assert "Sleep short" in snap.recovery_flags


def test_sleep_status_very_short():
    rows = [_row(date(2026, 5, 17) + timedelta(days=d), sleep_hours=5.0)
            for d in range(7)]
    daily = _daily_from_rows(rows)
    snap = analytics.recovery_snapshot(daily, date(2026, 5, 17), date(2026, 5, 23))
    assert snap.sleep_status == "very_short"
    assert "Sleep very short" in snap.recovery_flags


def test_normal_status_has_no_flags():
    """Stable RHR, normal HRV, ample sleep → no flags."""
    rows = []
    base = date(2026, 4, 15)
    for d in range(28):
        rows.append(_row(
            base + timedelta(days=d),
            rhr_bpm=58.0, hrv_ms=48.0, sleep_hours=8.0,
        ))
    window_start = base + timedelta(days=28)
    for d in range(7):
        rows.append(_row(
            window_start + timedelta(days=d),
            rhr_bpm=58.5, hrv_ms=49.0, sleep_hours=7.8,
        ))
    daily = _daily_from_rows(rows)
    snap = analytics.recovery_snapshot(
        daily, window_start, window_start + timedelta(days=6),
    )
    assert snap.recovery_flags == []
    assert snap.rhr_status == "normal"
    assert snap.hrv_status == "normal"
    assert snap.sleep_status == "normal"


def test_confidence_high_with_full_coverage():
    rows = [_row(date(2026, 5, 17) + timedelta(days=d),
                 rhr_bpm=58.0, sleep_hours=7.5)
            for d in range(7)]
    daily = _daily_from_rows(rows)
    snap = analytics.recovery_snapshot(daily, date(2026, 5, 17), date(2026, 5, 23))
    assert snap.confidence == "high"


def test_confidence_low_with_sparse_coverage():
    """Only 1 RHR day and 0 sleep days out of 7 → low confidence."""
    rows = [
        _row(date(2026, 5, 17), rhr_bpm=58.0),  # one RHR day
        # All other days have no data — but they still need to exist in df.
    ]
    for d in range(1, 7):
        rows.append(_row(date(2026, 5, 17) + timedelta(days=d)))
    daily = _daily_from_rows(rows)
    snap = analytics.recovery_snapshot(daily, date(2026, 5, 17), date(2026, 5, 23))
    assert snap.confidence == "low"
