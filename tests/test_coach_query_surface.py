"""The query surface: every number the Coach states is computed here.

These are the queries as pure functions over the frame. Asserting arithmetic
through a mocked conversation would be an awkward way to prove a PR value, so
the surface gets its own seam.
"""
from __future__ import annotations

import pandas as pd
import pytest

from iron_trail import config, ingest
from iron_trail.coach import queries

FREE_TEXT_COLUMNS = ("title", "description", "exercise_notes")


@pytest.fixture(scope="module")
def frame() -> pd.DataFrame:
    return ingest.load_and_clean(config.SAMPLE_CSV, body_weight_kg=84.0)


def test_the_menu_names_every_registered_query() -> None:
    menu = queries.menu()

    names = {entry["query"] for entry in menu}
    assert "exercise_history" in names
    for entry in menu:
        assert entry["description"]
        assert entry["arguments"]


def test_exercise_history_returns_the_monthly_best_e1rm(frame: pd.DataFrame) -> None:
    result = queries.run_query(frame, "exercise_history", {"exercise": "Squat (Barbell)"})

    assert "error" not in result
    months = {row["month"]: row for row in result["result"]["months"]}
    assert months["2026-03"]["best_e1rm_kg"] == 123.5
    assert months["2026-05"]["best_e1rm_kg"] == 136.2
    assert months["2026-05"]["sessions"] >= 1
    assert months["2026-05"]["typical_reps"] > 0


def test_exercise_history_is_bounded_by_the_months_argument(frame: pd.DataFrame) -> None:
    result = queries.run_query(
        frame, "exercise_history", {"exercise": "Squat (Barbell)", "months": 2}
    )

    assert len(result["result"]["months"]) == 2


def test_exercise_history_resolves_a_near_miss_name(frame: pd.DataFrame) -> None:
    result = queries.run_query(frame, "exercise_history", {"exercise": "romanian deadlifts"})

    assert "error" not in result
    assert result["result"]["exercise"] == "Romanian Deadlift (Barbell)"


def test_an_unknown_exercise_is_a_typed_error_with_suggestions(frame: pd.DataFrame) -> None:
    result = queries.run_query(frame, "exercise_history", {"exercise": "Sissy Curl"})

    assert result["error"]["code"] == "unknown_exercise"
    assert result["error"]["did_you_mean"], "an unresolvable name should suggest near matches"


def test_an_unknown_query_name_is_a_typed_error(frame: pd.DataFrame) -> None:
    result = queries.run_query(frame, "invent_a_number", {"exercise": "Squat (Barbell)"})

    assert result["error"]["code"] == "unknown_query"
    assert "exercise_history" in result["error"]["message"]


def test_an_invalid_argument_is_a_typed_error(frame: pd.DataFrame) -> None:
    result = queries.run_query(
        frame, "exercise_history", {"exercise": "Squat (Barbell)", "months": "loads"}
    )

    assert result["error"]["code"] == "invalid_argument"


def test_a_missing_required_argument_is_a_typed_error(frame: pd.DataFrame) -> None:
    result = queries.run_query(frame, "exercise_history", {})

    assert result["error"]["code"] == "invalid_argument"


def test_a_lift_with_no_working_sets_returns_an_empty_result(frame: pd.DataFrame) -> None:
    warmups_only = frame.copy()
    warmups_only.loc[warmups_only["exercise_title"] == "Squat (Barbell)", "is_working"] = False

    result = queries.run_query(
        warmups_only, "exercise_history", {"exercise": "Squat (Barbell)"}
    )

    assert "error" not in result
    assert result["result"]["months"] == []


def test_a_batch_runs_every_request(frame: pd.DataFrame) -> None:
    results = queries.run_batch(
        frame,
        [
            {"query": "exercise_history", "arguments": {"exercise": "Squat (Barbell)"}},
            {"query": "exercise_history", "arguments": {"exercise": "Bench Press (Barbell)"}},
        ],
    )

    assert len(results) == 2
    assert [entry["query"] for entry in results] == ["exercise_history", "exercise_history"]


def test_a_batch_beyond_the_cap_reports_what_was_not_run(frame: pd.DataFrame) -> None:
    """Dropping the extras silently would leave the answering pass believing
    those lookups were never asked for."""
    requests = [
        {"query": "exercise_history", "arguments": {"exercise": "Squat (Barbell)"}}
    ] * (queries.MAX_BATCH_SIZE + 2)

    results = queries.run_batch(frame, requests)

    assert len(results) == len(requests)
    dropped = [entry for entry in results if entry.get("error", {}).get("code") == "batch_too_large"]
    assert len(dropped) == 2


def test_query_results_carry_no_free_text(frame: pd.DataFrame) -> None:
    """ADR-0002: workout titles, descriptions and exercise notes never reach
    the model. The frame carries all three next to the numbers."""
    secrets = frame.copy()
    for column in FREE_TEXT_COLUMNS:
        secrets[column] = "CANARY-" + column

    rendered = repr(
        queries.run_batch(
            secrets,
            [{"query": "exercise_history", "arguments": {"exercise": "Squat (Barbell)"}}],
        )
    )

    assert "CANARY" not in rendered
