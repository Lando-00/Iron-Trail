"""Canonical schema for the health package.

Defines column names for each raw long-format DataFrame plus the three
dataclasses that bundle the parsed data through the pipeline:

- :class:`HealthRawBundle` — straight from the export adapter
- :class:`HealthDailySummary` — derived per-day rollup (one row per local date)
- :class:`HealthWorkoutSummary` — derived per Hevy workout_id

Column lists are exported as module-level constants so adapters and tests
can assert against them without importing the dataclass.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

import pandas as pd


# ---------------------------------------------------------------------------
# Raw long-format column schemas
# ---------------------------------------------------------------------------

# Heart-rate samples. One row per measurement. Samsung Health emits these
# every few minutes when the watch is worn, and at finer cadence during
# workouts. The ``source`` column identifies the device / app of origin.
RAW_HR_COLUMNS = ["timestamp_utc", "timestamp_local", "heart_rate", "source"]

# Heart-rate variability. Derived overnight by Samsung from sleep periods,
# reported as RMSSD in milliseconds.
RAW_HRV_COLUMNS = ["timestamp_utc", "timestamp_local", "rmssd_ms", "source"]

# Sleep sessions. One row per night's main sleep, plus naps.
RAW_SLEEP_COLUMNS = [
    "start_utc",
    "end_utc",
    "start_local",
    "end_local",
    "duration_min",
    "efficiency_pct",
    "sleep_score",
    "source",
]

# Per-stage breakdown within sleep sessions.
RAW_SLEEP_STAGE_COLUMNS = [
    "session_start_utc",
    "stage_start_utc",
    "stage_end_utc",
    "stage",  # one of {"awake", "light", "deep", "rem"}
    "duration_min",
]

# Body weight samples. Typically once per BIA scale read or manual entry.
RAW_WEIGHT_COLUMNS = [
    "timestamp_utc",
    "timestamp_local",
    "weight_kg",
    "body_fat_pct",
    "muscle_mass_kg",
    "source",
]

# Daily step rollup (Samsung's own daily aggregation — granular intraday steps
# are too noisy to be useful at IronTrail's grain).
RAW_STEPS_COLUMNS = [
    "date_local",
    "step_count",
    "active_time_min",
    "distance_m",
    "calorie",
]

# Stress score timeseries (0–100, higher = more sympathetic activation).
RAW_STRESS_COLUMNS = [
    "timestamp_utc",
    "timestamp_local",
    "score",
    "tag",
]

# Auto-detected workouts from the watch (walks, runs, cycling, plus gym
# sessions that overlap with Hevy logs and need reconciliation).
RAW_WORKOUTS_COLUMNS = [
    "start_utc",
    "end_utc",
    "start_local",
    "end_local",
    "duration_min",
    "exercise_type",        # int — Samsung's enum
    "exercise_type_name",   # str — joined label
    "calorie",
    "distance_m",
    "mean_heart_rate",
    "max_heart_rate",
    "source",
]


# ---------------------------------------------------------------------------
# Bodyweight mode enum
# ---------------------------------------------------------------------------


class BodyweightMode(str, Enum):
    """How IronTrail picks the bodyweight value for load calculations.

    - ``MANUAL`` — use the sidebar number input only. Current default behaviour.
    - ``HEALTH_DEFAULT`` — sidebar default = most-recent rolling 7-day mean from
      the loaded Samsung weight samples. Per-workout load calc still uses a
      single scalar (the latest mean). No historical analytics change.
    - ``HEALTH_BACKFILL`` — per-workout load uses the rolling 7-day mean at
      that workout's date. Historical e1RM + volume for bodyweight exercises
      may shift. Surfaces a warning in the UI.
    """

    MANUAL = "manual"
    HEALTH_DEFAULT = "health_default"
    HEALTH_BACKFILL = "health_backfill"


# ---------------------------------------------------------------------------
# Bundle dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HealthRawBundle:
    """Raw long-format DataFrames straight from a health export.

    Each field is a DataFrame matching the corresponding ``RAW_*_COLUMNS``
    schema. Missing metrics (e.g. an export with no HRV data) are represented
    as empty DataFrames with the correct columns, never as ``None``.

    The ``metadata`` field carries adapter-specific provenance: export
    timestamp, source-app version, locale, file count, count of unrecognised
    columns, etc. It is purely informational — never consumed by analytics.
    """

    hr: pd.DataFrame
    hrv: pd.DataFrame
    sleep: pd.DataFrame
    sleep_stages: pd.DataFrame
    weight: pd.DataFrame
    steps: pd.DataFrame
    stress: pd.DataFrame
    workouts: pd.DataFrame
    metadata: dict = field(default_factory=dict)

    def is_empty(self) -> bool:
        """True if every metric DataFrame has zero rows."""
        return all(
            getattr(self, name).empty
            for name in (
                "hr",
                "hrv",
                "sleep",
                "sleep_stages",
                "weight",
                "steps",
                "stress",
                "workouts",
            )
        )

    @classmethod
    def empty(cls) -> "HealthRawBundle":
        """Construct a bundle with the right shape but no data.

        Useful as a sentinel when no health export is loaded, so downstream
        code can use the same access patterns without branching on ``None``.
        """
        def empty_df(cols: list[str]) -> pd.DataFrame:
            return pd.DataFrame({c: pd.Series(dtype="object") for c in cols})

        return cls(
            hr=empty_df(RAW_HR_COLUMNS),
            hrv=empty_df(RAW_HRV_COLUMNS),
            sleep=empty_df(RAW_SLEEP_COLUMNS),
            sleep_stages=empty_df(RAW_SLEEP_STAGE_COLUMNS),
            weight=empty_df(RAW_WEIGHT_COLUMNS),
            steps=empty_df(RAW_STEPS_COLUMNS),
            stress=empty_df(RAW_STRESS_COLUMNS),
            workouts=empty_df(RAW_WORKOUTS_COLUMNS),
            metadata={"format": "empty"},
        )


# Daily-summary schema. One row per ``date_local``.
DAILY_SUMMARY_COLUMNS = [
    "date_local",
    "rhr_bpm",                # min HR during sleep, or 5th-percentile if no sleep
    "hrv_ms",                 # mean overnight RMSSD
    "sleep_hours",
    "sleep_efficiency_pct",
    "deep_sleep_hours",
    "rem_sleep_hours",
    "light_sleep_hours",
    "awake_minutes",
    "steps",
    "stress_avg",
    "weight_kg",              # most recent same-day reading, else NaN
    "weight_kg_rolling7",     # 7-day trailing mean
    # Coverage / data-quality flags (booleans). True = metric has data for this day.
    "has_rhr",
    "has_hrv",
    "has_sleep",
    "has_steps",
    "has_stress",
    "has_weight",
]


@dataclass(frozen=True)
class HealthDailySummary:
    """Per-day rollup of recovery + activity metrics.

    This is the canonical table the Recovery page, Overview cards, and the
    Coach summary block all consume. Built by ``summarize.daily`` from a
    :class:`HealthRawBundle`. Cached on the raw bundle's hash.
    """

    df: pd.DataFrame  # columns := DAILY_SUMMARY_COLUMNS

    @classmethod
    def empty(cls) -> "HealthDailySummary":
        return cls(df=pd.DataFrame({c: pd.Series(dtype="object") for c in DAILY_SUMMARY_COLUMNS}))


# Per-workout summary schema. One row per Hevy ``workout_id``.
WORKOUT_SUMMARY_COLUMNS = [
    "workout_id",
    "avg_hr_bpm",
    "max_hr_bpm",
    "min_hr_bpm",
    "hr_coverage_pct",        # share of workout minutes with at least 1 HR sample
    "time_in_z1_min",
    "time_in_z2_min",
    "time_in_z3_min",
    "time_in_z4_min",
    "time_in_z5_min",
    "samsung_workout_match",  # None / "matched" / "possible_match" / "unmatched"
    "samsung_workout_id",     # link into the raw_bundle.workouts row, if matched
]


@dataclass(frozen=True)
class HealthWorkoutSummary:
    """Per-Hevy-workout HR aggregates and Samsung-workout reconciliation.

    Built by ``summarize.per_workout`` from a :class:`HealthRawBundle` + a
    cleaned Hevy DataFrame. Cached on the joint hash.
    """

    df: pd.DataFrame  # columns := WORKOUT_SUMMARY_COLUMNS

    @classmethod
    def empty(cls) -> "HealthWorkoutSummary":
        return cls(df=pd.DataFrame({c: pd.Series(dtype="object") for c in WORKOUT_SUMMARY_COLUMNS}))
