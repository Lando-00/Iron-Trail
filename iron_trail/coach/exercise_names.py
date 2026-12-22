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


def _terms(text: str) -> set[str]:
    return {_singular(word) for word in _words(text)}


def _distinctive(exercise: str) -> set[str]:
    terms = _terms(exercise)
    return (terms - _GENERIC_TERMS) or terms


def _normalise(name: str) -> str:
    return " ".join(_words(name))


def resolve_exercise(name: str, exercises: list[str]) -> str | None:
    """The logged exercise a model-requested name refers to, or None.

    This resolves a name the model asked for, not an intent guessed from the
    user's question. Two passes:

    1. the same name, ignoring case, punctuation and word order;
    2. a name whose every word the exercise contains, preferring the exercise
       the request describes most completely — "romanian deadlifts" is a
       Romanian Deadlift (Barbell), and "deadlift" is the plain deadlift rather
       than the Romanian one, because it names that lift in full.

    Equipment words narrow but never rank. Naming equipment is a sign the model
    meant a whole catalogue name, so such a request must match a lift exactly:
    "Bench Press (Dumbbell)" is a miss for someone who logs the barbell bench
    and an incline dumbbell press, rather than quietly becoming the incline.
    A bare "bench" still finds the barbell one.

    There is deliberately no fuzzy-spelling pass. Real exercise names differ by
    a single word that is not a typo — incline and decline, wide and close grip,
    abduction and adduction, knee and leg raise — and a character-similarity
    threshold loose enough to fix "Bench Pres" also turns a decline question
    into incline figures. A misspelling comes back as a miss carrying near
    matches, which the model can state and the user can correct. Answering
    confidently about the wrong lift is the failure this design exists to avoid.
    """
    candidates = exercise_candidates(name, exercises)
    return candidates[0] if len(candidates) == 1 else None


def exercise_candidates(name: str, exercises: list[str]) -> list[str]:
    """Keep equally strong matches so a comparison can ask for clarification."""
    if name in exercises:
        return [name]
    wanted = _normalise(name)
    if not wanted:
        return []

    exact = [exercise for exercise in exercises if _normalise(exercise) == wanted]
    if exact:
        return exact

    asked = _terms(name)

    contained = [
        (len(_distinctive(exercise) - asked), exercise)
        for exercise in exercises
        if asked <= _terms(exercise)
    ]
    if not contained:
        return []
    contained.sort()
    fewest_extra = contained[0][0]
    if fewest_extra and asked & _GENERIC_TERMS:
        return []
    return [exercise for extra, exercise in contained if extra == fewest_extra]


def near_matches(name: str, exercises: list[str]) -> list[str]:
    """Suggestions for a name that did not resolve.

    A miss must come back as "no such exercise, did you mean X" rather than an
    empty gap, and the suggestion has to be the plausible one: ranked on shared
    words first, then on spelling, so a misspelt lift the user does train is
    offered ahead of an unrelated one that merely sorts earlier.
    """
    asked = _terms(name)
    wanted = _normalise(name)
    scored = [
        (
            -len(asked & _terms(exercise)),
            -difflib.SequenceMatcher(None, wanted, _normalise(exercise)).ratio(),
            exercise,
        )
        for exercise in exercises
    ]
    scored.sort()
    return [exercise for _, _, exercise in scored[:MAX_MATCHES]]
