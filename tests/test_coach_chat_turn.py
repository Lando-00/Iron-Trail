"""The Coach chat turn: orientation, a query batch, then an answer.

These tests drive the whole loop through a scripted provider, the way a real
turn runs. They assert what the Coach can answer and what it costs, not the
shape of any internal payload.
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from iron_trail import config, ingest
from iron_trail.coach import chat as coach_chat
from iron_trail.coach.providers import Message
from iron_trail.coach.providers.mock import MockProvider


@pytest.fixture(scope="module")
def frame() -> pd.DataFrame:
    return ingest.load_and_clean(config.SAMPLE_CSV, body_weight_kg=84.0)


class RecordingProvider:
    """A scripted provider that remembers what it was asked and how hard."""

    name = "recording"
    supports_reasoning_effort = True

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.calls: list[tuple[list[Message], str | None]] = []
        self.last_usage = None

    def chat(
        self,
        messages: list[Message],
        *,
        timeout: float = 120.0,
        reasoning_effort: str | None = None,
    ) -> str:
        self.calls.append((list(messages), reasoning_effort))
        if not self._replies:
            raise AssertionError("the loop made more provider calls than expected")
        return self._replies.pop(0)

    def prompt(self, call: int) -> str:
        return "\n".join(message.content for message in self.calls[call][0])


def batch(*requests: dict) -> str:
    return "Let me look that up.\n```json\n" + json.dumps({"queries": list(requests)}) + "\n```"


def history_request(exercise: str, months: int = 6) -> dict:
    return {"query": "exercise_history", "arguments": {"exercise": exercise, "months": months}}


def test_a_question_naming_a_lift_is_answered_from_retrieved_figures(
    frame: pd.DataFrame,
) -> None:
    provider = RecordingProvider(
        [batch(history_request("Squat (Barbell)")), "Your best squat is 136.2 kg."]
    )

    answer = coach_chat.answer_chat_turn(
        frame, "what is my best squat and the trend?", provider=provider
    )

    assert answer == "Your best squat is 136.2 kg."
    assert "136.2" in provider.prompt(1), "the answering pass must see the retrieved figures"


def test_a_normal_question_costs_exactly_two_provider_calls(frame: pd.DataFrame) -> None:
    provider = RecordingProvider([batch(history_request("Squat (Barbell)")), "Done."])

    coach_chat.answer_chat_turn(frame, "how are my squats?", provider=provider)

    assert len(provider.calls) == 2


def test_selection_runs_cheap_and_the_answer_runs_at_high_effort(
    frame: pd.DataFrame,
) -> None:
    """Query selection is mechanical; the coaching judgement is in pass two."""
    provider = RecordingProvider([batch(history_request("Squat (Barbell)")), "Done."])

    coach_chat.answer_chat_turn(frame, "how are my squats?", provider=provider)

    assert [effort for _, effort in provider.calls] == ["low", "high"]


def test_the_selection_pass_names_every_logged_exercise(frame: pd.DataFrame) -> None:
    provider = RecordingProvider([batch(history_request("Squat (Barbell)")), "Done."])

    coach_chat.answer_chat_turn(frame, "how are my squats?", provider=provider)

    prompt = provider.prompt(0)
    for exercise in frame["exercise_title"].unique():
        assert exercise in prompt, f"{exercise} must be nameable by the model"


def test_a_followup_stays_on_the_previously_discussed_lift(frame: pd.DataFrame) -> None:
    """"and the trend?" names no lift. The selection pass sees the conversation,
    and an omitted exercise argument still resolves to the last one discussed."""
    provider = RecordingProvider(
        [batch({"query": "exercise_history", "arguments": {"months": 4}}), "Trending up."]
    )
    history = [
        ("user", "What is my best squat?"),
        ("assistant", "Your best squat is 136.2 kg."),
    ]

    coach_chat.answer_chat_turn(
        frame, "and whats the trend for the last 4 months?", provider=provider, history=history
    )

    assert "What is my best squat?" in provider.prompt(0)
    assert "Squat (Barbell)" in provider.prompt(1)


def test_a_near_miss_argument_resolves_and_the_answer_pass_says_so(
    frame: pd.DataFrame,
) -> None:
    provider = RecordingProvider(
        [batch(history_request("romanian deadlifts")), "Your RDL is progressing."]
    )

    coach_chat.answer_chat_turn(frame, "how are my rdls?", provider=provider)

    assert "Romanian Deadlift (Barbell)" in provider.prompt(1)


def test_an_unresolvable_lift_reaches_the_answer_pass_as_a_typed_error(
    frame: pd.DataFrame,
) -> None:
    provider = RecordingProvider(
        [batch(history_request("Sissy Curl")), "You have never logged that."]
    )

    coach_chat.answer_chat_turn(frame, "how is my sissy curl?", provider=provider)

    assert "unknown_exercise" in provider.prompt(1)


def test_a_malformed_batch_gets_one_low_effort_repair_before_retrieval(
    frame: pd.DataFrame,
) -> None:
    provider = RecordingProvider(
        [
            "I would check your bench sets.",
            batch({"query": "exercise_sets", "arguments": {"exercise": "Bench Press (Barbell)"}}),
            "You benched 82.5 kg.",
        ]
    )

    answer = coach_chat.answer_chat_turn(frame, "what did I bench?", provider=provider)

    assert answer == "You benched 82.5 kg."
    assert [effort for _, effort in provider.calls] == ["low", "low", "high"]
    assert "what did I bench?" in provider.prompt(1)
    assert "could not be parsed" in provider.prompt(1)
    assert '"weight_kg": 82.5' in provider.prompt(2)


def test_a_failed_repair_degrades_to_an_orientation_only_answer(frame: pd.DataFrame) -> None:
    provider = RecordingProvider(
        ["I think you should squat more.", '{"queries": null}', "You have been consistent lately."]
    )

    answer = coach_chat.answer_chat_turn(frame, "how am I doing?", provider=provider)

    assert answer == "You have been consistent lately."
    assert len(provider.calls) == 3
    assert "Squat (Barbell)" in provider.prompt(2)
    assert "I think you should squat more." not in provider.prompt(2)
    assert "could not be parsed" not in provider.prompt(2)


@pytest.mark.parametrize(
    ("request_item", "outcome"),
    [
        ({"query": "invent_a_number"}, "unknown_query"),
        ({"query": "exercise_history", "arguments": {"months": "many"}}, "invalid_argument"),
        (history_request("Squat (Barbell)"), '"months": []'),
    ],
)
def test_query_errors_and_empty_results_do_not_trigger_repair(
    frame: pd.DataFrame, request_item: dict, outcome: str
) -> None:
    warmups_only = frame.copy()
    warmups_only.loc[warmups_only["exercise_title"] == "Squat (Barbell)", "is_working"] = False
    provider = RecordingProvider([batch(request_item), "No figures available."])

    coach_chat.answer_chat_turn(warmups_only, "how are my squats?", provider=provider)

    assert len(provider.calls) == 2
    assert outcome in provider.prompt(1)


def test_the_unscripted_mock_provider_still_produces_an_answer(
    frame: pd.DataFrame,
) -> None:
    """Local mock mode never emits a query batch; chat must still work."""
    provider = MockProvider()

    answer = coach_chat.answer_chat_turn(frame, "how am I doing?", provider=provider)

    assert answer.strip()
    assert provider.call_count == 3


def test_both_passes_together_stay_inside_the_input_budget(frame: pd.DataFrame) -> None:
    """Two passes per question means the combined input is the real ceiling."""
    from iron_trail.usage_limits import UsagePolicy, estimate_tokens

    provider = RecordingProvider([batch(history_request("Squat (Barbell)")), "Done."])
    history = [("user", "tell me more " * 20), ("assistant", "a long reply " * 60)] * 8

    coach_chat.answer_chat_turn(
        frame, "and the trend?", provider=provider, history=history
    )

    combined = sum(estimate_tokens(messages) for messages, _ in provider.calls)
    assert combined < UsagePolicy().max_input_tokens


def test_no_free_text_reaches_selection_repair_or_answer(frame: pd.DataFrame) -> None:
    """ADR-0002: workout titles, descriptions and exercise notes stay out."""
    secrets = frame.copy()
    for column in ("title", "description", "exercise_notes"):
        secrets[column] = "CANARY-" + column
    provider = RecordingProvider(["Not JSON", batch(history_request("Squat (Barbell)")), "Done."])

    coach_chat.answer_chat_turn(secrets, "how are my squats?", provider=provider)

    assert "CANARY" not in provider.prompt(0)
    assert "CANARY" not in provider.prompt(1)
    assert "CANARY" not in provider.prompt(2)


def test_an_empty_frame_answers_without_querying() -> None:
    provider = RecordingProvider([batch(), "You have not logged anything yet."])

    answer = coach_chat.answer_chat_turn(pd.DataFrame(), "how am I doing?", provider=provider)

    assert answer == "You have not logged anything yet."
    assert len(provider.calls) == 2


def test_asking_for_a_best_and_its_date_reaches_the_answer_pass(
    frame: pd.DataFrame,
) -> None:
    """The first deflection in the originating transcript: "the summary doesn't
    include the actual PR value"."""
    provider = RecordingProvider(
        [
            batch({"query": "pr_timeline", "arguments": {"exercise": "Bench Press (Barbell)"}}),
            "Your best bench is 110 kg, set on 6 May.",
        ]
    )

    coach_chat.answer_chat_turn(
        frame, "what is my best bench press and when did I set it?", provider=provider
    )

    answer_prompt = provider.prompt(1)
    assert "110.0" in answer_prompt
    assert "2026-05-06" in answer_prompt


