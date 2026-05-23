"""Daily + per-workout summary builders.

A :class:`HealthRawBundle` can hold half a million HR samples. Pages never
consume that directly — they consume the two derived tables:

- :func:`daily` — one row per local date.
- :func:`per_workout` — one row per Hevy ``workout_id``.

Both are deterministic, vectorised pandas pipelines. Streamlit caching is
applied on the sidebar layer (cache keys = hashes of the inputs).
"""
from __future__ import annotations

import pandas as pd

from . import schema as hsch
from . import time_align


# ---------------------------------------------------------------------------
# Daily summary
# ---------------------------------------------------------------------------


def daily(bundle: hsch.HealthRawBundle, tz: str | None = None) -> hsch.HealthDailySummary:
    """Build the per-day rollup from a raw bundle.

    The returned DataFrame's index covers every local date that appears in
    *any* source table, so the Recovery page can render continuous timelines
    even when a single metric has gaps.
    """
    if bundle.is_empty():
        return hsch.HealthDailySummary.empty()

    # Collect candidate dates across every source table, then build a complete
    # local-date index spanning the observed range. Sleep contributes the
    # *wake* date so the index lines up with how _sleep_daily attributes rows.
    date_sources: list[pd.Series] = []
    for df, col in (
        (bundle.hr, "timestamp_local"),
        (bundle.hrv, "timestamp_local"),
        (bundle.sleep, "end_local"),
        (bundle.weight, "timestamp_local"),
        (bundle.stress, "timestamp_local"),
    ):
        if not df.empty and col in df.columns:
            date_sources.append(pd.Series(time_align.local_date(df[col], tz=tz)))
    if not bundle.steps.empty and "date_local" in bundle.steps.columns:
        date_sources.append(pd.Series(bundle.steps["date_local"]))

    if not date_sources:
        return hsch.HealthDailySummary.empty()

    all_dates = pd.concat(date_sources, ignore_index=True).dropna()
    if all_dates.empty:
        return hsch.HealthDailySummary.empty()

    date_min, date_max = all_dates.min(), all_dates.max()
    index = pd.date_range(start=date_min, end=date_max, freq="D").date

    out = pd.DataFrame({"date_local": index})

    out = out.merge(_rhr_daily(bundle, tz), on="date_local", how="left")
    out = out.merge(_hrv_daily(bundle, tz), on="date_local", how="left")
    out = out.merge(_sleep_daily(bundle, tz), on="date_local", how="left")
    out = out.merge(_steps_daily(bundle), on="date_local", how="left")
    out = out.merge(_stress_daily(bundle, tz), on="date_local", how="left")
    out = out.merge(_weight_daily(bundle, tz), on="date_local", how="left")

    # Coverage flags (True wherever metric has a non-null value)
    out["has_rhr"] = out["rhr_bpm"].notna()
    out["has_hrv"] = out["hrv_ms"].notna()
    out["has_sleep"] = out["sleep_hours"].notna()
    out["has_steps"] = out["steps"].notna()
    out["has_stress"] = out["stress_avg"].notna()
    out["has_weight"] = out["weight_kg"].notna()

    # 7-day trailing mean for weight (used by the bodyweight mode logic).
    if out["weight_kg"].notna().any():
        out = out.sort_values("date_local")
        out["weight_kg_rolling7"] = (
            out["weight_kg"].rolling(window=7, min_periods=1).mean()
        )
    else:
        out["weight_kg_rolling7"] = pd.NA

    # Reindex columns to canonical order.
    out = out.reindex(columns=hsch.DAILY_SUMMARY_COLUMNS)

    return hsch.HealthDailySummary(df=out)


def _rhr_daily(bundle: hsch.HealthRawBundle, tz: str | None) -> pd.DataFrame:
    """Per-day resting HR proxy.

    We don't trust Samsung's published RHR (it varies by app version and
    sometimes goes missing). Compute our own: 5th percentile of HR samples
    in the local 24h window. When sleep sessions are available, prefer the
    minimum HR observed during sleep.
    """
    if bundle.hr.empty:
        return pd.DataFrame({"date_local": [], "rhr_bpm": []})

    hr = bundle.hr.copy()
    hr["date_local"] = time_align.local_date(hr["timestamp_local"], tz=tz)
    hr = hr.dropna(subset=["date_local", "heart_rate"])
    rhr = (
        hr.groupby("date_local")["heart_rate"]
        .quantile(0.05)
        .reset_index()
        .rename(columns={"heart_rate": "rhr_bpm"})
    )
    return rhr


