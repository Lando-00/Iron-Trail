"""Resolving the exercise name the model asked for.

The Coach names lifts the way the user does — "bulgarians", "romanian
deadlifts" — and the catalogue name is rarely what comes back in a query
argument. Matching lives here rather than in the chat loop because both the
loop and the query surface resolve names, and the query surface must not
import the loop.

Only strong matches count. A single shared generic word like "press" would
otherwise drag Leg Press into a question about the bench, and answering about
the wrong lift is worse than admitting the name did not resolve.
"""
from __future__ import annotations

import difflib
import re

_WORD = re.compile(r"[a-z0-9]+")

# Equipment words appear in most names and carry no signal on their own.
_GENERIC_TERMS = frozenset({"barbell", "dumbbell", "machine", "cable", "smith"})

MAX_MATCHES = 3


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def find_mentioned_exercises(question: str, exercises: list[str]) -> list[str]:
    """Exercises the text refers to, best match first.

    A lone word is accepted when it names the whole exercise ("squats") or when
    it appears in exactly one exercise in this user's data ("bulgarians").
    """
    asked = {_singular(word) for word in _words(question)}
    if not asked:
        return []

    stems: dict[str, set[str]] = {}
    for exercise in exercises:
        for word in _words(exercise):
            stems.setdefault(_singular(word), set()).add(exercise)

    scored: list[tuple[int, int, str]] = []
    for exercise in exercises:
        terms = {_singular(word) for word in _words(exercise)}
        distinctive = terms - _GENERIC_TERMS
        distinctive = distinctive or terms
        overlap = distinctive & asked
        if not overlap:
            continue
        unique_hit = any(len(stems.get(word, ())) == 1 for word in overlap)
        if len(overlap) < 2 and len(distinctive) > 1 and not unique_hit:
            continue
        scored.append((len(overlap), -len(distinctive), exercise))

    if not scored:
        return []

    scored.sort(reverse=True)
    best = scored[0][0]
    return [exercise for score, _, exercise in scored[:MAX_MATCHES] if score == best]


def resolve_exercise(name: str, exercises: list[str]) -> str | None:
    """The logged exercise a query argument refers to, or None."""
    wanted = " ".join(_words(name))
    if not wanted:
        return None
    for exercise in exercises:
        if " ".join(_words(exercise)) == wanted:
            return exercise
    matches = find_mentioned_exercises(name, exercises)
    return matches[0] if matches else None


def near_matches(name: str, exercises: list[str]) -> list[str]:
    """Suggestions for a name that did not resolve.

    An unresolvable name must come back as "no such exercise, did you mean X"
    rather than an empty gap, so this falls back to a shared-word match when
    nothing is textually close.
    """
    close = difflib.get_close_matches(name, exercises, n=MAX_MATCHES, cutoff=0.5)
    if close:
        return close
    asked = {_singular(word) for word in _words(name)} - _GENERIC_TERMS
    shared = [
        exercise
        for exercise in exercises
        if asked & {_singular(word) for word in _words(exercise)}
    ]
    return shared[:MAX_MATCHES]
