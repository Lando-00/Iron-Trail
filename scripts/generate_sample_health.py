"""Generate a deterministic synthetic Samsung Health export ZIP.

Run: `python scripts/generate_sample_health.py`

Produces ~90 days of Samsung Health data aligned with the synthetic Hevy
sample (same seed=42, same end date), saved as
``data/sample/sample_samsung_health.zip``. This is what the Recovery page and
Overview health cards demo against when the user has not uploaded their own
export yet.

Patterns are intentionally realistic but obviously synthetic:

- Resting HR oscillates ~58–62 bpm with a few "elevated" days near 65.
- HRV around 45 ms with a few drops to 30 ms on stress days.
- Sleep ~7.2 h with two short nights per fortnight.
- Body weight stable ~84 kg with daily ±0.4 kg noise plus a slow rolling drift.
- Daily steps ~8000 ±2000 with two long-walk days per week (>15k).
- Stress oscillates 25–55 with intraday samples.
- Auto-detected workouts: weightlifting on PPL days (overlapping Hevy), plus
  occasional walks and one bike ride per week (NOT in Hevy — these test
  the unmatched_health classification in the reconcile module later).
"""
from __future__ import annotations

import random
import zipfile
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "sample" / "sample_samsung_health.zip"
OUT.parent.mkdir(parents=True, exist_ok=True)

SEED = 42
random.seed(SEED)

END_DATE = datetime(2026, 5, 16, 8, 0)  # match generate_sample_data.py
TOTAL_DAYS = 90
DAY_ZERO = END_DATE - timedelta(days=TOTAL_DAYS)


