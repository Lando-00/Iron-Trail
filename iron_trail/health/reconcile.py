"""Hevy ↔ Samsung workout reconciliation (Phase 3.4).

Samsung auto-detects gym sessions on the watch alongside the user's manual
Hevy logs. Naive de-duplication ("overlap > 50% → suppress") merges adjacent
sessions and silently swallows partial recordings. This module scores
candidate matches and *classifies* — it never suppresses by itself.

Scoring formula
===============

::

  score = 0.5 * jaccard(intervals)
        + 0.2 * start_time_closeness
        + 0.2 * duration_similarity
        + 0.1 * activity_type_match

Classification (per Hevy workout)
=================================

- ``matched``         — score >= 0.7 and best candidate
- ``possible_match``  — 0.4 <= score < 0.7
- ``unmatched_hevy``  — no candidate above 0.4

Samsung workouts with no Hevy candidate classify as ``unmatched_health`` and
remain available for the Adherence page to display as non-gym activity.

Not yet implemented. Skeleton here so downstream modules can import the
public names; Phase 3.4 fills in the body.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from . import schema as hsch


SCORE_MATCHED = 0.7
SCORE_POSSIBLE = 0.4


@dataclass(frozen=True)
class ReconcileResult:
    """Output of reconciling Hevy and Samsung workouts."""

    df: pd.DataFrame  # workout_id, samsung_idx, score, classification


def reconcile(
    bundle: hsch.HealthRawBundle,
    hevy_df: pd.DataFrame,
    *,
    tz: str | None = None,
) -> ReconcileResult:
    """Score and classify Samsung ↔ Hevy workout matches.

    Phase 3.4 — not yet implemented. Returns an empty result so the rest of
    the pipeline can be wired up. Will use ``time_align.jaccard`` for the
    interval-similarity term.
    """
    _ = bundle, hevy_df, tz
    return ReconcileResult(df=pd.DataFrame(columns=[
        "workout_id", "samsung_idx", "score", "classification",
    ]))
