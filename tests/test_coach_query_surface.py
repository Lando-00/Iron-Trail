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
from iron_trail.coach.queries import related as related_query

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


def test_pr_timeline_returns_only_the_records(frame: pd.DataFrame) -> None:
    result = queries.run_query(frame, "pr_timeline", {"exercise": "Bench Press (Barbell)"})

    records = result["result"]["personal_records"]
    dates = [row["date"] for row in records]
    assert dates[0] == "2026-02-15"
    assert records[0]["e1rm_kg"] == 86.3
    assert "2026-03-14" not in dates, "matching a best is not a new record"
    values = [row["e1rm_kg"] for row in records]
    assert values == sorted(values), "a PR timeline must only ever go up"
    assert result["result"]["all_time_best_e1rm_kg"] == max(values)


def test_pr_timeline_names_the_set_that_set_the_record(frame: pd.DataFrame) -> None:
    result = queries.run_query(frame, "pr_timeline", {"exercise": "Bench Press (Barbell)"})

    latest = result["result"]["personal_records"][-1]
    assert latest["date"] == "2026-05-06"
    assert latest["weight_kg"] == 82.5
    assert latest["reps"] == 10


def test_pr_timeline_is_bounded_to_the_most_recent_records(frame: pd.DataFrame) -> None:
    result = queries.run_query(
        frame, "pr_timeline", {"exercise": "Bench Press (Barbell)", "limit": 3}
    )

    records = result["result"]["personal_records"]
    assert len(records) == 3
    assert records[-1]["date"] == "2026-05-06", "the most recent records are the interesting ones"


def test_pr_timeline_for_a_lift_with_no_working_sets_is_empty(frame: pd.DataFrame) -> None:
    warmups_only = frame.copy()
    warmups_only.loc[warmups_only["exercise_title"] == "Pull Up", "is_working"] = False

    result = queries.run_query(warmups_only, "pr_timeline", {"exercise": "Pull Up"})

    assert "error" not in result
    assert result["result"]["personal_records"] == []
    assert result["result"]["all_time_best_e1rm_kg"] is None


def test_pr_timeline_carries_no_free_text(frame: pd.DataFrame) -> None:
    secrets = frame.copy()
    for column in FREE_TEXT_COLUMNS:
        secrets[column] = "CANARY-" + column

    rendered = repr(
        queries.run_query(secrets, "pr_timeline", {"exercise": "Bench Press (Barbell)"})
    )

    assert "CANARY" not in rendered


def test_exercise_sets_returns_the_actual_sets_most_recent_session_first(
    frame: pd.DataFrame,
) -> None:
    """The transcript's second deflection: "the loaded summary doesn't include
    the specific set and rep details"."""
    result = queries.run_query(
        frame, "exercise_sets", {"exercise": "Bench Press (Barbell)", "sessions": 2}
    )

    sessions = result["result"]["sessions"]
    assert [session["date"] for session in sessions] == ["2026-05-13", "2026-05-10"]
    assert [(s["weight_kg"], s["reps"]) for s in sessions[0]["sets"]] == [
        (82.5, 8),
        (82.5, 6),
        (82.5, 6),
    ]


def test_exercise_sets_keeps_the_order_the_sets_were_performed_in(
    frame: pd.DataFrame,
) -> None:
    result = queries.run_query(
        frame, "exercise_sets", {"exercise": "Bench Press (Barbell)", "sessions": 1}
    )

    orders = [row["set_order"] for row in result["result"]["sessions"][0]["sets"]]
    assert orders == sorted(orders)
    assert all(row["set_type"] == "normal" for row in result["result"]["sessions"][0]["sets"])


def test_exercise_sets_is_bounded_so_a_long_history_cannot_blow_the_payload(
    frame: pd.DataFrame,
) -> None:
    result = queries.run_query(
        frame, "exercise_sets", {"exercise": "Bench Press (Barbell)", "sessions": 999}
    )

    assert len(result["result"]["sessions"]) <= 10


def test_exercise_sets_for_a_lift_with_no_working_sets_is_empty(
    frame: pd.DataFrame,
) -> None:
    warmups_only = frame.copy()
    warmups_only.loc[warmups_only["exercise_title"] == "Leg Press", "is_working"] = False

    result = queries.run_query(warmups_only, "exercise_sets", {"exercise": "Leg Press"})

    assert "error" not in result
    assert result["result"]["sessions"] == []


def test_exercise_sets_carries_no_free_text(frame: pd.DataFrame) -> None:
    secrets = frame.copy()
    for column in FREE_TEXT_COLUMNS:
        secrets[column] = "CANARY-" + column

    rendered = repr(
        queries.run_query(secrets, "exercise_sets", {"exercise": "Bench Press (Barbell)"})
    )

    assert "CANARY" not in rendered


