"""The Coach chat turn.

A turn normally takes two provider calls. The first receives the **orientation payload** —
every exercise the user has logged with its movement pattern, plus headline
stats — and replies with a batch of queries it wants run. Those queries execute
in Pandas through the query surface, and their results go back to the model,
which writes the answer.

The model chooses *which* query runs; it never authors the computation, so every
figure it states was calculated by tested code. See ADR-0001.

The previous design assembled one flat context dict *before* the model saw the
question, from a keyword guess at which exercises were mentioned, so anything
nobody pre-computed came back as "that isn't in the loaded summary".
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

import pandas as pd

from .. import analytics, metrics
from ..usage_limits import LimitedProvider, UsagePolicy, estimate_tokens
from . import prompts as _prompts
from . import queries
from .exercise_names import find_mentioned_exercises
from .providers import Message, chat_with_effort

MAX_HISTORY_TURNS = 8

_TREND_MONTHS = 6
# Headline stats only. Per-exercise detail is retrieved on demand now, so this
# is a readability bound on the orientation payload, not a quota workaround —
# every lift is still named in `exercises`, which is where the model draws its
# query arguments from.
_MAX_HEADLINE_LIFTS = 10

# Query selection is mechanical; the coaching judgement is in the answer. Both
# are ignored by providers that do not support per-call reasoning effort.
SELECTION_EFFORT = "low"
ANSWER_EFFORT = "high"

_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _movement_patterns(df: pd.DataFrame) -> dict[str, str]:
    if "movement_pattern" not in df.columns:
        return {}
    pairs = df[["exercise_title", "movement_pattern"]].dropna().drop_duplicates(
        subset="exercise_title"
    )
    return {str(row.exercise_title): str(row.movement_pattern) for row in pairs.itertuples()}


def build_orientation_payload(df: pd.DataFrame) -> dict:
    """What the Coach knows before it asks for anything.

    Every logged exercise appears by name with its movement pattern. That is a
    hard requirement rather than a budget-permitting nicety: it is the
    vocabulary the model draws query arguments from, and the guarantee that it
    never invents a lift the user does not do.
    """
    if df.empty:
        return {"empty": True}

    working_all = df[df["is_working"]]
    today = pd.to_datetime(df["workout_date"]).max().date()
    last30_start = today - timedelta(days=30)

    win = df[df["workout_date"] >= last30_start]
    working = win[win["is_working"]] if not win.empty else win
    sessions = win.drop_duplicates("workout_id")

    all_names = queries.logged_exercises(df)
    patterns = _movement_patterns(df)
    exercises = [
        {"exercise": name, "movement_pattern": patterns.get(name, "unmapped")}
        for name in all_names
    ]

    strongest: list[dict[str, Any]] = []
    for exercise in all_names:
        status = analytics.plateau_status(df, exercise, today=today)
        if status is None:
            continue
        strongest.append(
            {
                "exercise": exercise,
                "all_time_best_e1rm_kg": round(status.all_time_max_e1rm, 1),
                "current_e1rm_kg": round(status.current_e1rm, 1),
                "days_since_pr": status.days_since_pr,
                "status": status.status,
            }
        )
    strongest.sort(key=lambda item: -item["all_time_best_e1rm_kg"])

    # Volume by muscle over the last 90 days.
    muscle_volume: list[dict[str, Any]] = []
    recent = working_all[working_all["workout_date"] >= today - timedelta(days=90)]
    if not recent.empty:
        totals = recent.groupby("primary_muscle")["volume_kg"].sum().sort_values(ascending=False)
        muscle_volume = [
            {"muscle": muscle, "volume_kg_90d": round(float(value), 1)}
            for muscle, value in totals.items()
        ]

    # Push:pull over the last 8 weeks.
    push_pull: list[dict[str, Any]] = []
    pp = metrics.weekly_push_pull(df)
    if not pp.empty:
        for row in pp.tail(8).itertuples():
            ratio = getattr(row, "push_pull_ratio", None)
            push_pull.append(
                {
                    "week": str(pd.to_datetime(row.week).date()),
                    "push_kg": round(float(row.push), 1),
                    "pull_kg": round(float(row.pull), 1),
                    "pull_per_push": None if pd.isna(ratio) else round(float(ratio), 2),
                }
            )

    # Monthly training volume, so "what's my trend" has something to stand on.
    monthly: list[dict[str, Any]] = []
    if not working_all.empty:
        by_month = working_all.copy()
        by_month["month"] = pd.to_datetime(by_month["workout_date"]).dt.to_period("M")
        grouped = (
            by_month.groupby("month")
            .agg(volume_kg=("volume_kg", "sum"), sessions=("workout_id", "nunique"))
            .reset_index()
            .tail(_TREND_MONTHS)
        )
        monthly = [
            {
                "month": str(row.month),
                "volume_kg": round(float(row.volume_kg), 1),
                "sessions": int(row.sessions),
            }
            for row in grouped.itertuples()
        ]

    plateaus = analytics.all_plateaus(df, min_sessions=5, today=today)
    plateau_brief = [
        {
            "exercise": item.exercise,
            "status": item.status,
            "current_e1rm_kg": round(item.current_e1rm, 1),
            "all_time_best_e1rm_kg": round(item.all_time_max_e1rm, 1),
            "last_pr_date": str(item.last_pr_date) if item.last_pr_date else None,
            "days_since_pr": item.days_since_pr,
        }
        for item in plateaus
        if item.status in ("plateaued", "regressing") and item.all_time_max_e1rm >= 40
    ][:10]

    return {
        "today": today.isoformat(),
        "history_starts": str(df["workout_date"].min()),
        "lifetime_sessions": int(df["workout_id"].nunique()),
        "lifetime_volume_kg": round(float(working_all["volume_kg"].sum()), 1),
        "session_count_30d": len(sessions),
        "total_volume_kg_30d": float(working["volume_kg"].sum()) if not working.empty else 0.0,
        "current_streak_days": metrics.current_streak(df, today=today),
        "longest_streak_days": metrics.longest_streak(df),
        "monthly_totals": monthly,
        "exercises": exercises,
        "primary_muscles": sorted(df["primary_muscle"].dropna().unique().tolist()),
        "strongest_lifts": strongest[:_MAX_HEADLINE_LIFTS],
        "muscle_volume_90d": muscle_volume,
        "weekly_push_pull": push_pull,
        "plateau_watch": plateau_brief,
    }


def parse_query_batch(reply: str) -> list[dict] | None:
    """The query batch the model asked for, or None if the reply was prose.

    Models wrap JSON in commentary and fences often enough that a strict parse
    would spend a repair round on cosmetics.
    """
    candidates: list[str] = [match.group(1) for match in _JSON_BLOCK.finditer(reply)]
    start = reply.find("{")
    end = reply.rfind("}")
    if start != -1 and end > start:
        candidates.append(reply[start : end + 1])

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except (ValueError, RecursionError):
            continue
        if (
            isinstance(parsed, Mapping)
            and isinstance(parsed.get("queries"), list)
            and all(isinstance(item, Mapping) for item in parsed["queries"])
        ):
            return parsed["queries"]
    return None


def _last_discussed_exercise(
    question: str, history: Sequence[tuple[str, str]], exercises: list[str]
) -> str | None:
    matches = find_mentioned_exercises(question, exercises)
    if not matches:
        for _, content in reversed(list(history)[-6:]):
            matches = find_mentioned_exercises(content, exercises)
            if matches:
                break
    return matches[0] if len(matches) == 1 else None


def _apply_carry_over(
    requests: list[dict],
    question: str,
    history: Sequence[tuple[str, str]],
    exercises: list[str],
) -> list[dict]:
    """Fill an omitted exercise argument from the conversation.

    "and the trend?" names no lift, and a model that drops the argument would
    otherwise earn an invalid_argument error for a question a reader would find
    perfectly clear.
    """
    inherited: str | None = None
    filled: list[dict] = []
    for request in requests:
        raw = request.get("arguments", {})
        if request.get("query") == "workouts" or not isinstance(raw, Mapping):
            filled.append(request)
            continue
        arguments = dict(raw)
        named = arguments.get("exercise")
        if not (isinstance(named, str) and named.strip()):
            if inherited is None:
                inherited = _last_discussed_exercise(question, history, exercises)
            if inherited is not None:
                arguments["exercise"] = inherited
        filled.append({"query": request.get("query"), "arguments": arguments})
    return filled


def _history_messages(history: Sequence[tuple[str, str]]) -> list[Message]:
    capped = list(history)[-(MAX_HISTORY_TURNS * 2):]
    return [
        Message(role=role, content=content)  # type: ignore[arg-type]
        for role, content in capped
        if role in ("user", "assistant")
    ]


def build_selection_messages(
    orientation: dict,
    history: Sequence[tuple[str, str]],
    user_input: str,
) -> list[Message]:
    messages: list[Message] = [
        Message(
            role="system",
            content=_prompts.chat_selection_prompt(
                orientation, queries.menu(), queries.MAX_BATCH_SIZE
            ),
        )
    ]
    messages.extend(_history_messages(history))
    messages.append(Message(role="user", content=user_input))
    return messages


def build_answer_messages(
    orientation: dict,
    results: list[dict],
    history: Sequence[tuple[str, str]],
    user_input: str,
    personality: str = "default",
) -> list[Message]:
    messages: list[Message] = [
        Message(
            role="system",
            content=_prompts.chat_answer_prompt(orientation, results, personality),
        )
    ]
    messages.extend(_history_messages(history))
    messages.append(Message(role="user", content=user_input))
    return messages


def _bounded_answer(
    orientation: dict, results: list[dict], turns: list[tuple[str, str]],
    question: str, personality: str, remaining: int,
) -> list[Message]:
    """Reduce returned evidence, never the sets used for the computation."""
    while True:
        messages = build_answer_messages(orientation, results, turns, question, personality)
        if estimate_tokens(messages) < remaining:
            return messages
        reducible = [
            entry["result"] for entry in results
            if entry.get("query") == "workouts" and len(entry.get("result", {}).get("rows", [])) > 1
        ]
        if reducible:
            largest = max(reducible, key=lambda result: len(result["rows"]))
            largest["rows"] = largest["rows"][:len(largest["rows"]) // 2]
            largest["truncated"] = True
            continue
        return build_answer_messages(orientation, [{
            "error": {"code": "evidence_too_large",
                      "message": "Results omitted. Ask for fewer lookups or a narrower window."}
        }], turns, question, personality)


def answer_chat_turn(
    df: pd.DataFrame,
    user_input: str,
    *,
    provider: Any,
    history: Sequence[tuple[str, str]] | None = None,
    personality: str = "default",
    timeout: float = 180.0,
) -> str:
    """One Coach chat turn, from question to answer text.

    Retry a malformed selection once. If neither reply contains a query
    batch, answer from orientation alone.
    """
    turns = list(history or [])[-(MAX_HISTORY_TURNS * 2):]
    orientation = build_orientation_payload(df)

    policy = provider.policy if isinstance(provider, LimitedProvider) else UsagePolicy()
    budget = policy.max_input_tokens
    # Leave room for the repair instruction and at least one row per lookup.
    while True:
        messages = build_selection_messages(orientation, turns, user_input)
        base_answer = build_answer_messages(orientation, [], turns, user_input, personality)
        if 2 * estimate_tokens(messages) + estimate_tokens(base_answer) + 2000 < budget:
            break
        if not turns:
            return (
                "The exercise catalogue and question exceed the Coach input budget. "
                "No lookup ran."
            )
        turns = turns[2:]
    if isinstance(provider, LimitedProvider):
        provider.check_chat_headroom()
    budget -= estimate_tokens(messages)
    selection = chat_with_effort(
        provider,
        messages,
        timeout=timeout,
        reasoning_effort=SELECTION_EFFORT,
    )

    requested = parse_query_batch(selection)
    if requested is None:
        repair = Message(
            role="system",
            content=(
                "Your previous reply could not be parsed as a JSON query batch. "
                "Try again using the required format.\n\n" + messages[0].content
            ),
        )
        messages = [repair, *messages[1:]]
        budget -= estimate_tokens(messages)
        selection = chat_with_effort(
            provider,
            messages,
            timeout=timeout,
            reasoning_effort=SELECTION_EFFORT,
        )
        requested = parse_query_batch(selection)

    results: list[dict] = []
    if requested:
        requested = _apply_carry_over(
            requested, user_input, turns, queries.logged_exercises(df)
        )
        results = queries.run_batch(df, requested)

    return chat_with_effort(
        provider,
        _bounded_answer(orientation, results, turns, user_input, personality, budget),
        timeout=timeout,
        reasoning_effort=ANSWER_EFFORT,
    )