def _fmt(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%d %H:%M:%S")


def _build_hr_csv() -> str:
    """One HR sample per 10 minutes between 06:00 and 23:00 each day.

    Spikes during synthetic workout windows (M/W/F 18:00–19:00).
    """
    buf = StringIO()
    buf.write("com.samsung.shealth.tracker.heart_rate,1\n")
    buf.write("start_time,heart_rate,deviceuuid\n")
    for d in range(TOTAL_DAYS):
        day = DAY_ZERO + timedelta(days=d)
        weekday = day.weekday()
        rhr_base = 60 + (3 if d % 14 in (5, 6) else 0)
        for h in range(6, 23):
            for m in (0, 10, 20, 30, 40, 50):
                ts = day.replace(hour=h, minute=m, second=0)
                # Workout windows M/W/F 18:00–19:00 → elevated HR.
                if weekday in (0, 2, 4) and h == 18:
                    hr = rhr_base + random.randint(60, 100)
                else:
                    hr = rhr_base + random.randint(-3, 12)
                buf.write(f"{_fmt(ts)},{hr},watch01\n")
    return buf.getvalue()


def _build_hrv_csv() -> str:
    """Overnight HRV (RMSSD) reading once per night around 03:00."""
    buf = StringIO()
    buf.write("com.samsung.shealth.tracker.heart_rate_variability,1\n")
    buf.write("start_time,rmssd,deviceuuid\n")
    for d in range(TOTAL_DAYS):
        day = DAY_ZERO + timedelta(days=d)
        ts = day.replace(hour=3, minute=0, second=0)
        # Lower HRV on synthetic stress days.
        stress_day = d % 9 == 0
        base = 30.0 if stress_day else 45.0
        rmssd = base + random.uniform(-5, 8)
        buf.write(f"{_fmt(ts)},{rmssd:.1f},watch01\n")
    return buf.getvalue()


def _build_sleep_csv() -> str:
    """One main-sleep session per night, 22:00–06:30 ish, with jitter."""
    buf = StringIO()
    buf.write("com.samsung.shealth.sleep,1\n")
    buf.write("start_time,end_time,efficiency,sleep_score,deviceuuid\n")
    for d in range(TOTAL_DAYS):
        prev_day = DAY_ZERO + timedelta(days=d - 1)
        wake_day = DAY_ZERO + timedelta(days=d)
        start = prev_day.replace(
            hour=21 + random.randint(0, 2),
            minute=random.choice([0, 15, 30, 45]),
        )
        end = wake_day.replace(
            hour=6 + random.randint(0, 2),
            minute=random.choice([0, 15, 30, 45]),
        )
        eff = random.randint(82, 95)
        score = random.randint(65, 92)
        buf.write(f"{_fmt(start)},{_fmt(end)},{eff},{score},watch01\n")
    return buf.getvalue()


def _build_weight_csv() -> str:
    """Weight reading on ~70% of days (the user doesn't weigh every day)."""
    buf = StringIO()
    buf.write("com.samsung.health.weight,1\n")
    buf.write("weight,body_fat,skeletal_muscle,start_time,deviceuuid\n")
    base = 84.0
    drift = 0.0
    for d in range(TOTAL_DAYS):
        if random.random() < 0.30:
            continue
        day = DAY_ZERO + timedelta(days=d)
        drift += random.uniform(-0.03, 0.03)
        w = base + drift + random.uniform(-0.4, 0.4)
        ts = day.replace(hour=7, minute=30, second=0)
        bf = random.uniform(17.5, 19.0)
        sm = random.uniform(41.0, 43.0)
        buf.write(f"{w:.2f},{bf:.1f},{sm:.1f},{_fmt(ts)},scale01\n")
    return buf.getvalue()


def _build_steps_csv() -> str:
    """Daily step trend — Samsung's pre-aggregated table."""
    buf = StringIO()
    buf.write("com.samsung.shealth.step_daily_trend,1\n")
    buf.write("day_time,count,active_time,distance,calorie\n")
    for d in range(TOTAL_DAYS):
        day = DAY_ZERO + timedelta(days=d)
        weekday = day.weekday()
        # Long walk on Sundays + Wednesdays.
        if weekday in (2, 6):
            steps = random.randint(13_000, 19_000)
        else:
            steps = random.randint(5_500, 11_000)
        active_min = steps // 130
        distance_m = steps * 0.7
        calorie = steps * 0.035
        date_str = day.strftime("%Y-%m-%d")
        buf.write(f"{date_str},{steps},{active_min},{distance_m:.1f},{calorie:.1f}\n")
    return buf.getvalue()


def _build_stress_csv() -> str:
    """Stress samples every ~2 h during waking hours."""
    buf = StringIO()
    buf.write("com.samsung.shealth.stress,1\n")
    buf.write("start_time,score,tag_id\n")
    for d in range(TOTAL_DAYS):
        day = DAY_ZERO + timedelta(days=d)
        stress_day = d % 9 == 0
        for h in range(8, 22, 2):
            ts = day.replace(hour=h, minute=0, second=0)
            base = 50 if stress_day else 32
            score = base + random.randint(-8, 12)
            buf.write(f"{_fmt(ts)},{score},0\n")
    return buf.getvalue()


def _build_workouts_csv() -> str:
    """Auto-detected workouts. Three flavours:

    - Weightlifting M/W/F 18:00–18:50 (overlaps the Hevy sample).
    - Walking on Wednesdays + Sundays (NOT in Hevy → unmatched_health).
    - One bike ride per fortnight on Saturdays.
    """
    buf = StringIO()
    buf.write("com.samsung.shealth.exercise,1\n")
    buf.write("start_time,end_time,exercise_type,duration,calorie,distance,"
              "mean_heart_rate,max_heart_rate,deviceuuid\n")
    for d in range(TOTAL_DAYS):
        day = DAY_ZERO + timedelta(days=d)
        weekday = day.weekday()
        # Gym session
        if weekday in (0, 2, 4):
            start = day.replace(hour=18, minute=0, second=0)
            end = start + timedelta(minutes=50)
            buf.write(
                f"{_fmt(start)},{_fmt(end)},15007,50,265,0,118,158,watch01\n"
            )
        # Long walk
        if weekday in (2, 6):
            start = day.replace(hour=10, minute=30, second=0)
            end = start + timedelta(minutes=random.randint(45, 90))
            mins = (end - start).total_seconds() / 60
            buf.write(
                f"{_fmt(start)},{_fmt(end)},1001,{mins:.0f},"
                f"{mins * 4:.0f},{mins * 80:.0f},96,118,watch01\n"
            )
        # Bike ride (Saturday, fortnightly)
        if weekday == 5 and d // 7 % 2 == 0:
            start = day.replace(hour=11, minute=0, second=0)
            end = start + timedelta(minutes=60)
            buf.write(
                f"{_fmt(start)},{_fmt(end)},11007,60,420,18000,132,168,watch01\n"
            )
    return buf.getvalue()


MEMBERS: dict[str, str] = {
    "com.samsung.shealth.tracker.heart_rate.20260516.csv": _build_hr_csv(),
    "com.samsung.shealth.tracker.heart_rate_variability.20260516.csv": _build_hrv_csv(),
    "com.samsung.shealth.sleep.20260516.csv": _build_sleep_csv(),
    "com.samsung.health.weight.20260516.csv": _build_weight_csv(),
    "com.samsung.shealth.step_daily_trend.20260516.csv": _build_steps_csv(),
    "com.samsung.shealth.stress.20260516.csv": _build_stress_csv(),
    "com.samsung.shealth.exercise.20260516.csv": _build_workouts_csv(),
}


def main() -> None:
    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, text in MEMBERS.items():
            zf.writestr(name, text)
    print(f"Wrote {OUT} ({OUT.stat().st_size:,} bytes, {len(MEMBERS)} files)")


if __name__ == "__main__":
    main()