def test_asking_what_reps_ive_been_doing_reaches_the_answer_pass(
    frame: pd.DataFrame,
) -> None:
    provider = RecordingProvider(
        [
            batch(
                {
                    "query": "exercise_sets",
                    "arguments": {"exercise": "Bench Press (Barbell)", "sessions": 2},
                }
            ),
            "You have been doing threes of eight at 82.5 kg.",
        ]
    )

    coach_chat.answer_chat_turn(
        frame, "what reps have I been doing on bench press?", provider=provider
    )

    answer_prompt = provider.prompt(1)
    assert '"weight_kg": 82.5' in answer_prompt
    assert '"set_order"' in answer_prompt


def test_asking_whether_a_lift_is_trained_fresh_reaches_the_answer_pass(
    frame: pd.DataFrame,
) -> None:
    provider = RecordingProvider(
        [
            batch(
                {
                    "query": "session_placement",
                    "arguments": {"exercise": "Incline Bench Press (Dumbbell)"},
                }
            ),
            "You train inclines third, after overhead press.",
        ]
    )

    coach_chat.answer_chat_turn(
        frame, "am I doing incline dumbbell press fresh or fatigued?", provider=provider
    )

    answer_prompt = provider.prompt(1)
    assert '"position": 3' in answer_prompt
    assert "Overhead Press (Barbell)" in answer_prompt


