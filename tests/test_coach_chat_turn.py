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


def test_a_malformed_batch_degrades_to_an_orientation_only_answer(
    frame: pd.DataFrame,
) -> None:
    provider = RecordingProvider(
        ["I think you should squat more.", "You have been consistent lately."]
    )

    answer = coach_chat.answer_chat_turn(frame, "how am I doing?", provider=provider)

    assert answer == "You have been consistent lately."
    assert len(provider.calls) == 2, "a malformed batch must not cost an extra call yet"


def test_the_unscripted_mock_provider_still_produces_an_answer(
    frame: pd.DataFrame,
) -> None:
    """Local mock mode never emits a query batch; chat must still work."""
    provider = MockProvider()

    answer = coach_chat.answer_chat_turn(frame, "how am I doing?", provider=provider)

    assert answer.strip()
    assert provider.call_count == 2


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


def test_no_free_text_reaches_either_pass(frame: pd.DataFrame) -> None:
    """ADR-0002: workout titles, descriptions and exercise notes stay out."""
    secrets = frame.copy()
    for column in ("title", "description", "exercise_notes"):
        secrets[column] = "CANARY-" + column
    provider = RecordingProvider([batch(history_request("Squat (Barbell)")), "Done."])

    coach_chat.answer_chat_turn(secrets, "how are my squats?", provider=provider)

    assert "CANARY" not in provider.prompt(0)
    assert "CANARY" not in provider.prompt(1)


def test_an_empty_frame_answers_without_querying() -> None:
    provider = RecordingProvider(["no data", "You have not logged anything yet."])

    answer = coach_chat.answer_chat_turn(pd.DataFrame(), "how am I doing?", provider=provider)

    assert answer == "You have not logged anything yet."
