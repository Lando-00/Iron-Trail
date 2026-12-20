"""Recovery analytics: baselines, status, and rule-based flags.

This is deliberately *not* a single composite "recovery score". MVP shows
raw trends + a set of clear, named flags that the Coach LLM can reference
without inventing numbers:

- ``rhr_status``: ``normal`` / ``elevated`` / ``very_elevated``
- ``hrv_status``: ``normal`` / ``below_baseline`` / ``well_below_baseline``
- ``sleep_status``: ``normal`` / ``short`` / ``very_short``

Each status is derived from a 28-day rolling-median baseline plus a delta
threshold. Thresholds live as module-level constants so they're inspectable
and tweakable.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from . import schema as hsch


# Threshold constants — tweak with intent.
RHR_ELEVATED_DELTA_BPM = 3.0
RHR_VERY_ELEVATED_DELTA_BPM = 7.0
HRV_BELOW_PCT = -10.0
HRV_WELL_BELOW_PCT = -25.0
SLEEP_SHORT_HOURS = 6.5
SLEEP_VERY_SHORT_HOURS = 5.5
BASELINE_WINDOW_DAYS = 28


@dataclass(frozen=True)
class RecoverySnapshot:
    """Recovery view over a window of days, ready for the Coach summary."""

    rhr_avg_bpm: float | None
    rhr_baseline_bpm: float | None
    rhr_delta_bpm: float | None
    rhr_status: str | None
    hrv_avg_ms: float | None
    hrv_baseline_ms: float | None
    hrv_delta_pct: float | None
    hrv_status: str | None
    sleep_avg_hours: float | None
    sleep_efficiency_pct: float | None
    sleep_status: str | None
    stress_avg: float | None
    recovery_flags: list[str]
    coverage: dict[str, int]
    confidence: str  # "high" | "medium" | "low"


def _opt_float(s) -> float | None:
    if hasattr(s, "dropna"):
        clean = s.dropna()
        if clean.empty:
            return None
        val = pd.to_numeric(clean, errors="coerce").mean()
    else:
        val = s
    if val is None or pd.isna(val):
        return None
    return float(val)


def recovery_snapshot(
    daily: hsch.HealthDailySummary,
    window_start,
    window_end,
) -> RecoverySnapshot:
    """Compute a recovery snapshot for the inclusive ``[window_start, window_end]`` range.

    Baseline = rolling median of the prior ``BASELINE_WINDOW_DAYS`` *before*
    ``window_start`` to avoid leakage from the window into its own baseline.
    """
    df = daily.df
    if df.empty or "date_local" not in df.columns:
        return _empty_snapshot()

    win = df[(df["date_local"] >= window_start) & (df["date_local"] <= window_end)]
    if win.empty:
        return _empty_snapshot()

    baseline_start = pd.Timestamp(window_start) - pd.Timedelta(days=BASELINE_WINDOW_DAYS)
    base = df[(df["date_local"] >= baseline_start.date()) & (df["date_local"] < window_start)]

    rhr_avg = _opt_float(win["rhr_bpm"])
    rhr_base = _opt_float(base["rhr_bpm"]) if not base.empty else None
    rhr_delta = rhr_avg - rhr_base if (rhr_avg is not None and rhr_base is not None) else None
    rhr_status = _rhr_status(rhr_delta)

    hrv_avg = _opt_float(win["hrv_ms"])
    hrv_base = _opt_float(base["hrv_ms"]) if not base.empty else None
    hrv_delta_pct = None
    if hrv_avg is not None and hrv_base and hrv_base > 0:
        hrv_delta_pct = (hrv_avg - hrv_base) / hrv_base * 100.0
    hrv_status = _hrv_status(hrv_delta_pct)

    sleep_avg = _opt_float(win["sleep_hours"])
    sleep_eff = _opt_float(win["sleep_efficiency_pct"])
    sleep_status = _sleep_status(sleep_avg)

    stress_avg = _opt_float(win["stress_avg"])

    flags = _flags(rhr_status, hrv_status, sleep_status)
    coverage = {
        "rhr_days": int(win["has_rhr"].sum()) if "has_rhr" in win.columns else 0,
        "hrv_days": int(win["has_hrv"].sum()) if "has_hrv" in win.columns else 0,
        "sleep_days": int(win["has_sleep"].sum()) if "has_sleep" in win.columns else 0,
        "stress_days": int(win["has_stress"].sum()) if "has_stress" in win.columns else 0,
        "weight_days": int(win["has_weight"].sum()) if "has_weight" in win.columns else 0,
    }
    confidence = _confidence(coverage, window_size=len(win))

    return RecoverySnapshot(
        rhr_avg_bpm=rhr_avg,
        rhr_baseline_bpm=rhr_base,
        rhr_delta_bpm=rhr_delta,
        rhr_status=rhr_status,
        hrv_avg_ms=hrv_avg,
        hrv_baseline_ms=hrv_base,
        hrv_delta_pct=hrv_delta_pct,
        hrv_status=hrv_status,
        sleep_avg_hours=sleep_avg,
        sleep_efficiency_pct=sleep_eff,
        sleep_status=sleep_status,
        stress_avg=stress_avg,
        recovery_flags=flags,
        coverage=coverage,
        confidence=confidence,
    )


def _rhr_status(delta_bpm: float | None) -> str | None:
    if delta_bpm is None:
        return None
    if delta_bpm >= RHR_VERY_ELEVATED_DELTA_BPM:
        return "very_elevated"
    if delta_bpm >= RHR_ELEVATED_DELTA_BPM:
        return "elevated"
    return "normal"


def _hrv_status(delta_pct: float | None) -> str | None:
    if delta_pct is None:
        return None
    if delta_pct <= HRV_WELL_BELOW_PCT:
        return "well_below_baseline"
    if delta_pct <= HRV_BELOW_PCT:
        return "below_baseline"
    return "normal"


def _sleep_status(avg_hours: float | None) -> str | None:
    if avg_hours is None:
        return None
    if avg_hours < SLEEP_VERY_SHORT_HOURS:
        return "very_short"
    if avg_hours < SLEEP_SHORT_HOURS:
        return "short"
    return "normal"


def _flags(rhr_status, hrv_status, sleep_status) -> list[str]:
    out: list[str] = []
    if rhr_status in ("elevated", "very_elevated"):
        out.append(f"RHR {rhr_status.replace('_', ' ')}")
    if hrv_status in ("below_baseline", "well_below_baseline"):
        out.append(f"HRV {hrv_status.replace('_', ' ')}")
    if sleep_status in ("short", "very_short"):
        out.append(f"Sleep {sleep_status.replace('_', ' ')}")
    return out


def _confidence(coverage: dict[str, int], window_size: int) -> str:
    """High when we have >=70% coverage on RHR + sleep; medium >=40%; else low."""
    if window_size <= 0:
        return "low"
    key_cov = (coverage.get("rhr_days", 0) + coverage.get("sleep_days", 0)) / (2 * window_size)
    if key_cov >= 0.7:
        return "high"
    if key_cov >= 0.4:
        return "medium"
    return "low"


def _empty_snapshot() -> RecoverySnapshot:
    return RecoverySnapshot(
        rhr_avg_bpm=None,
        rhr_baseline_bpm=None,
        rhr_delta_bpm=None,
        rhr_status=None,
        hrv_avg_ms=None,
        hrv_baseline_ms=None,
        hrv_delta_pct=None,
        hrv_status=None,
        sleep_avg_hours=None,
        sleep_efficiency_pct=None,
        sleep_status=None,
        stress_avg=None,
        recovery_flags=[],
        coverage={
            "rhr_days": 0, "hrv_days": 0, "sleep_days": 0,
            "stress_days": 0, "weight_days": 0,
        },
        confidence="low",
    )
