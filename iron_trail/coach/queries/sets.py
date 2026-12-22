"""Exercise sets — the actual weights and reps, in the order performed.

Set-level data has never existed anywhere in the Coach chat context, so "what
reps have I been doing" was unanswerable. ADR-0002 widens what the Coach may see
from aggregates to structured set fields; free text stays out.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from . import Argument, QueryDefinition, register

DEFAULT_SESSIONS = 3
MAX_SESSIONS = 10


def exercise_sets(df: pd.DataFrame, arguments: dict[str, Any]) -> dict[str, Any]:
    exercise = arguments["exercise"]
    wanted = arguments.get("sessions", DEFAULT_SESSIONS)

    rows = df[(df["exercise_title"] == exercise) & df["is_working"]]
    if rows.empty:
        return {"exercise": exercise, "sessions": []}

    rows = rows.sort_values(["workout_date", "set_index"])
    # Keyed on workout, not date: two sessions on one day would otherwise merge
    # into a single fake session with interleaved sets and doubled volume, and
    # the caller would silently get less history than it asked for.
    workout_ids = list(rows["workout_id"].drop_duplicates())[-wanted:]

    sessions: list[dict[str, Any]] = []
    for workout_id in reversed(workout_ids):
        in_session = rows[rows["workout_id"] == workout_id]
        all_sets = df[
            (df["exercise_title"] == exercise) & (df["workout_id"] == workout_id)
        ]
        sets = [
            {
                # Renumbered over working sets only. `set_index` counts warmups,
                # so the same first working set would be labelled 0, 1 or 2
                # depending on how many warmups happened to be logged.
                "set_order": order,
                "weight_kg": (
                    None
                    if pd.isna(row.weight_kg_load)
                    else round(float(row.weight_kg_load), 1)
                ),
                "reps": int(row.reps),
                "set_type": str(row.set_type),
                "e1rm_kg": None if pd.isna(row.e1rm_kg) else round(float(row.e1rm_kg), 1),
            }
            for order, row in enumerate(in_session.itertuples(), start=1)
        ]
        sessions.append(
            {
                "date": str(in_session["workout_date"].iloc[0]),
                "sets": sets,
                "warmup_sets": int(len(all_sets) - len(in_session)),
                "volume_kg": round(float(in_session["volume_kg"].sum()), 1),
            }
        )
    return {"exercise": exercise, "sessions": sessions}


register(
    QueryDefinition(
        name="exercise_sets",
        description=(
            "The actual working sets of one exercise for its most recent sessions "
            "— weight, reps, set type and the order they were performed in."
        ),
        arguments=(
            Argument(
                name="exercise",
                kind="exercise",
                description="The exercise name, as listed in the orientation payload.",
            ),
            Argument(
                name="sessions",
                kind="int",
                description=(
                    f"How many recent sessions to return (default {DEFAULT_SESSIONS}, "
                    f"at most {MAX_SESSIONS})."
                ),
                required=False,
                default=DEFAULT_SESSIONS,
                minimum=1,
                maximum=MAX_SESSIONS,
            ),
        ),
        run=exercise_sets,
    )
)
