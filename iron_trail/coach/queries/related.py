"""Related exercises — the user's other work in the same movement pattern.

Relatedness is keyed on **movement pattern**, not primary muscle, and that is
load-bearing. Close-grip bench is triceps-primary but shares the horizontal-push
pattern with the barbell bench, so a primary-muscle expansion would exclude the
most bench-adjacent lift in the lookup table while including cable flyes.
Primary muscle stays available as an explicit argument, because "what works the
same muscle" is a different question from "what is related to bench".
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from ... import analytics
from . import Argument, QueryDefinition, register

GROUPINGS = ("movement_pattern", "primary_muscle")
# Compact rows, and not many of them. A chest question could otherwise expand to
# nineteen peers, which is neither affordable nor useful — the model can name a
# peer directly on a follow-up if it wants depth.
MAX_RELATED_EXERCISES = 8


def _group_of(df: pd.DataFrame, exercise: str, column: str) -> str | None:
    if column not in df.columns:
        return None
    values = df.loc[df["exercise_title"] == exercise, column].dropna()
    return None if values.empty else str(values.iloc[0])


def _compact_row(df: pd.DataFrame, exercise: str, today) -> dict[str, Any]:
    rows = df[(df["exercise_title"] == exercise) & df["is_working"]]
    status = analytics.plateau_status(df, exercise, today=today)
    return {
        "exercise": exercise,
        "current_e1rm_kg": round(status.current_e1rm, 1) if status else None,
        "all_time_best_e1rm_kg": round(status.all_time_max_e1rm, 1) if status else None,
        "days_since_pr": status.days_since_pr if status else None,
        "last_performed": None if rows.empty else str(rows["workout_date"].max()),
    }


def related_exercises(df: pd.DataFrame, arguments: dict[str, Any]) -> dict[str, Any]:
    exercise = arguments["exercise"]
    column = arguments.get("group_by", GROUPINGS[0])

    group = _group_of(df, exercise, column)
    result: dict[str, Any] = {
        "exercise": exercise,
        "grouped_by": column,
        "group": group,
        "related": [],
    }
    if group is None or group == "unmapped":
        return result

    today = pd.to_datetime(df["workout_date"]).max().date()
    peers = sorted(
        {
            str(name)
            for name in df.loc[
                (df[column] == group) & (df["exercise_title"] != exercise),
                "exercise_title",
            ].dropna().unique()
        }
    )

    rows = [_compact_row(df, peer, today) for peer in peers]
    rows.sort(key=lambda row: -(row["all_time_best_e1rm_kg"] or 0.0))
    result["related"] = rows[:MAX_RELATED_EXERCISES]
    result["peers_logged"] = len(rows)
    return result


register(
    QueryDefinition(
        name="related_exercises",
        description=(
            "The other exercises this user actually logs that share a movement "
            "pattern with the named one, as compact rows. Pass group_by="
            "'primary_muscle' for a muscle-shaped question instead."
        ),
        arguments=(
            Argument(
                name="exercise",
                kind="exercise",
                description="The exercise name, as listed in the orientation payload.",
            ),
            Argument(
                name="group_by",
                kind="choice",
                description="What relatedness means here (default movement_pattern).",
                required=False,
                default=GROUPINGS[0],
                choices=GROUPINGS,
            ),
        ),
        run=related_exercises,
    )
)
