"""Full-history Coach queries over synthetic, deliberately unsorted training data."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from iron_trail import config, ingest
from iron_trail.coach import chat, queries
from iron_trail.coach.providers import Message, TokenUsage
from iron_trail.coach.providers.mock import MockProvider
from iron_trail.usage_limits import (
    CallKind,
    InMemoryUsageRepository,
    LimitedProvider,
    UsageLimiter,
    UsageLimitExceeded,
    UsagePolicy,
    estimate_tokens,
    token_cost_eur,
)


def training_history() -> pd.DataFrame:
    rows = []

    def add(day: str, session: int, lift: str, kg: int, reps: int, warmup: bool = False) -> None:
        rows.append(
            {
                "workout_date": date.fromisoformat(day),
                "workout_id": session,
                "exercise_title": lift,
                "primary_muscle": "Chest" if lift.startswith("Bench") else "Back",
                "movement_pattern": "horizontal_push" if lift.startswith("Bench") else "row",
                "movement_type": "push" if lift.startswith("Bench") else "pull",
                "set_type": "warmup" if warmup else "normal",
                "set_index": len(rows),
                "is_warmup": warmup,
                "is_working": not warmup,
                "weight_kg_load": kg,
                "reps": reps,
                "volume_kg": 0.0 if warmup else float(kg * reps),
                "e1rm_kg": None if warmup else kg * (1 + reps / 30),
                "title": "PRIVATE-TITLE",
                "description": "PRIVATE-DESCRIPTION",
                "exercise_notes": "PRIVATE-NOTES",
            }
        )

    for number, day in enumerate(pd.date_range("2020-01-01", periods=360, freq="7D")):
        add(str(day.date()), 100 + number, "Row", 30, 5)
    add("2018-01-10", 1, "Bench (Barbell)", 20, 10, True)
    add("2018-01-10", 1, "Bench (Barbell)", 80, 10)
    add("2018-01-10", 1, "Bench (Barbell)", 70, 8)
    add("2018-01-10", 2, "Bench (Dumbbell)", 40, 10)
    add("2018-02-01", 3, "Bench (Barbell)", 90, 3)
    add("2018-02-01", 3, "Bench (Dumbbell)", 45, 6)
    add("2026-12-01", 999, "Row", 151, 1)
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def history() -> pd.DataFrame:
    return training_history()


def test_ranks_complete_sessions_before_limiting_and_drills_into_same_day(history):
    result = queries.run_query(history, "workouts", {"group_by": ["session"], "limit": 1})["result"]
    assert result["matched_sets"] == 366
    assert result["total_rows"] == 364
    assert result["truncated"]
    (best,) = result["rows"]
    assert (best["first_date"], best["volume_kg"], best["sets"]) == ("2018-01-10", 1360, 2)

    detail = queries.run_query(
        history,
        "workouts",
        {
            "group_by": ["set"],
            "session": best["session"],
            "scope": "all",
            "order": "oldest",
        },
    )["result"]
    assert [(s["weight_kg"], s["reps"], s["set_type"]) for s in detail["rows"]] == [
        (20, 10, "warmup"),
        (80, 10, "normal"),
        (70, 8, "normal"),
    ]
    assert "PRIVATE" not in json.dumps(detail)
    assert "workout_id" not in json.dumps(detail)


def test_filters_then_compares_lifts_by_month_and_ranks_late_peak(history):
    result = queries.run_query(
        history,
        "workouts",
        {
            "start": "2018-01-10",
            "end": "2018-02-01",
            "group_by": ["month", "exercise"],
            "exercises": ["Bench (Barbell)", "Bench (Dumbbell)"],
            "order": "oldest",
        },
    )["result"]
    assert {(r["month"], r["exercise"]): r["volume_kg"] for r in result["rows"]} == {
        ("2018-01", "Bench (Barbell)"): 1360,
        ("2018-01", "Bench (Dumbbell)"): 400,
        ("2018-02", "Bench (Barbell)"): 270,
        ("2018-02", "Bench (Dumbbell)"): 270,
    }
    peak = queries.run_query(
        history,
        "workouts",
        {
            "movement": "row",
            "metric": "max_weight_kg",
            "group_by": ["session"],
            "limit": 1,
        },
    )["result"]["rows"][0]
    assert (peak["max_weight_kg"], peak["first_date"]) == (151, "2026-12-01")


def test_volume_trend_and_warmup_scope_are_distinct(history):
    result = queries.run_query(
        history,
        "workouts",
        {
            "muscle": "chest",
            "group_by": ["month"],
            "order": "oldest",
        },
    )["result"]
    assert [(r["month"], r["volume_kg"], r["sessions"]) for r in result["rows"]] == [
        ("2018-01", 1760, 2),
        ("2018-02", 540, 1),
    ]
    warmup = queries.run_query(
        history,
        "workouts",
        {
            "scope": "warmup",
            "metric": "reps",
        },
    )["result"]["rows"]
    assert [(r["sets"], r["reps"]) for r in warmup] == [(1, 10)]
    empty = queries.run_query(history, "workouts", {"end": "2010-01-01"})["result"]
    assert empty["matched_sets"] == 0 and empty["rows"] == []


@pytest.mark.parametrize(
    "plan",
    [
        {"metric": "title"},
        {"group_by": ["description"]},
        {"filter": "exercise_notes"},
        {"start": "2018-02-31"},
        {"start": "2020-01-01", "end": "2019-01-01"},
        {"group_by": ["set", "exercise"]},
        {"group_by": [["month"]]},
        {"limit": True},
        {"session": 1.5},
        {"scope": "everything"},
        {"exercises": []},
        {"limit": 1000000},
    ],
)
def test_invalid_plans_never_broaden_the_search(history, plan):
    assert queries.run_query(history, "workouts", plan)["error"]["code"] == "invalid_argument"


def test_ambiguous_exercise_offers_options_instead_of_combining_lifts(history):
    error = queries.run_query(history, "workouts", {"exercises": ["Bench"]})["error"]
    assert error["code"] == "ambiguous_exercise"
    assert set(error["did_you_mean"]) == {"Bench (Barbell)", "Bench (Dumbbell)"}


class Script(MockProvider):
    def __init__(self, replies: list[str]) -> None:
        super().__init__(replies)
        self.calls: list[list[Message]] = []

    def chat(self, messages: list[Message], *, timeout: float = 120.0) -> str:
        self.calls.append(messages)
        return super().chat(messages, timeout=timeout)

    def evidence(self) -> list[dict]:
        prompt = self.calls[-1][0].content
        return json.loads(prompt.split("QUERY RESULTS JSON:\n```json\n")[1].split("\n```")[0])


def plans(*arguments: dict) -> str:
    return json.dumps({"queries": [{"query": "workouts", "arguments": a} for a in arguments]})


def test_fifteen_repaired_questions_bill_only_actual_usage(history, monkeypatch):
    monkeypatch.delenv("IRONTRAIL_CHAT_DAILY_LIMIT", raising=False)
    monkeypatch.delenv("IRONTRAIL_CHAT_MONTHLY_LIMIT", raising=False)
    limiter = UsageLimiter(InMemoryUsageRepository(), UsagePolicy.from_environment())
    script = Script(["bad", plans({}), "Done."] * 15)
    script.last_usage = TokenUsage(input_tokens=123, output_tokens=45)
    provider = LimitedProvider(script, limiter, "synthetic", CallKind.CHAT)
    for _ in range(15):
        assert chat.answer_chat_turn(history, "Volume?", provider=provider) == "Done."
    with pytest.raises(UsageLimitExceeded):
        chat.answer_chat_turn(history, "Volume?", provider=provider)
    usage = limiter.snapshot("synthetic")
    assert len(script.calls) == usage.chat_daily == 45
    assert usage.global_monthly_cost_eur == pytest.approx(45 * token_cost_eur(123, 45, limiter.policy))


def test_question_estimate_resets_by_user_and_month(history):
    now = datetime(2026, 12, 31, tzinfo=UTC)
    policy = UsagePolicy(chat_monthly=4)
    limiter = UsageLimiter(InMemoryUsageRepository(), policy, clock=lambda: now)
    script = Script([plans({}), "Done."])
    provider = LimitedProvider(script, limiter, "one", CallKind.CHAT)
    chat.answer_chat_turn(history, "Volume?", provider=provider)
    assert len(script.calls) == 2
    assert limiter.snapshot("one").chat_questions_remaining(policy) == 0
    assert limiter.snapshot("two").chat_questions_remaining(policy) == 1
    now = datetime(2027, 1, 1, tzinfo=UTC)
    assert limiter.snapshot("one").chat_questions_remaining(policy) == 1
    fresh = LimitedProvider(Script(["bad", plans({}), "Done."]), limiter, "one", CallKind.CHAT)
    assert chat.answer_chat_turn(history, "Volume?", provider=fresh) == "Done."
    assert limiter.snapshot("one").chat_monthly == 3


def test_shared_budget_still_stops_an_answer_after_a_billed_selection(history):
    policy = UsagePolicy(global_monthly_cost_eur=0.01)
    limiter = UsageLimiter(InMemoryUsageRepository(), policy)
    script = Script([plans({}), "Must not be called."])
    script.last_usage = TokenUsage(input_tokens=100, output_tokens=5000)
    provider = LimitedProvider(script, limiter, "one", CallKind.CHAT)
    with pytest.raises(UsageLimitExceeded, match="budget"):
        chat.answer_chat_turn(history, "Volume?", provider=provider)
    assert len(script.calls) == 1
    assert limiter.snapshot("two").global_monthly_cost_eur == pytest.approx(
        token_cost_eur(100, 5000, policy)
    )


@pytest.mark.parametrize("remaining", [0, 1, 2])
@pytest.mark.parametrize("period", ["chat_daily", "chat_monthly"])
def test_chat_requires_repair_headroom_including_pending_calls(history, remaining, period):
    policy = UsagePolicy(**{period: remaining + 1})
    limiter = UsageLimiter(InMemoryUsageRepository(), policy)
    limiter.reserve("synthetic", CallKind.CHAT, input_tokens=1)
    script = Script([plans({}), "Done."])
    provider = LimitedProvider(script, limiter, "synthetic", CallKind.CHAT)
    with pytest.raises(UsageLimitExceeded):
        chat.answer_chat_turn(history, "Volume?", provider=provider)
    assert not script.calls
    assert limiter.snapshot("synthetic").chat_daily == 1


@pytest.mark.parametrize("name", sorted(queries.registry()))
def test_every_registered_query_keeps_workout_free_text_out_of_chat(name):
    frame = ingest.load_and_clean(config.SAMPLE_CSV, body_weight_kg=84.0)
    for field in ("title", "description", "exercise_notes"):
        frame[field] = f"PRIVATE-CANARY-{field}"
    args = {
        arg.name: "Bench Press (Barbell)"
        for arg in queries.registry()[name].arguments if arg.required and arg.kind == "exercise"
    }
    if name == "workouts":
        args["group_by"] = ["set"]
    batch = json.dumps({"queries": [{"query": name, "arguments": args}]})
    script = Script(["bad", batch, "Done."])
    chat.answer_chat_turn(frame, "Check this exercise.", provider=script)
    (result,) = script.evidence()
    assert result["query"] == name and "result" in result
    assert len(script.calls) == 3
    assert all("PRIVATE-CANARY" not in msg.content for call in script.calls for msg in call)


def test_comparison_and_trend_reach_the_answer_without_history_narrowing(history):
    provider = Script(
        [
            plans(
                {"group_by": ["exercise", "month"], "end": "2018-02-28", "order": "oldest"},
                {"muscle": "Chest", "group_by": ["month"], "order": "oldest"},
            ),
            "Chest volume dropped from 1760 kg to 540 kg.",
        ]
    )
    chat.answer_chat_turn(
        history,
        "Compare both benches and chest volume in Jan and Feb 2018.",
        history=[("user", "Show my Row.")],
        provider=provider,
    )
    comparison, trend = provider.evidence()
    assert [r["volume_kg"] for r in comparison["result"]["rows"]] == [1360, 400, 270, 270]
    assert [r["volume_kg"] for r in trend["result"]["rows"]] == [1760, 540]
    assert provider.call_count == 2


def test_repair_with_six_large_lookups_fits_turn_budget_without_leaking_data(history):
    request = {"group_by": ["set"], "order": "newest", "limit": 24}
    provider = Script(["not JSON", plans(*[request] * 6), "The latest row was 151 kg."])
    chat.answer_chat_turn(
        history,
        "Show the latest sets.",
        provider=provider,
        history=[("user", "history " * 800), ("assistant", "answer " * 800)] * 8,
    )
    assert provider.call_count == 3
    assert sum(map(estimate_tokens, provider.calls)) < UsagePolicy().max_input_tokens
    assert all("PRIVATE" not in msg.content for call in provider.calls for msg in call)
    for lookup in provider.evidence():
        result = lookup["result"]
        assert result["rows"][0]["weight_kg"] == 151
        assert result["truncated"] and 0 < len(result["rows"]) <= 24
        assert result["total_rows"] == 366


@pytest.mark.parametrize(
    "bad_request",
    [
        {"query": "workouts", "arguments": ["Chest"]},
        {"query": "workouts", "arguments": None},
        {"query": "workouts", "muscle": "Chest"},
    ],
)
def test_bad_filter_container_never_executes_an_unfiltered_query(history, bad_request):
    provider = Script([json.dumps({"queries": [bad_request]}), "Clarify."])
    chat.answer_chat_turn(history, "Chest only.", provider=provider)
    assert provider.evidence()[0]["error"]["code"] == "invalid_argument"
    assert provider.call_count == 2


def test_ingested_set_detail_uses_effective_load_and_bills_each_call():
    frame = ingest.load_and_clean(config.SAMPLE_CSV, body_weight_kg=84.0)
    provider = Script(
        [
            "bad batch",
            plans(
                {
                    "exercises": ["Bench Press (Barbell)"],
                    "group_by": ["set"],
                    "start": "2026-05-13",
                    "metric": "max_weight_kg",
                    "limit": 1,
                }
            ),
            "82.5 kg for eight.",
        ]
    )
    provider.last_usage = TokenUsage(input_tokens=123, output_tokens=45)
    repo = InMemoryUsageRepository()
    metered = LimitedProvider(
        provider, UsageLimiter(repo, UsagePolicy()), "synthetic", CallKind.CHAT
    )
    answer = chat.answer_chat_turn(frame, "My heaviest bench on May 13?", provider=metered)
    assert answer == "82.5 kg for eight."
    (row,) = provider.evidence()[0]["result"]["rows"]
    assert (row["weight_kg"], row["date"], row["reps"]) == (82.5, "2026-05-13", 8)
    assert [(e.status, e.input_tokens, e.output_tokens) for e in repo.events.values()] == [
        ("completed", 123, 45)
    ] * 3


def test_distinct_start_times_can_share_a_coarse_workout_id(history):
    same_day = history[history["workout_date"] == date(2018, 1, 10)].copy()
    same_day["start_time"] = pd.to_datetime(
        same_day["workout_id"].map({1: "2018-01-10 08:00", 2: "2018-01-10 08:10"})
    )
    same_day["workout_id"] = 123
    result = queries.run_query(same_day, "workouts", {"group_by": ["session"]})["result"]
    assert [(r["session"], r["volume_kg"]) for r in result["rows"]] == [(1, 1360), (2, 400)]


def test_streamlit_preserves_the_ingested_session_for_a_followup(monkeypatch):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    from iron_trail import sidebar
    from iron_trail.coach.providers import mock

    monkeypatch.setenv("COACH_LLM", "mock")
    monkeypatch.delenv("IRONTRAIL_MODE", raising=False)
    frame = ingest.load_and_clean(config.SAMPLE_CSV, body_weight_kg=84.0)
    monkeypatch.setattr(sidebar, "render_data_source", lambda: (frame, "sample", 84.0))
    provider = Script(
        [
            plans({"group_by": ["session"], "limit": 1}),
            "Session 39 on 2026-05-12: 15197 kg.",
            plans({"session": 39, "group_by": ["set"], "order": "oldest", "limit": 24}),
            "Your first working set was 107.5 kg for seven.",
        ]
    )
    monkeypatch.setattr(mock, "MockProvider", lambda: provider)
    page = Path(__file__).parents[1] / "pages" / "6_💬_Coach.py"
    app = AppTest.from_file(str(page), default_timeout=60).run()
    app.chat_input[0].set_value("Highest-volume session?").run()
    assert not app.exception
    (best,) = provider.evidence()[0]["result"]["rows"]
    assert (best["session"], best["volume_kg"], best["first_date"]) == (39, 15197, "2026-05-12")
    app.chat_input[0].set_value("What were the sets?").run()
    assert not app.exception
    assert any("Session 39" in msg.content for msg in provider.calls[2])
    sets = provider.evidence()[0]["result"]["rows"]
    assert {row["session"] for row in sets} == {39}
    assert sum(row["volume_kg"] for row in sets) == 15197
    assert (sets[0]["weight_kg"], sets[0]["reps"]) == (107.5, 7)


def test_warmup_only_lift_is_in_the_planning_vocabulary(history):
    warm = history.copy()
    warm.loc[warm["is_warmup"], "exercise_title"] = "Warmup only"
    provider = Script([plans({"scope": "warmup", "exercises": ["Warmup only"]}), "One set."])
    chat.answer_chat_turn(warm, "Which lifts did I only warm up?", provider=provider)
    assert "Warmup only" in provider.calls[0][0].content
    assert provider.evidence()[0]["result"]["matched_sets"] == 1


def test_streamlit_drills_into_old_session_and_discards_history_on_dataset_change(
    history, monkeypatch
):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    from iron_trail import sidebar
    from iron_trail.coach.providers import mock

    monkeypatch.setenv("COACH_LLM", "mock")
    monkeypatch.delenv("IRONTRAIL_MODE", raising=False)
    frame = history
    monkeypatch.setattr(sidebar, "render_data_source", lambda: (frame, "synthetic", 84.0))
    answer = "Session 1 on 2018-01-10 totalled 1360 kg."
    provider = Script(
        [
            plans({"group_by": ["session"], "limit": 1}),
            answer,
            plans({"session": 1, "group_by": ["set"], "order": "oldest"}),
            "80 kg x 10, 70 kg x 8.",
            plans({"group_by": ["session"], "limit": 1}),
            "Only rows here.",
        ]
    )
    monkeypatch.setattr(mock, "MockProvider", lambda: provider)
    page = Path(__file__).parents[1] / "pages" / "6_💬_Coach.py"
    app = AppTest.from_file(str(page), default_timeout=60).run()
    app.chat_input[0].set_value("Which session has the most volume?").run()
    assert not app.exception
    (best,) = provider.evidence()[0]["result"]["rows"]
    assert (best["session"], best["volume_kg"], best["first_date"]) == (1, 1360, "2018-01-10")
    app.chat_input[0].set_value("Show the underlying sets.").run()
    assert not app.exception
    assert answer in [msg.content for msg in provider.calls[2]]
    assert [(r["weight_kg"], r["reps"]) for r in provider.evidence()[0]["result"]["rows"]] == [
        (80, 10),
        (70, 8),
    ]
    assert app.session_state["coach_chat_history"][-1] == ("assistant", "80 kg x 10, 70 kg x 8.")
    frame = history[history["exercise_title"] == "Row"]
    app.chat_input[0].set_value("Which session now?").run()
    assert not app.exception
    assert len(app.session_state["coach_chat_history"]) == 2
    assert all(
        "Bench" not in m.content and answer not in m.content for c in provider.calls[4:] for m in c
    )
    assert provider.evidence()[0]["result"]["matched_sets"] == 361
