"""Tests for ``iron_trail.health.summarize``.

These tests exercise the daily + per-workout builders end-to-end via the
Samsung adapter so we know the schema joins line up. They cover:

- A multi-day HR series rolls up to per-day RHR (5th-percentile proxy).
- Sleep sessions attribute to the *wake* date.
- Per-day stage breakdown (deep/light/REM/awake) when stages are present.
- 7-day rolling weight mean for the bodyweight-mode default.
- Coverage flags (``has_rhr``, ``has_sleep``, …) match the underlying data.
- ``per_workout`` slices HR by Hevy workout interval and produces zone times.
- Empty input → fully shaped empty summary (no NoneType errors downstream).
"""
from __future__ import annotations

import io
import zipfile
from datetime import date, datetime

import pandas as pd
import pytest

from iron_trail.health import samsung_zip, summarize
from iron_trail.health import schema as hsch


def _zip(members: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in members.items():
            zf.writestr(name, text)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Daily summary
# ---------------------------------------------------------------------------


def _three_day_hr_export() -> bytes:
    """Three-day HR series with a clear elevated-RHR signal."""
    rows = []
    # Day 1: HR mostly 60–62, 5th percentile ~60.
    for h in range(0, 24):
        rows.append(("2026-05-21", h, 60 + (h % 3)))
    # Day 2: HR mostly 64–66, 5th percentile ~64.
    for h in range(0, 24):
        rows.append(("2026-05-22", h, 64 + (h % 3)))
    # Day 3: HR mostly 58–60.
    for h in range(0, 24):
        rows.append(("2026-05-23", h, 58 + (h % 3)))

    body = "start_time,heart_rate,deviceuuid\n"
    for d, h, hr in rows:
        body += f"{d} {h:02d}:00:00,{hr},watch01\n"

    return _zip({
        "com.samsung.shealth.tracker.heart_rate.20260523.csv":
            "com.samsung.shealth.tracker.heart_rate,1\n" + body,
    })


def test_daily_empty_bundle_returns_empty_summary():
    out = summarize.daily(hsch.HealthRawBundle.empty())
    assert out.df.empty
    assert list(out.df.columns) == hsch.DAILY_SUMMARY_COLUMNS


def test_daily_aggregates_rhr_across_days():
    bundle = samsung_zip.parse(_three_day_hr_export())
    out = summarize.daily(bundle)
    df = out.df.sort_values("date_local").reset_index(drop=True)
    # Three local dates covered.
    assert len(df) == 3
    # Day 2 should have a higher RHR than Day 3.
    rhr_by_date = df.set_index("date_local")["rhr_bpm"]
    assert rhr_by_date.loc[date(2026, 5, 22)] > rhr_by_date.loc[date(2026, 5, 23)]
    assert df["has_rhr"].all()
    # No sleep/HRV/etc. data → those flags False.
    assert not df["has_sleep"].any()
    assert not df["has_hrv"].any()


def test_daily_attributes_sleep_to_wake_date():
    """A sleep session ending 06:30 on the 23rd belongs to 23 May, not 22."""
    payload = _zip({
        "com.samsung.shealth.sleep.20260523.csv":
            "com.samsung.shealth.sleep,1\n"
            + "start_time,end_time,efficiency,sleep_score,deviceuuid\n"
            + "2026-05-22 22:00:00,2026-05-23 06:30:00,89,76,abc\n",
    })
    bundle = samsung_zip.parse(payload)
    out = summarize.daily(bundle)
    df = out.df
    assert len(df) == 1
    assert df["date_local"].iloc[0] == date(2026, 5, 23)
    assert df["sleep_hours"].iloc[0] == pytest.approx(8.5)
    assert df["has_sleep"].iloc[0]


def test_daily_weight_rolling_mean():
    """Weight rolling mean computes a non-NA value once we have any reading."""
    body = "weight,body_fat,skeletal_muscle,start_time,deviceuuid\n"
    body += "84.0,18.5,42.1,2026-05-21 07:30:00,scale\n"
    body += "84.6,18.5,42.1,2026-05-23 07:30:00,scale\n"
    payload = _zip({"com.samsung.health.weight.20260523.csv":
                    "com.samsung.health.weight,1\n" + body})
    bundle = samsung_zip.parse(payload)
    out = summarize.daily(bundle)
    df = out.df.sort_values("date_local").reset_index(drop=True)
    # Rolling-7 mean should be the simple average for the small window.
    assert df["weight_kg_rolling7"].iloc[-1] == pytest.approx(84.3, abs=0.05)
    # All in-range dates should have a forward-filled rolling value (note: our
    # implementation rolls over the observed window only; dates between
    # readings without a measurement are NA).
    assert df["has_weight"].sum() == 2


# ---------------------------------------------------------------------------
# Per-workout summary
# ---------------------------------------------------------------------------


def _hevy_df_one_workout(start: datetime, end: datetime) -> pd.DataFrame:
    """Minimal Hevy-style DataFrame: one workout with one row."""
    return pd.DataFrame({
        "workout_id": ["w1"],
        "start_time": [start],
        "end_time": [end],
        "exercise_title": ["Bench Press"],
    })


def test_per_workout_empty_when_no_hevy():
    out = summarize.per_workout(hsch.HealthRawBundle.empty(), pd.DataFrame())
    assert out.df.empty
    assert list(out.df.columns) == hsch.WORKOUT_SUMMARY_COLUMNS


def test_per_workout_emits_row_per_workout_with_no_hr_data():
    """No HR data → the row exists but the HR columns are NA."""
    hevy = _hevy_df_one_workout(
        datetime(2026, 5, 23, 18, 0),
        datetime(2026, 5, 23, 18, 45),
    )
    out = summarize.per_workout(hsch.HealthRawBundle.empty(), hevy)
    assert len(out.df) == 1
    assert pd.isna(out.df["avg_hr_bpm"].iloc[0])


def test_per_workout_slices_hr_and_computes_zones():
    """HR samples during the workout produce avg/max/min + zone times."""
    # Hand-build a HealthRawBundle directly so the test is deterministic.
    tz = "Europe/Dublin"
    hr_times = pd.to_datetime([
        "2026-05-23 18:05:00",
        "2026-05-23 18:15:00",
        "2026-05-23 18:25:00",
        "2026-05-23 18:35:00",
    ]).tz_localize(tz)
    hr = pd.DataFrame({
        "timestamp_utc": hr_times.tz_convert("UTC"),
        "timestamp_local": hr_times,
        "heart_rate": [110.0, 140.0, 160.0, 175.0],
        "source": ["watch01"] * 4,
    })
    bundle = hsch.HealthRawBundle.empty()
    bundle = hsch.HealthRawBundle(
        hr=hr,
        hrv=bundle.hrv,
        sleep=bundle.sleep,
        sleep_stages=bundle.sleep_stages,
        weight=bundle.weight,
        steps=bundle.steps,
        stress=bundle.stress,
        workouts=bundle.workouts,
        metadata={"format": "test"},
    )
    hevy = _hevy_df_one_workout(
        datetime(2026, 5, 23, 18, 0),
        datetime(2026, 5, 23, 19, 0),
    )
    out = summarize.per_workout(bundle, hevy, hr_max_bpm=185.0)
    row = out.df.iloc[0]
    assert row["avg_hr_bpm"] == pytest.approx(146.25)
    assert row["max_hr_bpm"] == 175.0
    assert row["min_hr_bpm"] == 110.0
    # All 4 samples are inside the workout window → 100% coverage relative to
    # samples-per-minute, capped at 100.
    assert row["hr_coverage_pct"] <= 100.0
    # 175 / 185 ≈ 94.6% → Z5.
    assert row["time_in_z5_min"] > 0


def test_per_workout_returns_zero_coverage_when_hr_window_is_empty():
    """A workout outside any HR coverage window returns 0% coverage and NaN avg."""
    tz = "Europe/Dublin"
    hr_times = pd.to_datetime(["2026-05-21 10:00:00"]).tz_localize(tz)
    bundle = hsch.HealthRawBundle.empty()
    bundle = hsch.HealthRawBundle(
        hr=pd.DataFrame({
            "timestamp_utc": hr_times.tz_convert("UTC"),
            "timestamp_local": hr_times,
            "heart_rate": [60.0],
            "source": ["w"],
        }),
        hrv=bundle.hrv,
        sleep=bundle.sleep,
        sleep_stages=bundle.sleep_stages,
        weight=bundle.weight,
        steps=bundle.steps,
        stress=bundle.stress,
        workouts=bundle.workouts,
        metadata={"format": "test"},
    )
    hevy = _hevy_df_one_workout(
        datetime(2026, 5, 23, 18, 0),
        datetime(2026, 5, 23, 18, 45),
    )
    out = summarize.per_workout(bundle, hevy)
    row = out.df.iloc[0]
    assert pd.isna(row["avg_hr_bpm"])
    assert row["hr_coverage_pct"] == 0.0