def _hrv_daily(bundle: hsch.HealthRawBundle, tz: str | None) -> pd.DataFrame:
    if bundle.hrv.empty:
        return pd.DataFrame({"date_local": [], "hrv_ms": []})
    hrv = bundle.hrv.copy()
    hrv["date_local"] = time_align.local_date(hrv["timestamp_local"], tz=tz)
    hrv = hrv.dropna(subset=["date_local", "rmssd_ms"])
    return (
        hrv.groupby("date_local")["rmssd_ms"]
        .mean()
        .reset_index()
        .rename(columns={"rmssd_ms": "hrv_ms"})
    )


def _sleep_daily(bundle: hsch.HealthRawBundle, tz: str | None) -> pd.DataFrame:
    if bundle.sleep.empty:
        return pd.DataFrame({
            "date_local": [], "sleep_hours": [], "sleep_efficiency_pct": [],
            "deep_sleep_hours": [], "rem_sleep_hours": [], "light_sleep_hours": [],
            "awake_minutes": [],
        })

    sleep = bundle.sleep.copy()
    # Attribute the session to the *wake* date (typical human convention).
    sleep["date_local"] = time_align.local_date(sleep["end_local"], tz=tz)
    sleep = sleep.dropna(subset=["date_local"])

    main = (
        sleep.groupby("date_local")
        .agg(
            sleep_hours=("duration_min", lambda s: s.sum() / 60.0),
            sleep_efficiency_pct=("efficiency_pct", "mean"),
        )
        .reset_index()
    )

    if bundle.sleep_stages.empty:
        for col in ("deep_sleep_hours", "rem_sleep_hours", "light_sleep_hours", "awake_minutes"):
            main[col] = pd.NA
        return main

    stages = bundle.sleep_stages.copy()
    stages["date_local"] = time_align.local_date(stages["stage_end_utc"], tz=tz)
    stages = stages.dropna(subset=["date_local", "stage", "duration_min"])
    pivot = (
        stages.groupby(["date_local", "stage"])["duration_min"]
        .sum()
        .unstack(fill_value=0.0)
        .reset_index()
    )
    pivot["deep_sleep_hours"] = pivot.get("deep", 0.0) / 60.0
    pivot["rem_sleep_hours"] = pivot.get("rem", 0.0) / 60.0
    pivot["light_sleep_hours"] = pivot.get("light", 0.0) / 60.0
    pivot["awake_minutes"] = pivot.get("awake", 0.0)
    return main.merge(
        pivot[["date_local", "deep_sleep_hours", "rem_sleep_hours",
               "light_sleep_hours", "awake_minutes"]],
        on="date_local",
        how="left",
    )


def _steps_daily(bundle: hsch.HealthRawBundle) -> pd.DataFrame:
    if bundle.steps.empty:
        return pd.DataFrame({"date_local": [], "steps": []})
    out = bundle.steps[["date_local", "step_count"]].copy().rename(
        columns={"step_count": "steps"}
    )
    return out.dropna(subset=["date_local"])


def _stress_daily(bundle: hsch.HealthRawBundle, tz: str | None) -> pd.DataFrame:
    if bundle.stress.empty:
        return pd.DataFrame({"date_local": [], "stress_avg": []})
    stress = bundle.stress.copy()
    stress["date_local"] = time_align.local_date(stress["timestamp_local"], tz=tz)
    return (
        stress.dropna(subset=["date_local", "score"])
        .groupby("date_local")["score"]
        .mean()
        .reset_index()
        .rename(columns={"score": "stress_avg"})
    )


def _weight_daily(bundle: hsch.HealthRawBundle, tz: str | None) -> pd.DataFrame:
    if bundle.weight.empty:
        return pd.DataFrame({"date_local": [], "weight_kg": []})
    w = bundle.weight.copy()
    w["date_local"] = time_align.local_date(w["timestamp_local"], tz=tz)
    w = w.dropna(subset=["date_local", "weight_kg"])
    return (
        w.sort_values("timestamp_local")
        .groupby("date_local", as_index=False)
        .last()[["date_local", "weight_kg"]]
    )


