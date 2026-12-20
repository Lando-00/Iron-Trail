"""Page-level metric helpers for the health package.

Thin wrappers that the Overview, Recovery, and Strength pages call directly.
Each function returns either a primitive (for ``ui.mini_metric``) or a small
Plotly chart object. No data parsing or heavy computation — that lives in
``summarize.py`` / ``analytics.py``.
"""
from __future__ import annotations

import pandas as pd

from . import schema as hsch


def last_night_sleep_hours(daily: hsch.HealthDailySummary) -> float | None:
    """Sleep duration in hours for the most recent recorded night, or ``None``."""
    df = daily.df
    if df.empty or "sleep_hours" not in df.columns:
        return None
    valid = df.dropna(subset=["sleep_hours"]).sort_values("date_local")
    if valid.empty:
        return None
    return float(valid["sleep_hours"].iloc[-1])


def latest_rhr_bpm(daily: hsch.HealthDailySummary) -> float | None:
    df = daily.df
    if df.empty or "rhr_bpm" not in df.columns:
        return None
    valid = df.dropna(subset=["rhr_bpm"]).sort_values("date_local")
    if valid.empty:
        return None
    return float(valid["rhr_bpm"].iloc[-1])


def latest_hrv_ms(daily: hsch.HealthDailySummary) -> float | None:
    df = daily.df
    if df.empty or "hrv_ms" not in df.columns:
        return None
    valid = df.dropna(subset=["hrv_ms"]).sort_values("date_local")
    if valid.empty:
        return None
    return float(valid["hrv_ms"].iloc[-1])


def latest_weight_rolling_kg(daily: hsch.HealthDailySummary) -> float | None:
    """Most recent 7-day rolling-mean bodyweight, for the auto-bodyweight flow."""
    df = daily.df
    if df.empty or "weight_kg_rolling7" not in df.columns:
        return None
    valid = df.dropna(subset=["weight_kg_rolling7"]).sort_values("date_local")
    if valid.empty:
        return None
    return float(valid["weight_kg_rolling7"].iloc[-1])


def recent_window(daily: hsch.HealthDailySummary, days: int = 30) -> pd.DataFrame:
    """Slice the daily summary down to the last ``days`` of available data."""
    df = daily.df
    if df.empty:
        return df
    cutoff = pd.to_datetime(df["date_local"]).max() - pd.Timedelta(days=days)
    return df[pd.to_datetime(df["date_local"]) >= cutoff].copy()
