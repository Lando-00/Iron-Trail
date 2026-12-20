"""Health-data ingestion and analysis for IronTrail.

The ``iron_trail.health`` package adds wearable / health-platform data
alongside the Hevy workout data the rest of the app consumes. Module name is
generic on purpose — Samsung Health is the only supported source today, but
the public API is shaped so Apple Health / Garmin / Health Connect adapters
can slot in next to ``samsung_zip`` without page-level changes.

Public surface
==============

- :class:`HealthRawBundle` — raw normalized DataFrames straight from an export.
- :class:`HealthDailySummary` — one row per local date (RHR, HRV, sleep, …).
- :class:`HealthWorkoutSummary` — one row per Hevy ``workout_id`` (avg HR, …).
- :func:`load_health` — high-level entry point: bytes / Path → ``HealthRawBundle``.

The three-tier split exists because Galaxy Watch 5 Pro exports can contain
500 k+ raw HR samples; we parse those once and aggregate to daily / per-workout
tables that the Streamlit pages actually render.
"""
from __future__ import annotations

from .schema import (
    HealthRawBundle,
    HealthDailySummary,
    HealthWorkoutSummary,
    BodyweightMode,
    RAW_HR_COLUMNS,
    RAW_HRV_COLUMNS,
    RAW_SLEEP_COLUMNS,
    RAW_SLEEP_STAGE_COLUMNS,
    RAW_WEIGHT_COLUMNS,
    RAW_STEPS_COLUMNS,
    RAW_STRESS_COLUMNS,
    RAW_WORKOUTS_COLUMNS,
)

__all__ = [
    "HealthRawBundle",
    "HealthDailySummary",
    "HealthWorkoutSummary",
    "BodyweightMode",
    "load_health",
    "RAW_HR_COLUMNS",
    "RAW_HRV_COLUMNS",
    "RAW_SLEEP_COLUMNS",
    "RAW_SLEEP_STAGE_COLUMNS",
    "RAW_WEIGHT_COLUMNS",
    "RAW_STEPS_COLUMNS",
    "RAW_STRESS_COLUMNS",
    "RAW_WORKOUTS_COLUMNS",
]


def load_health(source, *, format: str | None = None) -> HealthRawBundle:
    """Load a health export from any supported source.

    Parameters
    ----------
    source
        A ``Path``, ``str``, or bytes-like object pointing at a Samsung Health
        ``.zip`` export or a Health Sync premium CSV bundle.
    format
        ``"samsung_zip"`` or ``"healthsync_csv"``. When ``None`` the format is
        auto-detected from the source contents.

    Returns
    -------
    HealthRawBundle
        Raw normalized DataFrames. Pass to ``summarize.daily`` /
        ``summarize.per_workout`` for the aggregated tables most pages consume.
    """
    # Imported lazily so importing the package doesn't pull every adapter.
    from . import ingest

    return ingest.load_health(source, format=format)
