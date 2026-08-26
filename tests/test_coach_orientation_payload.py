from __future__ import annotations

import pandas as pd
import pytest

from iron_trail import config, ingest
from iron_trail.coach import chat as coach_chat

EXERCISES = [
    "Squat (Barbell)",
    "Bulgarian Split Squat",
    "Bench Press (Barbell)",
    "Incline Bench Press (Dumbbell)",
    "Leg Press",
    "Pull Up",
    "Face Pull (Cable)",
    "Romanian Deadlift (Barbell)",
]


@pytest.fixture(scope="module")
def frame() -> pd.DataFrame:
    return ingest.load_and_clean(config.SAMPLE_CSV, body_weight_kg=84.0)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is my best Bulgarian split squats?", ["Bulgarian Split Squat"]),
        ("my bulgarians", ["Bulgarian Split Squat"]),
        ("how are my squats", ["Squat (Barbell)"]),
        ("romanian deadlifts?", ["Romanian Deadlift (Barbell)"]),
    ],
)
def test_named_exercises_resolve_to_the_specific_lift(
    question: str, expected: list[str]
) -> None:
    assert coach_chat.find_mentioned_exercises(question, EXERCISES) == expected


@pytest.mark.parametrize(
    "question",
    [
        "is my push pull balance okay",
        "whats the trend for the last 4 months",
        "how consistent have I been lately",
    ],
)
def test_generic_questions_match_no_exercise(question: str) -> None:
    """A lone shared word like "pull" must not drag in an unrelated lift —
    answering about the wrong exercise is worse than answering about none."""
    assert coach_chat.find_mentioned_exercises(question, EXERCISES) == []


def test_a_shared_generic_word_does_not_pull_in_other_lifts() -> None:
    matches = coach_chat.find_mentioned_exercises("how is my bench press going", EXERCISES)

    assert "Bench Press (Barbell)" in matches
    assert "Leg Press" not in matches


def test_orientation_exposes_all_time_bests_not_just_recent_form(
    frame: pd.DataFrame,
) -> None:
    """plateau_status already computes the all-time best and last PR date; an
    earlier context dropped both, so the coach could not answer "what's my
    best" even though the app had the number."""
    orientation = coach_chat.build_orientation_payload(frame)

    assert orientation["strongest_lifts"], "expected the headline strength ranking"
    entry = orientation["strongest_lifts"][0]
    for field in ("all_time_best_e1rm_kg", "current_e1rm_kg", "days_since_pr", "status"):
        assert field in entry

    for item in orientation["plateau_watch"]:
        assert "all_time_best_e1rm_kg" in item
        assert "last_pr_date" in item


def test_orientation_covers_more_than_the_last_thirty_days(frame: pd.DataFrame) -> None:
    orientation = coach_chat.build_orientation_payload(frame)

    assert orientation["monthly_totals"], "expected a multi-month volume trend"
    assert orientation["lifetime_sessions"] > orientation["session_count_30d"]
    assert orientation["muscle_volume_90d"], "expected muscle-group volume"
    assert orientation["weekly_push_pull"], "expected push:pull history"


def test_every_logged_lift_is_named_with_its_movement_pattern(
    frame: pd.DataFrame,
) -> None:
    """Movement pattern is what relatedness is keyed on, and the names are the
    vocabulary the model draws its query arguments from."""
    orientation = coach_chat.build_orientation_payload(frame)

    named = {item["exercise"] for item in orientation["exercises"]}
    assert named == set(frame["exercise_title"].unique())
    bench = next(
        item
        for item in orientation["exercises"]
        if item["exercise"] == "Bench Press (Barbell)"
    )
    assert bench["movement_pattern"] == "horizontal_push"


def test_headline_detail_is_bounded_but_every_lift_is_still_named() -> None:
    """A real 3.7-year export has 142 exercises. Detail for all of them is both
    unreadable and unnecessary now that per-exercise figures are retrieved on
    demand — but every lift must still be named, or the coach cannot ask about
    one and may invent it instead."""
    rows = []
    for index in range(60):
        for day in range(4):
            rows.append(
                {
                    "workout_date": pd.Timestamp("2026-03-01") + pd.Timedelta(days=day),
                    "workout_id": f"w{index}-{day}",
                    "exercise_title": f"Exercise {index}",
                    "is_working": True,
                    "volume_kg": 500.0 + index,
                    "e1rm_kg": 50.0 + index,
                    "weight_kg_load": 40.0 + index,
                    "reps": 5,
                    "primary_muscle": "Quadriceps",
                    "movement_type": "push",
                }
            )
    frame = pd.DataFrame(rows)
    frame["workout_date"] = frame["workout_date"].dt.date

    orientation = coach_chat.build_orientation_payload(frame)

    assert len(orientation["strongest_lifts"]) <= 10
    named = {item["exercise"] for item in orientation["exercises"]}
    assert len(named) == 60, "every lift must still be named so nothing is invented"
    assert all(item["movement_pattern"] == "unmapped" for item in orientation["exercises"])


def test_empty_frame_still_returns_an_orientation_payload() -> None:
    assert coach_chat.build_orientation_payload(pd.DataFrame()) == {"empty": True}
