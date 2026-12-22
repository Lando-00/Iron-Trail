"""Filter the loaded sets, compute every group, then limit the evidence."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pandas as pd

from . import Argument, QueryArgumentError, QueryDefinition, register

_METRICS = {
    "volume_kg": ("volume_kg", "sum"),
    "reps": ("reps", "sum"),
    "sets": ("session", "size"),
    "sessions": ("session", "nunique"),
    "max_weight_kg": ("weight_kg", "max"),
    "max_e1rm_kg": ("e1rm_kg", "max"),
    "max_reps": ("reps", "max"),
    "mean_reps": ("reps", "mean"),
}
_GROUPS = (
    "session",
    "date",
    "week",
    "month",
    "year",
    "exercise",
    "muscle",
    "movement",
    "set_type",
    "set",
)
_DETAIL = [
    "date",
    "session",
    "exercise",
    "set_index",
    "set_type",
    "weight_kg",
    "reps",
    "volume_kg",
    "e1rm_kg",
]


def _matching_sets(df: pd.DataFrame, plan: dict[str, Any]) -> pd.DataFrame:
    # Number sessions before filtering. Neither a raw id nor a workout title
    # belongs in the prompt, and a date alone can refer to two sessions.
    identity = ["workout_date", "workout_id"]
    if "start_time" in df:
        identity.insert(1, "start_time")
    labels = {
        "workout_date": "date",
        "exercise_title": "exercise",
        "primary_muscle": "muscle",
        "movement_pattern": "movement",
        "weight_kg_load": "weight_kg",
    }
    fields = [
        *identity,
        "exercise_title",
        "primary_muscle",
        "weight_kg_load",
        "set_index",
        "set_type",
        "is_working",
        "is_warmup",
        "reps",
        "volume_kg",
        "e1rm_kg",
    ]
    if "movement_pattern" in df:
        fields.append("movement_pattern")
    rows = df[fields].sort_values(identity, kind="stable").reset_index(drop=True)
    rows["session"] = rows.groupby(identity, sort=False, dropna=False).ngroup() + 1
    rows = rows.rename(columns=labels)
    if "movement" not in rows:
        rows["movement"] = "unmapped"
    rows["movement"] = rows["movement"].fillna("unmapped")
    if plan["scope"] != "all":
        rows = rows[rows["is_" + plan["scope"]]]
    if "start" in plan:
        rows = rows[rows["date"] >= date.fromisoformat(plan["start"])]
    if "end" in plan:
        rows = rows[rows["date"] <= date.fromisoformat(plan["end"])]
    if "session" in plan:
        rows = rows[rows["session"] == plan["session"]]
    if "exercises" in plan:
        rows = rows[rows["exercise"].isin(plan["exercises"])]
    for label in ("muscle", "movement"):
        if label in plan:
            rows = rows[rows[label].str.casefold() == plan[label].casefold()]
    return rows


def _aggregate(rows: pd.DataFrame, groups: list[str], metric: str) -> pd.DataFrame:
    for period, frequency in (("week", "W-SUN"), ("month", "M"), ("year", "Y")):
        if period in groups:
            rows[period] = pd.to_datetime(rows["date"]).dt.to_period(frequency).astype(str)
    if not groups:
        rows["_total"] = 0
    keys = groups or ["_total"]
    columns = {
        "first_date": ("date", "min"),
        "last_date": ("date", "max"),
        "sets": _METRICS["sets"],
        "sessions": _METRICS["sessions"],
        metric: _METRICS[metric],
    }
    summary = (
        rows.groupby(keys, sort=False, dropna=False, observed=True).agg(**columns).reset_index()
    )
    source, operation = _METRICS[metric]
    if operation == "max":
        peaks = rows.dropna(subset=[source]).sort_values(source, ascending=False, kind="stable")
        peaks = peaks.drop_duplicates(keys).assign(
            peak_date=lambda r: r["date"], peak_session=lambda r: r["session"]
        )
        summary = summary.merge(peaks[[*keys, "peak_date", "peak_session"]], on=keys, how="left")
    return summary if groups else summary.drop(columns="_total")


def workouts(df: pd.DataFrame, plan: dict[str, Any]) -> dict[str, Any]:
    if "start" in plan and "end" in plan and plan["start"] > plan["end"]:
        raise QueryArgumentError("invalid_argument", "The start date must not follow the end date.")
    groups = plan.get("group_by", [])
    metric = plan["metric"]
    order = plan["order"]
    detail = groups == ["set"]
    if detail and order in ("highest", "lowest") and metric in ("sessions", "sets"):
        raise QueryArgumentError(
            "invalid_argument", "Rank individual sets by load, reps or volume."
        )
    rows = _matching_sets(df, plan) if not df.empty else df
    if rows.empty:
        return {
            "matched_sets": 0,
            "matched_sessions": 0,
            "total_rows": 0,
            "truncated": False,
            "rows": [],
        }

    evidence = rows[_DETAIL] if detail else _aggregate(rows, groups, metric)
    if order in ("highest", "lowest"):
        sort_key = _METRICS[metric][0] if detail else metric
    elif detail:
        sort_key = "session"
    else:
        sort_key = "first_date" if order == "oldest" else "last_date"
    ranked = evidence.sort_values(sort_key, ascending=order in ("lowest", "oldest"), kind="stable")
    shown = ranked.head(plan["limit"]).copy()
    for column in ("date", "first_date", "last_date", "peak_date"):
        if column in shown:
            shown[column] = shown[column].astype("string")
    return {
        "matched_sets": len(rows),
        "matched_sessions": int(rows["session"].nunique()),
        "total_rows": len(ranked),
        "truncated": len(ranked) > len(shown),
        "rows": json.loads(shown.to_json(orient="records", double_precision=3)),
    }


register(
    QueryDefinition(
        name="workouts",
        description=(
            "Search all loaded sets. Filters intersect. Aggregate all matches before ranking. "
            "Omit group_by for one total. For comparisons group by exercise and period, "
            "or send separate plans for separate windows."
        ),
        arguments=(
            Argument("start", "date", "Inclusive YYYY-MM-DD.", required=False),
            Argument("end", "date", "Inclusive YYYY-MM-DD.", required=False),
            Argument("exercises", "exercises", "Array of 1-12 logged names.", required=False),
            Argument("muscle", "label", "Exact primary muscle.", required=False),
            Argument("movement", "label", "Exact movement pattern.", required=False),
            Argument(
                "session",
                "int",
                "Session number from a previous answer.",
                required=False,
                maximum=2_147_483_647,
            ),
            Argument(
                "scope",
                "choice",
                "Volume and e1RM use working sets only.",
                required=False,
                default="working",
                choices=("working", "warmup", "all"),
            ),
            Argument(
                "group_by",
                "dimensions",
                "Array of 1-2 groups, or ['set'] for individual sets.",
                required=False,
                choices=_GROUPS,
            ),
            Argument(
                "metric",
                "choice",
                "Aggregate or set ranking metric.",
                required=False,
                default="volume_kg",
                choices=tuple(_METRICS),
            ),
            Argument(
                "order",
                "choice",
                "By metric or date.",
                required=False,
                default="highest",
                choices=("highest", "lowest", "newest", "oldest"),
            ),
            Argument("limit", "int", "Return 1-24 rows.", required=False, default=12, maximum=24),
        ),
        run=workouts,
        strict=True,
    )
)
