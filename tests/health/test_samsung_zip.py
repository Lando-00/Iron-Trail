"""Tests for ``iron_trail.health.samsung_zip``.

Samsung's real export contains 15-20 CSVs with locale-tagged filenames and a
metadata first-line. We construct synthetic mini-exports in-memory using the
documented column shape and verify the adapter:

- Recognises the export via the magic-byte ZIP detector.
- Loads each metric into the canonical schema column set.
- Skips Samsung's metadata-first-line header preamble.
- Records unrecognised columns in ``metadata["unknown_columns"]`` instead of
  raising.
- Returns a fully-shaped empty bundle when the export contains no relevant files.
- Auto-applies the ``duration_min`` heuristic (ms → minutes) when the workout
  table is in milliseconds.
- Maps Samsung's numeric ``exercise_type`` enum to readable names.
"""
from __future__ import annotations

import io
import zipfile

import pytest

from iron_trail.health import samsung_zip
from iron_trail.health import schema as hsch


def _write_zip(members: dict[str, str]) -> bytes:
    """Build an in-memory Samsung-style ZIP from {filename: csv_text}."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in members.items():
            zf.writestr(name, text)
    return buf.getvalue()


HR_PREAMBLE = "com.samsung.shealth.tracker.heart_rate,1\n"
HRV_PREAMBLE = "com.samsung.shealth.tracker.heart_rate_variability,1\n"
SLEEP_PREAMBLE = "com.samsung.shealth.sleep,1\n"
WEIGHT_PREAMBLE = "com.samsung.health.weight,1\n"
STEPS_PREAMBLE = "com.samsung.shealth.step_daily_trend,1\n"
STRESS_PREAMBLE = "com.samsung.shealth.stress,1\n"
WORKOUTS_PREAMBLE = "com.samsung.shealth.exercise,1\n"


def _minimal_export_bytes() -> bytes:
    """A small Samsung Health ZIP touching every metric we ingest."""
    return _write_zip({
        # Two HR readings 5 minutes apart.
        "com.samsung.shealth.tracker.heart_rate.20260523120000.csv":
            HR_PREAMBLE
            + "start_time,heart_rate,deviceuuid,extra_unknown\n"
            + "2026-05-23 12:00:00,62,abc123,wat\n"
            + "2026-05-23 12:05:00,65,abc123,wat\n",
        # One HRV reading.
        "com.samsung.shealth.tracker.heart_rate_variability.20260523.csv":
            HRV_PREAMBLE
            + "start_time,rmssd,deviceuuid\n"
            + "2026-05-23 03:00:00,42.5,abc123\n",
        # Sleep session spanning 22:00 → 06:30 (8.5 h).
        "com.samsung.shealth.sleep.20260523.csv":
            SLEEP_PREAMBLE
            + "start_time,end_time,efficiency,sleep_score,deviceuuid\n"
            + "2026-05-22 22:00:00,2026-05-23 06:30:00,89,76,abc123\n",
        # Weight reading.
        "com.samsung.health.weight.20260523.csv":
            WEIGHT_PREAMBLE
            + "weight,body_fat,skeletal_muscle,start_time,deviceuuid\n"
            + "84.2,18.5,42.1,2026-05-23 07:30:00,scale01\n",
        # Daily step trend.
        "com.samsung.shealth.step_daily_trend.20260523.csv":
            "com.samsung.shealth.step_daily_trend,1\n"
            + "day_time,count,active_time,distance,calorie\n"
            + "2026-05-23,9876,72,7321.4,332.5\n",
        # Stress sample.
        "com.samsung.shealth.stress.20260523.csv":
            STRESS_PREAMBLE
            + "start_time,score,tag_id\n"
            + "2026-05-23 14:00:00,38,0\n",
        # Workout: 45-min weightlifting session, duration in MINUTES.
        "com.samsung.shealth.exercise.20260523.csv":
            WORKOUTS_PREAMBLE
            + "start_time,end_time,exercise_type,duration,calorie,distance,"
            + "mean_heart_rate,max_heart_rate,deviceuuid\n"
            + "2026-05-23 18:00:00,2026-05-23 18:45:00,15007,45,265,0,118,154,abc123\n",
    })


def _workout_export_ms() -> bytes:
    """Samsung sometimes stores duration in milliseconds; the heuristic should rescale."""
    members = {
        "com.samsung.shealth.exercise.20260523.csv":
            WORKOUTS_PREAMBLE
            + "start_time,end_time,exercise_type,duration,calorie,distance,"
            + "mean_heart_rate,max_heart_rate,deviceuuid\n"
            # Two rows, both in ms (45 minutes each = 2_700_000 ms).
            + "2026-05-23 18:00:00,2026-05-23 18:45:00,15007,2700000,265,0,118,154,abc123\n"
            + "2026-05-22 18:00:00,2026-05-22 18:45:00,15007,2700000,265,0,118,154,abc123\n"
    }
    return _write_zip(members)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def test_is_samsung_zip_detects_samsung_export():
    assert samsung_zip.is_samsung_zip(_minimal_export_bytes()) is True


def test_is_samsung_zip_rejects_random_zip():
    other = _write_zip({"random.txt": "hello"})
    assert samsung_zip.is_samsung_zip(other) is False


def test_is_samsung_zip_rejects_non_zip():
    assert samsung_zip.is_samsung_zip(b"not a zip at all") is False


# ---------------------------------------------------------------------------
# Parse — happy path covering every metric
# ---------------------------------------------------------------------------


@pytest.fixture
def parsed_minimal():
    return samsung_zip.parse(_minimal_export_bytes())


def test_parse_returns_health_raw_bundle(parsed_minimal):
    assert isinstance(parsed_minimal, hsch.HealthRawBundle)
    assert parsed_minimal.metadata["format"] == "samsung_zip"


def test_parse_loads_hr_with_canonical_columns(parsed_minimal):
    df = parsed_minimal.hr
    assert list(df.columns) == hsch.RAW_HR_COLUMNS
    assert len(df) == 2
    assert df["heart_rate"].tolist() == [62, 65]
    # Naive local input is now tz-aware in Dublin (and UTC column derived).
    assert df["timestamp_local"].dt.tz is not None
    assert df["timestamp_utc"].dt.tz is not None


def test_parse_loads_hrv(parsed_minimal):
    df = parsed_minimal.hrv
    assert len(df) == 1
    assert df["rmssd_ms"].iloc[0] == pytest.approx(42.5)


def test_parse_loads_sleep_and_computes_duration(parsed_minimal):
    df = parsed_minimal.sleep
    assert len(df) == 1
    # 22:00 → 06:30 next day == 8.5 h == 510 min
    assert df["duration_min"].iloc[0] == pytest.approx(510.0)
    assert df["efficiency_pct"].iloc[0] == 89


def test_parse_loads_weight(parsed_minimal):
    df = parsed_minimal.weight
    assert len(df) == 1
    assert df["weight_kg"].iloc[0] == pytest.approx(84.2)
    assert df["body_fat_pct"].iloc[0] == pytest.approx(18.5)


def test_parse_loads_steps(parsed_minimal):
    df = parsed_minimal.steps
    assert len(df) == 1
    assert df["step_count"].iloc[0] == 9876
    # day_time becomes a date
    assert df["date_local"].iloc[0].year == 2026


def test_parse_loads_stress(parsed_minimal):
    df = parsed_minimal.stress
    assert len(df) == 1
    assert df["score"].iloc[0] == 38


def test_parse_loads_workouts_with_named_exercise_type(parsed_minimal):
    df = parsed_minimal.workouts
    assert len(df) == 1
    assert df["exercise_type"].iloc[0] == 15007
    assert df["exercise_type_name"].iloc[0] == "weight_lifting"
    assert df["duration_min"].iloc[0] == pytest.approx(45)


# ---------------------------------------------------------------------------
# Schema-drift defences
# ---------------------------------------------------------------------------


def test_unknown_columns_recorded_not_raised(parsed_minimal):
    """The HR CSV had an ``extra_unknown`` column — should be in metadata."""
    unknown = parsed_minimal.metadata.get("unknown_columns", {}).get("hr", [])
    assert "extra_unknown" in unknown


def test_parse_handles_empty_relevant_files():
    """A ZIP with no Samsung-named files returns a fully empty bundle."""
    payload = _write_zip({"junk/readme.txt": "no health data here"})
    bundle = samsung_zip.parse(payload)
    assert bundle.is_empty()
    # Schema still intact.
    assert list(bundle.hr.columns) == hsch.RAW_HR_COLUMNS


def test_parse_recovers_when_one_csv_is_broken():
    """A malformed CSV is skipped with a warning; other metrics still load."""
    payload = _write_zip({
        # Valid HR.
        "com.samsung.shealth.tracker.heart_rate.20260523.csv":
            HR_PREAMBLE + "start_time,heart_rate,deviceuuid\n2026-05-23 12:00:00,62,abc\n",
        # Broken sleep CSV (binary garbage).
        "com.samsung.shealth.sleep.20260523.csv": "\x00\x00not a csv\x00\x00",
    })
    bundle = samsung_zip.parse(payload)
    assert len(bundle.hr) == 1
    # Either captured in parse_warnings, or returned as empty — both acceptable.
    assert bundle.sleep.shape[0] == 0


def test_workout_duration_rescaled_when_in_milliseconds():
    bundle = samsung_zip.parse(_workout_export_ms())
    # 2_700_000 ms / 60_000 == 45 minutes.
    assert bundle.workouts["duration_min"].iloc[0] == pytest.approx(45.0)
    assert bundle.workouts["duration_min"].iloc[1] == pytest.approx(45.0)