def test_session_placement_reports_position_and_neighbours(frame: pd.DataFrame) -> None:
    """"Did I do this fresh, or after leg press?" was unanswerable — nothing in
    the context described the order of exercises within a workout."""
    result = queries.run_query(
        frame,
        "session_placement",
        {"exercise": "Incline Bench Press (Dumbbell)", "sessions": 2},
    )

    latest = result["result"]["sessions"][0]
    assert latest["date"] == "2026-05-13"
    assert latest["position"] == 3
    assert latest["exercises_in_workout"] == 5
    assert latest["before"] == "Overhead Press (Barbell)"
    assert latest["after"] == "Lateral Raise (Dumbbell)"


def test_session_placement_marks_the_opener_as_trained_fresh(frame: pd.DataFrame) -> None:
    result = queries.run_query(
        frame, "session_placement", {"exercise": "Bench Press (Barbell)", "sessions": 1}
    )

    latest = result["result"]["sessions"][0]
    assert latest["position"] == 1
    assert latest["before"] is None
    assert result["result"]["typical_position"] == 1


def test_session_placement_is_bounded(frame: pd.DataFrame) -> None:
    result = queries.run_query(
        frame, "session_placement", {"exercise": "Bench Press (Barbell)", "sessions": 999}
    )

    assert len(result["result"]["sessions"]) <= 10


def test_session_placement_for_a_lift_with_no_working_sets_is_empty(
    frame: pd.DataFrame,
) -> None:
    warmups_only = frame.copy()
    warmups_only.loc[warmups_only["exercise_title"] == "Pull Up", "is_working"] = False

    result = queries.run_query(warmups_only, "session_placement", {"exercise": "Pull Up"})

    assert "error" not in result
    assert result["result"]["sessions"] == []
    assert result["result"]["typical_position"] is None


def test_session_placement_carries_no_free_text(frame: pd.DataFrame) -> None:
    secrets = frame.copy()
    for column in FREE_TEXT_COLUMNS:
        secrets[column] = "CANARY-" + column

    rendered = repr(
        queries.run_query(
            secrets, "session_placement", {"exercise": "Bench Press (Barbell)"}
        )
    )

    assert "CANARY" not in rendered


def _pattern_frame() -> pd.DataFrame:
    """Close-grip bench is triceps-primary but shares the barbell bench's
    movement pattern. Grouping by primary muscle would drop the most
    bench-adjacent lift in the file and keep the flye."""
    catalogue = [
        ("Bench Press (Barbell)", "chest", "horizontal_push", 100.0),
        ("Bench Press - Close Grip (Barbell)", "triceps", "horizontal_push", 80.0),
        ("Chest Fly (Machine)", "chest", "horizontal_push", 40.0),
        ("Overhead Press (Barbell)", "shoulders", "vertical_push", 60.0),
    ]
    rows = []
    for exercise, muscle, pattern, load in catalogue:
        for session in range(6):
            rows.append(
                {
                    "workout_date": pd.Timestamp("2026-04-01") + pd.Timedelta(days=session * 3),
                    "workout_id": f"w{session}",
                    "exercise_title": exercise,
                    "primary_muscle": muscle,
                    "movement_pattern": pattern,
                    "movement_type": "push",
                    "set_index": 1,
                    "set_type": "normal",
                    "is_working": True,
                    "reps": 5,
                    "weight_kg_load": load + session,
                    "volume_kg": (load + session) * 5,
                    "e1rm_kg": (load + session) * 7 / 6,
                }
            )
    frame = pd.DataFrame(rows)
    frame["workout_date"] = frame["workout_date"].dt.date
    return frame


def test_related_exercises_are_keyed_on_movement_pattern_not_primary_muscle() -> None:
    result = queries.run_query(
        _pattern_frame(), "related_exercises", {"exercise": "Bench Press (Barbell)"}
    )

    related = {row["exercise"] for row in result["result"]["related"]}
    assert "Bench Press - Close Grip (Barbell)" in related
    assert "Overhead Press (Barbell)" not in related
    assert "Bench Press (Barbell)" not in related, "a lift is not related to itself"
    assert result["result"]["grouped_by"] == "movement_pattern"
    assert result["result"]["group"] == "horizontal_push"


def test_related_exercises_accept_primary_muscle_as_an_explicit_grouping() -> None:
    result = queries.run_query(
        _pattern_frame(),
        "related_exercises",
        {"exercise": "Bench Press (Barbell)", "group_by": "primary_muscle"},
    )

    related = {row["exercise"] for row in result["result"]["related"]}
    assert related == {"Chest Fly (Machine)"}
    assert result["result"]["grouped_by"] == "primary_muscle"


