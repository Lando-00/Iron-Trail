"""The query surface — the enumerated menu of queries Coach chat may run.

The model chooses *which* query runs and with what arguments; it never authors
a computation, so every figure it states was calculated by tested code here.
See ADR-0001.

Adding a query means writing a module in this package and registering it at the
bottom of this file. Nothing in the conversation loop changes.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import pandas as pd

from .. import exercise_names

# A batch is one round, so this only has to bound the work one question can ask
# for. The model is told the limit in the selection prompt, and anything past it
# comes back as a typed error rather than vanishing.
MAX_BATCH_SIZE = 6


class QueryArgumentError(Exception):
    """An argument the query surface could not use, phrased for the model."""

    def __init__(self, code: str, message: str, did_you_mean: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.did_you_mean = list(did_you_mean)


@dataclass(frozen=True)
class Argument:
    name: str
    kind: Literal["exercise", "int", "choice"]
    description: str
    required: bool = True
    default: int | str | None = None
    minimum: int = 1
    maximum: int = 24
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class QueryDefinition:
    name: str
    description: str
    arguments: tuple[Argument, ...]
    run: Callable[[pd.DataFrame, dict[str, Any]], dict[str, Any]]


_REGISTRY: dict[str, QueryDefinition] = {}


def register(definition: QueryDefinition) -> QueryDefinition:
    _REGISTRY[definition.name] = definition
    return definition


def registry() -> dict[str, QueryDefinition]:
    return dict(_REGISTRY)


def menu() -> list[dict[str, Any]]:
    """The whole surface, in the shape the model is shown."""
    return [
        {
            "query": definition.name,
            "description": definition.description,
            "arguments": [
                {
                    "name": argument.name,
                    "type": argument.kind,
                    "required": argument.required,
                    "default": argument.default,
                    "description": argument.description,
                    **({"choices": list(argument.choices)} if argument.choices else {}),
                }
                for argument in definition.arguments
            ],
        }
        for definition in _REGISTRY.values()
    ]


def _coerce_int(argument: Argument, raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise QueryArgumentError(
            "invalid_argument",
            f"{argument.name} must be a whole number, got {raw!r}.",
        )
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise QueryArgumentError(
            "invalid_argument",
            f"{argument.name} must be a whole number, got {raw!r}.",
        ) from exc
    return max(argument.minimum, min(argument.maximum, value))


def _coerce_choice(argument: Argument, raw: Any) -> str:
    value = raw.strip() if isinstance(raw, str) else raw
    if value not in argument.choices:
        allowed = ", ".join(argument.choices)
        raise QueryArgumentError(
            "invalid_argument",
            f"{argument.name} must be one of: {allowed}; got {raw!r}.",
            argument.choices,
        )
    return value


def _coerce_exercise(argument: Argument, raw: Any, exercises: list[str]) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise QueryArgumentError(
            "invalid_argument", f"{argument.name} must be an exercise name."
        )
    resolved = exercise_names.resolve_exercise(raw, exercises)
    if resolved is None:
        raise QueryArgumentError(
            "unknown_exercise",
            f"No logged exercise matches {raw!r}.",
            exercise_names.near_matches(raw, exercises),
        )
    return resolved


def _validate(
    definition: QueryDefinition, arguments: Mapping[str, Any], exercises: list[str]
) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for argument in definition.arguments:
        if argument.name not in arguments or arguments[argument.name] is None:
            if argument.required:
                raise QueryArgumentError(
                    "invalid_argument", f"{argument.name} is required."
                )
            if argument.default is not None:
                values[argument.name] = argument.default
            continue
        raw = arguments[argument.name]
        if argument.kind == "int":
            values[argument.name] = _coerce_int(argument, raw)
        elif argument.kind == "choice":
            values[argument.name] = _coerce_choice(argument, raw)
        else:
            values[argument.name] = _coerce_exercise(argument, raw, exercises)
    return values


def logged_exercises(df: pd.DataFrame) -> list[str]:
    if df.empty or "exercise_title" not in df.columns:
        return []
    return sorted(str(name) for name in df["exercise_title"].dropna().unique())


def run_query(
    df: pd.DataFrame, name: Any, arguments: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Run one query, returning either its result or a typed error.

    An unknown name or a name that does not resolve is a fact the user should
    hear, not a failure — it comes back as data the model can narrate.
    """
    request: dict[str, Any] = {"query": name, "arguments": dict(arguments or {})}
    definition = _REGISTRY.get(name) if isinstance(name, str) else None
    if definition is None:
        return {
            **request,
            "error": {
                "code": "unknown_query",
                "message": (
                    f"No such query {name!r}. Available queries: "
                    + ", ".join(sorted(_REGISTRY))
                ),
                "did_you_mean": sorted(_REGISTRY),
            },
        }

    try:
        values = _validate(definition, request["arguments"], logged_exercises(df))
        result = definition.run(df, values)
    except QueryArgumentError as exc:
        return {
            "query": definition.name,
            "arguments": request["arguments"],
            "error": {
                "code": exc.code,
                "message": exc.message,
                "did_you_mean": exc.did_you_mean,
            },
        }

    answer: dict[str, Any] = {
        "query": definition.name,
        "arguments": values,
        "result": result,
    }
    resolved_from = _resolutions(definition, request["arguments"], values)
    if resolved_from:
        answer["resolved_from"] = resolved_from
    return answer


def _resolutions(
    definition: QueryDefinition, requested: Mapping[str, Any], values: Mapping[str, Any]
) -> dict[str, str]:
    """Arguments whose name the surface had to interpret.

    A user who says "rdls" should be able to tell they were understood, and a
    wrong interpretation should be visible rather than silently answered.
    """
    changed: dict[str, str] = {}
    for argument in definition.arguments:
        if argument.kind != "exercise" or argument.name not in values:
            continue
        raw = requested.get(argument.name)
        if isinstance(raw, str) and raw.strip() != values[argument.name]:
            changed[argument.name] = raw.strip()
    return changed


def run_batch(
    df: pd.DataFrame, requests: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for request in list(requests)[:MAX_BATCH_SIZE]:
        if not isinstance(request, Mapping):
            results.append(
                {
                    "query": None,
                    "arguments": {},
                    "error": {
                        "code": "invalid_argument",
                        "message": (
                            "Each query must be an object with 'query' and 'arguments'."
                        ),
                        "did_you_mean": sorted(_REGISTRY),
                    },
                }
            )
            continue
        arguments = request.get("arguments")
        results.append(
            run_query(
                df,
                request.get("query"),
                arguments if isinstance(arguments, Mapping) else {},
            )
        )
    for dropped in list(requests)[MAX_BATCH_SIZE:]:
        # Silently discarding these would leave pass two answering as though
        # the lookup had never been asked for.
        name = dropped.get("query") if isinstance(dropped, Mapping) else None
        results.append(
            {
                "query": name,
                "arguments": {},
                "error": {
                    "code": "batch_too_large",
                    "message": (
                        f"Only the first {MAX_BATCH_SIZE} queries in a batch are run; "
                        "this one was not."
                    ),
                    "did_you_mean": [],
                },
            }
        )
    return results


# Registered queries. One line per query; a ticket adding a query adds a module
# and an import here, and touches nothing else.
from . import history as _history  # noqa: F401
from . import placement as _placement  # noqa: F401
from . import prs as _prs  # noqa: F401
from . import related as _related  # noqa: F401
from . import sets as _sets  # noqa: F401
