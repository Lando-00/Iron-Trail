"""Session placement — where a lift falls inside the workout.

Nothing in the Coach chat context has ever described the order of exercises
within a session, so "did I do these fresh, or after leg press?" could not be
answered. Order comes from the row order of the export, which is the order the
exercises were performed in; `set_index` only orders sets within one exercise.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from . import Argument, QueryDefinition, register

DEFAULT_SESSIONS = 5
MAX_SESSIONS = 10


def _exercise_order(workout: pd.DataFrame) -> list[str]:
    first_seen = workout.reset_index(drop=True).reset_index()
    order = first_seen.groupby("exercise_title")["index"].min().sort_values()
    return [str(name) for name in order.index]


def session_placement(df: pd.DataFrame, arguments: dict[str, Any]) -> dict[str, Any]:
    exercise = arguments["exercise"]
    wanted = arguments.get("sessions", DEFAULT_SESSIONS)

    performed = df[(df["exercise_title"] == exercise) & df["is_working"]]
    if performed.empty:
        return {"exercise": exercise, "sessions": [], "typical_position": None}

    workout_ids = list(
        performed.sort_values("workout_date")["workout_id"].drop_duplicates()
    )[-wanted:]

    sessions: list[dict[str, Any]] = []
    for workout_id in reversed(workout_ids):
        workout = df[df["workout_id"] == workout_id]
        order = _exercise_order(workout)
        if exercise not in order:
            continue
        position = order.index(exercise)
        sessions.append(
            {
                "date": str(workout["workout_date"].iloc[0]),
                "position": position + 1,
                "exercises_in_workout": len(order),
                "before": order[position - 1] if position > 0 else None,
                "after": order[position + 1] if position + 1 < len(order) else None,
            }
        )

    positions = [session["position"] for session in sessions]
    return {
        "exercise": exercise,
        "sessions": sessions,
        "typical_position": (
            int(pd.Series(positions).mode().iat[0]) if positions else None
        ),
    }


register(
    QueryDefinition(
        name="session_placement",
        description=(
            "Where one exercise falls inside its recent workouts — its position, "
            "how many exercises the session held, and what was trained immediately "
            "before and after it."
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
        run=session_placement,
    )
)