def test_related_exercises_return_compact_rows_only() -> None:
    result = queries.run_query(
        _pattern_frame(), "related_exercises", {"exercise": "Bench Press (Barbell)"}
    )

    row = result["result"]["related"][0]
    assert set(row) == {
        "exercise",
        "current_e1rm_kg",
        "all_time_best_e1rm_kg",
        "days_since_pr",
        "last_performed",
    }


def test_related_exercises_are_restricted_to_what_the_user_actually_logs(
    frame: pd.DataFrame,
) -> None:
    """The lookup table has 177 rows; nobody trains all of them."""
    result = queries.run_query(
        frame, "related_exercises", {"exercise": "Bench Press (Barbell)"}
    )

    logged = set(frame["exercise_title"].unique())
    related = {row["exercise"] for row in result["result"]["related"]}
    assert related, "the sample data has other horizontal pushes"
    assert related <= logged


def test_related_exercises_bound_the_payload(frame: pd.DataFrame) -> None:
    crowded = frame.copy()
    crowded["movement_pattern"] = "horizontal_push"

    result = queries.run_query(
        crowded, "related_exercises", {"exercise": "Bench Press (Barbell)"}
    )

    assert len(result["result"]["related"]) <= related_query.MAX_RELATED_EXERCISES


def test_a_lift_with_no_logged_peers_returns_an_empty_result(
    frame: pd.DataFrame,
) -> None:
    lonely = frame.copy()
    lonely.loc[lonely["exercise_title"] == "Plank", "movement_pattern"] = "solo_pattern"

    result = queries.run_query(lonely, "related_exercises", {"exercise": "Plank"})

    assert "error" not in result
    assert result["result"]["related"] == []


def test_related_exercises_reject_an_unknown_grouping(frame: pd.DataFrame) -> None:
    result = queries.run_query(
        frame,
        "related_exercises",
        {"exercise": "Bench Press (Barbell)", "group_by": "vibes"},
    )

    assert result["error"]["code"] == "invalid_argument"


def test_related_exercises_carry_no_free_text(frame: pd.DataFrame) -> None:
    secrets = frame.copy()
    for column in FREE_TEXT_COLUMNS:
        secrets[column] = "CANARY-" + column

    rendered = repr(
        queries.run_query(secrets, "related_exercises", {"exercise": "Bench Press (Barbell)"})
    )

    assert "CANARY" not in rendered


def test_exercise_sets_keeps_two_workouts_on_one_day_apart() -> None:
    """Keying sessions on the date merged both into one fake session with
    interleaved sets and doubled volume."""
    rows = []
    for workout_id, load in (("morning", 50.0), ("evening", 60.0)):
        for set_index in range(3):
            rows.append(
                {
                    "workout_date": pd.Timestamp("2026-01-05").date(),
                    "workout_id": workout_id,
                    "exercise_title": "Squat (Barbell)",
                    "set_index": set_index,
                    "set_type": "normal",
                    "is_working": True,
                    "reps": 5,
                    "weight_kg_load": load,
                    "volume_kg": load * 5,
                    "e1rm_kg": load * 7 / 6,
                }
            )
    frame = pd.DataFrame(rows)

    result = queries.run_query(
        frame, "exercise_sets", {"exercise": "Squat (Barbell)", "sessions": 2}
    )

    sessions = result["result"]["sessions"]
    assert len(sessions) == 2
    assert {session["volume_kg"] for session in sessions} == {750.0, 900.0}


def test_exercise_sets_numbers_the_working_sets_from_one(frame: pd.DataFrame) -> None:
    """`set_index` counts warmups, so the same first working set was labelled 0,
    1 or 2 depending on how many warmups happened to be logged."""
    result = queries.run_query(
        frame, "exercise_sets", {"exercise": "Squat (Barbell)", "sessions": 1}
    )

    session = result["result"]["sessions"][0]
    assert [row["set_order"] for row in session["sets"]] == list(
        range(1, len(session["sets"]) + 1)
    )
    assert session["warmup_sets"] > 0, "the sample logs warmups for squats"


def test_pr_timeline_does_not_reuse_the_orientation_payloads_pr_wording(
    frame: pd.DataFrame,
) -> None:
    """analytics counts a session that matches the current best as a PR; this
    query does not. Both reach the same prompt, so they must not share a name."""
    result = queries.run_query(frame, "pr_timeline", {"exercise": "Bench Press (Barbell)"})

    assert "last_pr_date" not in result["result"]
    assert result["result"]["last_record_date"] == "2026-05-06"
    assert result["result"]["record_means"]
