"""Samsung Health official "Download personal data" ZIP adapter.

Samsung Health exports are sprawling: ~20 CSVs plus JSON metadata, with
locale-tagged filenames such as ``com.samsung.health.heart_rate.YYYYMMDDHHMMSS.csv``.
Each metric we care about may span multiple files (the watch chunks large
tables by month or by version). Schema also drifts between Samsung Health app
versions — column names get renamed, units occasionally embedded.

Design rules
============

- **Pattern-based file discovery.** Never hard-code filenames. Use prefix
  matching like ``com.samsung.health.heart_rate.*.csv``.
- **Tolerate schema drift.** Each parser knows a *minimum* required column
  set and a *known* extended set. Unknown columns are logged in
  ``metadata["unknown_columns"]`` instead of raising.
- **Resilient to missing metrics.** If a user never logged sleep, the parser
  returns an empty DataFrame with the canonical columns — never ``None``.
- **No raw HR loops in Python.** The Galaxy Watch 5 Pro can emit hundreds of
  thousands of HR samples; parsing is vectorised through pandas.

The column mappings here are based on widely-cited open-source Samsung Health
exporters and **will need verification against the user's actual export** —
the parser logs unknown columns rather than raising, so the gap is obvious
on first contact with real data.
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from pathlib import Path

import pandas as pd

from . import schema as hsch
from . import time_align

_LOG = logging.getLogger(__name__)


# Filename prefix patterns. The trailing ``.*`` covers Samsung's
# ``YYYYMMDDHHMMSS`` timestamp suffix. Multiple matching files are concatenated.
SAMSUNG_FILE_PATTERNS: dict[str, re.Pattern] = {
    "hr": re.compile(
        r"^com\.samsung\.shealth\.tracker\.heart_rate\.\d+\.csv$"
        r"|^com\.samsung\.health\.heart_rate\..*\.csv$"
    ),
    "hrv": re.compile(
        r"^com\.samsung\.shealth\.tracker\.heart_rate_variability\.\d*\.csv$"
        r"|^com\.samsung\.shealth\.heart_rate_variability\..*\.csv$"
    ),
    "sleep": re.compile(
        r"^com\.samsung\.shealth\.sleep\.\d*\.csv$"
        r"|^com\.samsung\.health\.sleep\..*\.csv$"
    ),
    "sleep_stages": re.compile(r"^com\.samsung\.shealth\.sleep_stage\.\d*\.csv$"),
    "weight": re.compile(
        r"^com\.samsung\.health\.weight\..*\.csv$"
        r"|^com\.samsung\.shealth\.weight\..*\.csv$"
    ),
    "steps": re.compile(
        r"^com\.samsung\.shealth\.step_daily_trend\.\d*\.csv$"
        r"|^com\.samsung\.health\.step_daily_trend\..*\.csv$"
    ),
    "stress": re.compile(
        r"^com\.samsung\.shealth\.stress\.\d*\.csv$"
        r"|^com\.samsung\.shealth\.tracker\.stress\..*\.csv$"
    ),
    "workouts": re.compile(
        r"^com\.samsung\.shealth\.exercise\.\d*\.csv$"
        r"|^com\.samsung\.health\.exercise\..*\.csv$"
    ),
}


# Samsung's ``exercise_type`` enum → human-readable label. Bootstrap set,
# extended on demand. Source: open-source samsung-health-exporter projects.
SAMSUNG_EXERCISE_TYPES: dict[int, str] = {
    1001: "walking",
    1002: "running",
    11007: "cycling",
    13001: "hiking",
    14001: "swimming",
    15001: "yoga",
    15003: "pilates",
    15004: "stretching",
    15005: "core_training",
    15006: "weight_machines",
    15007: "weight_lifting",
    15008: "circuit_training",
    15011: "elliptical",
    15012: "rowing",
    15013: "stairmaster",
}


def is_samsung_zip(source) -> bool:
    """Return True if ``source`` looks like a Samsung Health export ZIP.

    Quick, cheap detector used by ``ingest.load_health`` for auto-detection.
    """
    try:
        if isinstance(source, (str, Path)):
            zf = zipfile.ZipFile(str(source))
        else:
            zf = zipfile.ZipFile(io.BytesIO(_as_bytes(source)))
    except (zipfile.BadZipFile, OSError):
        return False
    with zf:
        names = zf.namelist()
    return any("com.samsung.health" in n or "com.samsung.shealth" in n for n in names)


def parse(source) -> hsch.HealthRawBundle:
    """Parse a Samsung Health ZIP export into a :class:`HealthRawBundle`.

    Parameters
    ----------
    source
        ``Path``, ``str`` path, or bytes / file-like object containing the
        Samsung Health ZIP.

    Returns
    -------
    HealthRawBundle
        With per-metric DataFrames following the canonical ``RAW_*_COLUMNS``
        schemas. Empty DataFrames where the export contained no data.
    """
    raw_bytes = _as_bytes(source)
    metadata: dict = {
        "format": "samsung_zip",
        "file_count": 0,
        "matched_files": {},
        "unknown_columns": {},
        "parse_warnings": [],
    }

    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        names = zf.namelist()
        metadata["file_count"] = len(names)

        bundle_dict: dict[str, pd.DataFrame] = {}

        for kind, pattern in SAMSUNG_FILE_PATTERNS.items():
            matched = [n for n in names if pattern.search(Path(n).name)]
            metadata["matched_files"][kind] = matched
            if not matched:
                bundle_dict[kind] = _empty_for(kind)
                continue
            frames = []
            for member in matched:
                try:
                    frames.append(_read_member_csv(zf, member))
                except Exception as exc:  # noqa: BLE001 — parser must be defensive
                    metadata["parse_warnings"].append(f"{member}: {exc!s}")
                    _LOG.warning("Skipping %s: %s", member, exc)
            df_all = pd.concat(frames, ignore_index=True) if frames else _empty_for(kind)
            bundle_dict[kind] = _normalize(kind, df_all, metadata)

    return hsch.HealthRawBundle(
        hr=bundle_dict["hr"],
        hrv=bundle_dict["hrv"],
        sleep=bundle_dict["sleep"],
        sleep_stages=bundle_dict["sleep_stages"],
        weight=bundle_dict["weight"],
        steps=bundle_dict["steps"],
        stress=bundle_dict["stress"],
        workouts=bundle_dict["workouts"],
        metadata=metadata,
    )


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _as_bytes(source) -> bytes:
    if isinstance(source, (bytes, bytearray)):
        return bytes(source)
    if isinstance(source, io.IOBase):
        pos = source.tell() if source.seekable() else None
        try:
            return source.read()
        finally:
            if pos is not None:
                source.seek(pos)
    if isinstance(source, (str, Path)):
        return Path(source).read_bytes()
    raise TypeError(f"Cannot read Samsung ZIP from source of type {type(source)!r}")


def _read_member_csv(zf: zipfile.ZipFile, member: str) -> pd.DataFrame:
    """Read a Samsung CSV member, skipping the noisy first line.

    Samsung's CSVs are prefixed by a metadata line (often the column-set
    version, e.g. ``com.samsung.shealth.tracker.heart_rate,1``). The actual
    header is on line 2.
    """
    with zf.open(member) as fh:
        first = fh.readline()
        if b"," in first and not first.startswith(b"com.samsung"):
            # No metadata line — first row is the header.
            content = first + fh.read()
        else:
            content = fh.read()
    return pd.read_csv(io.BytesIO(content), low_memory=False)


def _empty_for(kind: str) -> pd.DataFrame:
    cols = {
        "hr": hsch.RAW_HR_COLUMNS,
        "hrv": hsch.RAW_HRV_COLUMNS,
        "sleep": hsch.RAW_SLEEP_COLUMNS,
        "sleep_stages": hsch.RAW_SLEEP_STAGE_COLUMNS,
        "weight": hsch.RAW_WEIGHT_COLUMNS,
        "steps": hsch.RAW_STEPS_COLUMNS,
        "stress": hsch.RAW_STRESS_COLUMNS,
        "workouts": hsch.RAW_WORKOUTS_COLUMNS,
    }[kind]
    return pd.DataFrame({c: pd.Series(dtype="object") for c in cols})


def _normalize(kind: str, df: pd.DataFrame, metadata: dict) -> pd.DataFrame:
    """Map raw Samsung columns into the canonical ``RAW_*_COLUMNS`` schema.

    Per-metric column mapping. Unknown / new columns are recorded in
    ``metadata["unknown_columns"][kind]`` rather than raising — this is the
    schema-drift escape hatch.
    """
    if df.empty:
        return _empty_for(kind)

    norm_map = _column_map(kind)
    known_inputs = set(norm_map.keys())
    observed = set(df.columns)
    unknown = sorted(observed - known_inputs)
    if unknown:
        metadata.setdefault("unknown_columns", {})[kind] = unknown

    out = pd.DataFrame()
    for src_col, dst_col in norm_map.items():
        if src_col in df.columns:
            out[dst_col] = df[src_col]

    # Ensure every canonical column is present (NaN-filled if missing).
    canonical = _empty_for(kind).columns
    for col in canonical:
        if col not in out.columns:
            out[col] = pd.NA

    # Per-kind post-processing (timestamp parsing, derived fields, etc.).
    out = _post_process(kind, out)

    return out[list(canonical)]


def _column_map(kind: str) -> dict[str, str]:
    """Source-column → canonical-column map per metric.

    Based on Samsung Health CSV schema documented by open-source exporters.
    Real export verification still pending — see module docstring.
    """
    return {
        "hr": {
            "com.samsung.health.heart_rate.start_time": "timestamp_local",
            "com.samsung.health.heart_rate.heart_rate": "heart_rate",
            "com.samsung.health.heart_rate.deviceuuid": "source",
            "start_time": "timestamp_local",
            "heart_rate": "heart_rate",
            "deviceuuid": "source",
        },
        "hrv": {
            "rmssd": "rmssd_ms",
            "start_time": "timestamp_local",
            "deviceuuid": "source",
        },
        "sleep": {
            "com.samsung.health.sleep.start_time": "start_local",
            "com.samsung.health.sleep.end_time": "end_local",
            "start_time": "start_local",
            "end_time": "end_local",
            "efficiency": "efficiency_pct",
            "sleep_score": "sleep_score",
            "deviceuuid": "source",
        },
        "sleep_stages": {
            "start_time": "stage_start_utc",
            "end_time": "stage_end_utc",
            "stage": "stage",
            "sleep_id": "session_start_utc",
        },
        "weight": {
            "com.samsung.health.weight.weight": "weight_kg",
            "weight": "weight_kg",
            "body_fat": "body_fat_pct",
            "skeletal_muscle": "muscle_mass_kg",
            "start_time": "timestamp_local",
            "deviceuuid": "source",
        },
        "steps": {
            "day_time": "date_local",
            "count": "step_count",
            "active_time": "active_time_min",
            "distance": "distance_m",
            "calorie": "calorie",
        },
        "stress": {
            "start_time": "timestamp_local",
            "score": "score",
            "tag_id": "tag",
        },
        "workouts": {
            "com.samsung.health.exercise.start_time": "start_local",
            "com.samsung.health.exercise.end_time": "end_local",
            "start_time": "start_local",
            "end_time": "end_local",
            "exercise_type": "exercise_type",
            "duration": "duration_min",
            "calorie": "calorie",
            "distance": "distance_m",
            "mean_heart_rate": "mean_heart_rate",
            "max_heart_rate": "max_heart_rate",
            "deviceuuid": "source",
        },
    }[kind]


def _post_process(kind: str, df: pd.DataFrame) -> pd.DataFrame:
    """Per-metric finishing pass: timestamp parsing, derived columns, etc."""
    if df.empty:
        return df

    if kind in {"hr", "hrv", "weight", "stress"}:
        if "timestamp_local" in df.columns:
            ts_local = time_align.parse_naive_local_series(df["timestamp_local"].astype(str))
            df["timestamp_local"] = ts_local
            df["timestamp_utc"] = (
                ts_local.dt.tz_convert("UTC")
                if not ts_local.empty
                and getattr(ts_local.dt, "tz", None) is not None
                else ts_local
            )

    elif kind in {"sleep", "workouts"}:
        for col_local, col_utc in (("start_local", "start_utc"), ("end_local", "end_utc")):
            if col_local in df.columns:
                ts = time_align.parse_naive_local_series(df[col_local].astype(str))
                df[col_local] = ts
                df[col_utc] = (
                    ts.dt.tz_convert("UTC")
                    if not ts.empty and getattr(ts.dt, "tz", None) is not None
                    else ts
                )
        if kind == "sleep" and {"start_local", "end_local"}.issubset(df.columns):
            existing = pd.to_numeric(df.get("duration_min"), errors="coerce")
            computed = (df["end_local"] - df["start_local"]).dt.total_seconds() / 60
            df["duration_min"] = existing.where(existing.notna(), computed)
        if kind == "workouts":
            if "duration_min" in df.columns:
                df["duration_min"] = pd.to_numeric(df["duration_min"], errors="coerce")
                # Samsung sometimes stores duration in milliseconds — heuristic
                # rescale if the median is > 100k.
                median = df["duration_min"].dropna().median()
                if median and median > 100_000:
                    df["duration_min"] = df["duration_min"] / 60_000
            if "exercise_type" in df.columns:
                df["exercise_type"] = pd.to_numeric(df["exercise_type"], errors="coerce")
                df["exercise_type_name"] = df["exercise_type"].map(SAMSUNG_EXERCISE_TYPES)

    elif kind == "sleep_stages":
        for col in ("stage_start_utc", "stage_end_utc"):
            if col in df.columns:
                df[col] = time_align.parse_iso_utc_series(df[col].astype(str))
        if {"stage_start_utc", "stage_end_utc"}.issubset(df.columns):
            df["duration_min"] = (df["stage_end_utc"] - df["stage_start_utc"]).dt.total_seconds() / 60

    elif kind == "steps":
        if "date_local" in df.columns:
            df["date_local"] = pd.to_datetime(df["date_local"], errors="coerce").dt.date

    # Numeric coercions for value columns.
    for col in (
        "heart_rate", "rmssd_ms", "weight_kg", "score", "step_count", "calorie",
        "mean_heart_rate", "max_heart_rate", "body_fat_pct", "muscle_mass_kg",
        "distance_m", "active_time_min", "efficiency_pct", "sleep_score",
    ):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    return df