def test_asking_about_one_lift_can_surface_the_related_training(
    frame: pd.DataFrame,
) -> None:
    """"Ask about my bench and hear about my other pressing work too"."""
    provider = RecordingProvider(
        [
            batch(
                history_request("Bench Press (Barbell)"),
                {
                    "query": "related_exercises",
                    "arguments": {"exercise": "Bench Press (Barbell)"},
                },
            ),
            "Your bench is up, and your incline work has followed it.",
        ]
    )

    coach_chat.answer_chat_turn(frame, "how is my bench going?", provider=provider)

    answer_prompt = provider.prompt(1)
    assert "Incline Bench Press (Dumbbell)" in answer_prompt
    assert '"grouped_by": "movement_pattern"' in answer_prompt


def test_a_resolved_name_is_declared_to_the_answer_pass(frame: pd.DataFrame) -> None:
    """The user should be able to tell they were understood, and a wrong
    interpretation should be visible rather than silently answered."""
    provider = RecordingProvider(
        [batch(history_request("romanian deadlift")), "Your Romanian deadlift is climbing."]
    )

    coach_chat.answer_chat_turn(frame, "how are my rdls?", provider=provider)

    answer_prompt = provider.prompt(1)
    assert '"resolved_from"' in answer_prompt
    assert '"romanian deadlift"' in answer_prompt
    assert "Romanian Deadlift (Barbell)" in answer_prompt


def test_a_miss_and_a_hit_come_back_together_without_another_call(
    frame: pd.DataFrame,
) -> None:
    """An unknown name is not something the model needs another turn to fix —
    it is a fact the user should hear, delivered alongside the results."""
    provider = RecordingProvider(
        [
            batch(history_request("Squat (Barbell)"), history_request("Sissy Curl")),
            "Your squat is fine; you have never logged a sissy curl.",
        ]
    )

    coach_chat.answer_chat_turn(
        frame, "how are my squats and my sissy curls?", provider=provider
    )

    assert len(provider.calls) == 2, "a miss must not cost an extra provider call"
    answer_prompt = provider.prompt(1)
    assert "unknown_exercise" in answer_prompt
    assert '"did_you_mean"' in answer_prompt
    assert "136.2" in answer_prompt, "the successful query still answers"


def test_a_lift_that_was_never_logged_offers_alternatives(frame: pd.DataFrame) -> None:
    provider = RecordingProvider(
        [batch(history_request("Sissy Curl")), "You have never logged that lift."]
    )

    coach_chat.answer_chat_turn(frame, "how is my sissy curl?", provider=provider)

    answer_prompt = provider.prompt(1)
    assert "No logged exercise matches" in answer_prompt
    assert "Bicep Curl (Dumbbell)" in answer_prompt