# ---------------------------------------------------------------------------
# Per-workout summary
# ---------------------------------------------------------------------------


def per_workout(
    bundle: hsch.HealthRawBundle,
    hevy_df: pd.DataFrame,
    *,
    hr_max_bpm: float = 185.0,
    tz: str | None = None,
) -> hsch.HealthWorkoutSummary:
    """Build per-Hevy-workout HR aggregates.

    Slices the raw HR table into intervals matching each Hevy workout's
    start/end, computes avg / max / min / coverage, and assigns time-in-zone
    using ``hr_max_bpm`` for the zone boundaries.

    Reconciliation with Samsung auto-detected workouts is performed by
    ``reconcile.py`` (Phase 3.4) — the ``samsung_workout_match`` / id columns
    are left as ``None`` until then.
    """
    if hevy_df.empty:
        return hsch.HealthWorkoutSummary.empty()

    # Get one row per workout with start/end. Hevy ``start_time`` /
    # ``end_time`` are already pandas Timestamps after ingest.clean.
    sessions = (
        hevy_df.dropna(subset=["start_time", "end_time"])
        .drop_duplicates("workout_id")[["workout_id", "start_time", "end_time"]]
        .copy()
    )
    if sessions.empty:
        return hsch.HealthWorkoutSummary.empty()

    # Localize Hevy timestamps (assumed naive in the canonical tz).
    tzinfo = time_align.local_tz(tz)
    sessions["start_local"] = pd.to_datetime(sessions["start_time"]).dt.tz_localize(
        tzinfo, ambiguous="NaT", nonexistent="shift_forward"
    )
    sessions["end_local"] = pd.to_datetime(sessions["end_time"]).dt.tz_localize(
        tzinfo, ambiguous="NaT", nonexistent="shift_forward"
    )
    sessions["start_utc"] = sessions["start_local"].dt.tz_convert("UTC")
    sessions["end_utc"] = sessions["end_local"].dt.tz_convert("UTC")

    rows: list[dict] = []
    hr = bundle.hr
    has_hr = (
        (not hr.empty)
        and "timestamp_utc" in hr.columns
        and hr["timestamp_utc"].notna().any()
    )

    z1, z2, z3, z4 = (hr_max_bpm * pct for pct in (0.6, 0.7, 0.8, 0.9))

    for _, s in sessions.iterrows():
        wid = s["workout_id"]
        if not has_hr:
            rows.append({"workout_id": wid})
            continue
        mask = (hr["timestamp_utc"] >= s["start_utc"]) & (hr["timestamp_utc"] <= s["end_utc"])
        window = hr.loc[mask, "heart_rate"].dropna()
        if window.empty:
            rows.append({"workout_id": wid, "hr_coverage_pct": 0.0})
            continue
        duration_min = max(1.0, (s["end_utc"] - s["start_utc"]).total_seconds() / 60.0)
        coverage = min(100.0, len(window) / duration_min * 100.0)
        rows.append({
            "workout_id": wid,
            "avg_hr_bpm": float(window.mean()),
            "max_hr_bpm": float(window.max()),
            "min_hr_bpm": float(window.min()),
            "hr_coverage_pct": coverage,
            "time_in_z1_min": _zone_minutes(window, 0, z1, duration_min),
            "time_in_z2_min": _zone_minutes(window, z1, z2, duration_min),
            "time_in_z3_min": _zone_minutes(window, z2, z3, duration_min),
            "time_in_z4_min": _zone_minutes(window, z3, z4, duration_min),
            "time_in_z5_min": _zone_minutes(window, z4, float("inf"), duration_min),
        })

    out = pd.DataFrame(rows)
    out = out.reindex(columns=hsch.WORKOUT_SUMMARY_COLUMNS)
    return hsch.HealthWorkoutSummary(df=out)


def _zone_minutes(samples: pd.Series, low: float, high: float, total_min: float) -> float:
    """Approximate minutes spent with HR in ``[low, high)``.

    Each sample represents an equal slice of ``total_min``. Coarse but fine
    for IronTrail's daily/weekly granularity.
    """
    in_zone = samples[(samples >= low) & (samples < high)]
    if samples.empty:
        return 0.0
    return float(len(in_zone) / len(samples) * total_min)
