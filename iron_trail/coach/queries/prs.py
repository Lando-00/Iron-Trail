"""PR timeline — the dated sequence of records on one lift."""
from __future__ import annotations

from typing import Any

import pandas as pd

from ... import metrics
from . import Argument, QueryDefinition, register

DEFAULT_LIMIT = 12


def _record_set(rows: pd.DataFrame) -> dict[str, Any]:
    """The set that actually set the record, so the Coach can name it."""
    best = rows.loc[rows["e1rm_kg"].idxmax()]
    weight = best["weight_kg_load"]
    return {
        "weight_kg": None if pd.isna(weight) else round(float(weight), 1),
        "reps": int(best["reps"]),
    }


def pr_timeline(df: pd.DataFrame, arguments: dict[str, Any]) -> dict[str, Any]:
    exercise = arguments["exercise"]
    limit = arguments.get("limit", DEFAULT_LIMIT)

    sessions = metrics.per_session_top_e1rm(df, exercise)
    if sessions.empty:
        return {
            "exercise": exercise,
            "personal_records": [],
            "all_time_best_e1rm_kg": None,
        }

    # `is_pr` in metrics is `>= running_max`, which counts every session that
    # merely matches the current best. A timeline of records must only contain
    # sessions that beat everything before them.
    previous_best = sessions["running_max"].shift(1)
    records = sessions[sessions["e1rm_kg"] > previous_best.fillna(float("-inf"))]

    working = df[(df["exercise_title"] == exercise) & df["is_working"]]
    rows: list[dict[str, Any]] = []
    for record in records.tail(limit).itertuples():
        on_the_day = working[working["workout_date"] == record.workout_date]
        row = {
            "date": str(record.workout_date),
            "e1rm_kg": round(float(record.e1rm_kg), 1),
        }
        if not on_the_day.empty and on_the_day["e1rm_kg"].notna().any():
            row.update(_record_set(on_the_day))
        rows.append(row)

    return {
        "exercise": exercise,
        "personal_records": rows,
        "all_time_best_e1rm_kg": round(float(sessions["e1rm_kg"].max()), 1),
        # Named "record", not "PR", on purpose. `days_since_pr` in the
        # orientation payload comes from analytics, which counts a session that
        # merely matches the current best as a PR. Reusing that name here for a
        # strictly-better-than definition would put two contradictory answers to
        # "when did I last PR" in the same prompt.
        "record_means": "beat the previous best; matching it does not count",
        "last_record_date": str(records["workout_date"].iloc[-1]) if not records.empty else None,
        "sessions_since_last_record": int(
            (sessions["workout_date"] > records["workout_date"].iloc[-1]).sum()
        )
        if not records.empty
        else 0,
    }


register(
    QueryDefinition(
        name="pr_timeline",
        description=(
            "The dated sequence of records on one exercise, each with the set "
            "that set it, plus the all-time best. A record here means beating "
            "the previous best, not matching it."
        ),
        arguments=(
            Argument(
                name="exercise",
                kind="exercise",
                description="The exercise name, as listed in the orientation payload.",
            ),
            Argument(
                name="limit",
                kind="int",
                description=f"How many of the most recent records to return (default {DEFAULT_LIMIT}).",
                required=False,
                default=DEFAULT_LIMIT,
                minimum=1,
                maximum=30,
            ),
        ),
        run=pr_timeline,
    )
)
