"""Exercise history — how a lift has moved, month by month."""
from __future__ import annotations

from typing import Any

import pandas as pd

from ... import metrics
from . import Argument, QueryDefinition, register

DEFAULT_MONTHS = 6


def _typical_reps(rows: pd.DataFrame) -> int:
    reps = rows["reps"].dropna()
    reps = reps[reps > 0]
    if reps.empty:
        return 0
    return int(reps.mode().iat[0])


def exercise_history(df: pd.DataFrame, arguments: dict[str, Any]) -> dict[str, Any]:
    exercise = arguments["exercise"]
    months = arguments.get("months", DEFAULT_MONTHS)

    sessions = metrics.per_session_top_e1rm(df, exercise)
    if sessions.empty:
        return {"exercise": exercise, "months": []}

    sessions = sessions.copy()
    sessions["month"] = pd.to_datetime(sessions["workout_date"]).dt.to_period("M")
    best = (
        sessions.groupby("month")
        .agg(best_e1rm_kg=("e1rm_kg", "max"), sessions=("e1rm_kg", "size"))
        .tail(months)
    )

    working = df[(df["exercise_title"] == exercise) & df["is_working"]].copy()
    working["month"] = pd.to_datetime(working["workout_date"]).dt.to_period("M")

    rows: list[dict[str, Any]] = []
    for month, record in best.iterrows():
        in_month = working[working["month"] == month]
        rows.append(
            {
                "month": str(month),
                "best_e1rm_kg": round(float(record.best_e1rm_kg), 1),
                "sessions": int(record.sessions),
                "working_sets": len(in_month),
                "typical_reps": _typical_reps(in_month),
                "heaviest_weight_kg": (
                    round(float(in_month["weight_kg_load"].max()), 1)
                    if not in_month.empty and in_month["weight_kg_load"].notna().any()
                    else None
                ),
            }
        )
    return {"exercise": exercise, "months": rows}


register(
    QueryDefinition(
        name="exercise_history",
        description=(
            "Month-by-month best estimated 1RM, session count, working-set count "
            "and typical rep scheme for one exercise."
        ),
        arguments=(
            Argument(
                name="exercise",
                kind="exercise",
                description="The exercise name, as listed in the orientation payload.",
            ),
            Argument(
                name="months",
                kind="int",
                description=f"How many recent months to return (default {DEFAULT_MONTHS}).",
                required=False,
                default=DEFAULT_MONTHS,
                minimum=1,
                maximum=24,
            ),
        ),
        run=exercise_history,
    )
)
