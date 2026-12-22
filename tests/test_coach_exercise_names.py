"""Resolving the name the model asked for, and reporting a miss honestly.

These tests are the inversion in #12: matching used to guess which exercise a
user's free-text question meant, before the model saw the question. It now
resolves a name the model requested from the orientation payload.
"""
from __future__ import annotations

import pytest

from iron_trail.coach import exercise_names

LOGGED = [
    "Bench Press (Barbell)",
    "Incline Bench Press (Dumbbell)",
    "Romanian Deadlift (Barbell)",
    "Deadlift (Barbell)",
    "Squat (Barbell)",
    "Leg Press",
    "Triceps Pushdown",
]


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        ("Bench Press (Barbell)", "Bench Press (Barbell)"),
        ("bench press (barbell)", "Bench Press (Barbell)"),
        ("Bench Press Barbell", "Bench Press (Barbell)"),
        ("romanian deadlifts", "Romanian Deadlift (Barbell)"),
        ("Tricep Pushdowns", "Triceps Pushdown"),
        ("bench", "Bench Press (Barbell)"),
        ("Cable Lateral Raise", None),
    ],
)
def test_a_requested_name_resolves_to_the_logged_exercise(
    requested: str, expected: str | None
) -> None:
    assert exercise_names.resolve_exercise(requested, LOGGED) == expected


@pytest.mark.parametrize("requested", ["Sissy Curl", "Zercher Carry", "", "   "])
def test_a_name_the_user_has_never_logged_does_not_resolve(requested: str) -> None:
    assert exercise_names.resolve_exercise(requested, LOGGED) is None


def test_an_ambiguous_name_does_not_silently_pick_one() -> None:
    """"press" fits the bench and the leg press equally. Picking one and
    stating its numbers is worse than saying which ones were meant."""
    assert exercise_names.resolve_exercise("press", LOGGED) is None

    suggestions = exercise_names.near_matches("press", LOGGED)
    assert "Bench Press (Barbell)" in suggestions
    assert "Leg Press" in suggestions


def test_a_partial_name_resolves_to_its_closest_whole_name() -> None:
    """"bench" is the barbell bench rather than the incline variant, and
    "deadlift" is the plain deadlift rather than the Romanian one — each is the
    name the request matches most completely. The answer states what it
    resolved to, so a wrong guess is visible rather than silent."""
    assert exercise_names.resolve_exercise("bench", LOGGED) == "Bench Press (Barbell)"
    assert exercise_names.resolve_exercise("deadlift", LOGGED) == "Deadlift (Barbell)"


def test_near_matches_always_offer_something_to_say() -> None:
    """A miss must come back as "did you mean X", never as an empty gap."""
    assert exercise_names.near_matches("Sissy Curl", LOGGED)
    assert exercise_names.near_matches("leg extension", LOGGED)


def test_a_typo_does_not_reach_across_to_a_different_lift() -> None:
    """Resolution must not be so loose that it answers about the wrong lift —
    that is the failure the whole design exists to avoid."""
    assert exercise_names.resolve_exercise("Front Squat (Barbell)", LOGGED) is None
    assert exercise_names.resolve_exercise("Deadlift (Barbell)", LOGGED) == "Deadlift (Barbell)"


@pytest.mark.parametrize(
    ("requested", "wrong"),
    [
        ("Decline Bench Press (Barbell)", "Incline Bench Press (Barbell)"),
        ("Hip Abduction (Machine)", "Hip Adduction (Machine)"),
        ("Hanging Knee Raise", "Hanging Leg Raise"),
        ("Bench Press - Wide Grip (Barbell)", "Bench Press - Close Grip (Barbell)"),
    ],
)
def test_names_a_character_apart_are_different_lifts_not_typos(
    requested: str, wrong: str
) -> None:
    """These pairs all score above any usable spelling threshold, which is why
    there is no fuzzy pass: a decline question must never return incline
    figures. The miss carries the near match instead, so the model can say
    "you have not logged that — did you mean X"."""
    assert exercise_names.resolve_exercise(requested, [wrong]) is None
    assert exercise_names.near_matches(requested, [wrong]) == [wrong]


def test_a_misspelling_is_offered_as_a_correction_rather_than_guessed() -> None:
    assert exercise_names.resolve_exercise("Bench Pres (Barbell)", LOGGED) is None
    assert exercise_names.near_matches("Bench Pres (Barbell)", LOGGED)[0] == (
        "Bench Press (Barbell)"
    )


def test_naming_equipment_asks_for_that_exact_lift() -> None:
    """Equipment in the request means the model meant a whole catalogue name,
    so it must match one. Without this, someone asking about a flat dumbbell
    bench they have never logged is quietly answered about their incline."""
    assert exercise_names.resolve_exercise("Bench Press (Dumbbell)", LOGGED) is None
    assert exercise_names.resolve_exercise("Squat (Smith)", LOGGED) is None
    assert exercise_names.resolve_exercise("Pushdown (Cable)", LOGGED) is None
    assert (
        exercise_names.resolve_exercise("Cable Lateral Raise", ["Lateral Raise (Cable)"])
        == "Lateral Raise (Cable)"
    )


def test_near_matches_lead_with_the_lift_the_user_actually_trains() -> None:
    """Truncating in catalogue order offered "Calf Raise" to someone asking
    about a cable lateral raise, dropping every lateral raise they log."""
    catalogue = [
        "Calf Raise (Seated)",
        "Calf Raise (Standing)",
        "Front Raise (Cable)",
        "Lateral Raise (Cable)",
    ]

    assert exercise_names.near_matches("Cable Lateral Raise", catalogue)[0] == (
        "Lateral Raise (Cable)"
    )
